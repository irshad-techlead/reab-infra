#!/usr/bin/env python3
"""Inspect or connect the existing production SES SNS topic to its signed webhook.
No email is sent. Default is read-only; --apply adds only the HTTPS subscription.
"""
import argparse
import json
import re
import subprocess
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--profile', default=None)
parser.add_argument('--context', default='arn:aws:eks:eu-west-1:851725225123:cluster/reab')
parser.add_argument('--apply', action='store_true')
args = parser.parse_args()
endpoint = 'https://api.reab.com/communications/webhooks/ses'

def run(argv):
    result = subprocess.run(argv, capture_output=True, text=True)
    if result.returncode:
        code = re.search(r'An error occurred \(([^)]+)\)', result.stderr)
        raise SystemExit('Inspection/apply failed: ' + (code.group(1) if code else 'command failed; inspect locally without exposing credentials'))
    return json.loads(result.stdout)

def aws(service, operation, *values, region):
    return run(['aws'] + (['--profile', args.profile] if args.profile else []) +
               [service, operation, *values, '--region', region, '--output', 'json'])

config = run(['kubectl', '--context', args.context, '-n', 'production', 'exec', 'deployment/backend', '--', 'node', '-e',
    'process.stdout.write(JSON.stringify({name:process.env.COMMUNICATIONS_SES_CONFIGURATION_SET,host:process.env.MAIL_HOST,topic:process.env.COMMUNICATIONS_SES_SNS_TOPIC_ARN,auto:process.env.COMMUNICATIONS_SES_AUTO_CONFIRM_SNS,validate:process.env.COMMUNICATIONS_SES_VALIDATE_SNS}))'])
match = re.search(r'email-smtp\.([a-z0-9-]+)\.', config.get('host', ''))
if not match or not config.get('name'):
    raise SystemExit('An existing SES SMTP configuration is required')
region = match.group(1)
if config.get('auto') != 'true' or config.get('validate') == 'false':
    raise SystemExit('Signed SNS validation and auto-confirmation must already be enabled')
destinations = aws('sesv2', 'get-configuration-set-event-destinations', '--configuration-set-name', config['name'], region=region)
matching = [d for d in destinations.get('EventDestinations', []) if d.get('Enabled') and d.get('SnsDestination', {}).get('TopicArn') == config.get('topic')]
if len(matching) != 1:
    raise SystemExit('Expected exactly one enabled SES destination matching the backend allowlisted topic')
destination = matching[0]
if not {'SEND', 'DELIVERY', 'BOUNCE', 'COMPLAINT'}.issubset(destination.get('MatchingEventTypes', [])):
    raise SystemExit('Required SES tracking events are missing')
topic = destination['SnsDestination']['TopicArn']
if topic.split(':')[3] != region:
    raise SystemExit('The sender and SNS topic must use the same region')
attributes = aws('sns', 'get-topic-attributes', '--topic-arn', topic, region=region)['Attributes']
policy = json.loads(attributes.get('Policy', '{}'))
if not any(s.get('Effect') == 'Allow' and 'ses.amazonaws.com' in json.dumps(s.get('Principal', {})) and
           any(a.lower() in ['sns:publish', 'sns:*', '*'] for a in ([s['Action']] if isinstance(s.get('Action'), str) else s.get('Action', [])))
           for s in policy.get('Statement', [])):
    raise SystemExit('The existing topic policy must explicitly allow SES publishing')

def subscriptions():
    all_rows = aws('sns', 'list-subscriptions-by-topic', '--topic-arn', topic, region=region).get('Subscriptions', [])
    return [s for s in all_rows if s.get('Protocol') == 'https' and s.get('Endpoint') == endpoint]

existing = subscriptions()
confirmed = [s for s in existing if s.get('SubscriptionArn', '').startswith('arn:')]
print(json.dumps({'mode': 'apply' if args.apply else 'read-only', 'region': region, 'endpoint': endpoint,
                  'matchingSubscriptions': len(existing), 'confirmed': bool(confirmed), 'signatureValidation': True}))
if confirmed or not args.apply:
    raise SystemExit(0)
if not existing:
    retry = {'healthyRetryPolicy': {'minDelayTarget': 10, 'maxDelayTarget': 120, 'numRetries': 20,
              'numNoDelayRetries': 0, 'numMinDelayRetries': 2, 'numMaxDelayRetries': 10, 'backoffFunction': 'exponential'}}
    aws('sns', 'subscribe', '--topic-arn', topic, '--protocol', 'https', '--notification-endpoint', endpoint,
        '--return-subscription-arn', '--attributes', json.dumps({'RawMessageDelivery': 'false', 'DeliveryPolicy': json.dumps(retry)}), region=region)
for _ in range(20):
    confirmed = [s for s in subscriptions() if s.get('SubscriptionArn', '').startswith('arn:')]
    if confirmed:
        attrs = aws('sns', 'get-subscription-attributes', '--subscription-arn', confirmed[0]['SubscriptionArn'], region=region)['Attributes']
        print(json.dumps({'confirmed': True, 'rawMessageDelivery': attrs.get('RawMessageDelivery'),
                          'customRetryPolicy': bool(attrs.get('DeliveryPolicy'))}))
        raise SystemExit(0)
    time.sleep(2)
raise SystemExit('Subscription remains pending. Keep signature validation enabled and inspect webhook health.')
