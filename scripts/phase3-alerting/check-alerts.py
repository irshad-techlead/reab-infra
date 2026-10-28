#!/usr/bin/env python3
"""Offline rule/routing/payload tests; real notifiers only reach localhost mocks."""
import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import http.server
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from urllib.parse import parse_qs
import yaml

ROOT=Path(__file__).resolve().parents[2]
MANIFESTS=ROOT/'manifests/phase3-alerting/staging'
NAMES=['ReabPhase3ModerationTargetUnavailable','ReabPhase3ModerationDeploymentUnavailable','ReabPhase3AnalysisJobFailed','ReabPhase3AnalysisJobOverdue','ReabPhase3OptionalEvidenceFailed','ReabPhase3BytePlusLedgerUnavailable','ReabPhase3BytePlusExecutionNeedsReview','ReabPhase3BytePlusExecutionOverdue']
BASE_LABELS={'namespace':'staging','alert_scope':'reab-phase3-staging','service':'content-moderation','pipeline':'none','severity':'critical'}

def command(*args):
    result=subprocess.run([str(a) for a in args],text=True,capture_output=True,timeout=60)
    if result.returncode:
        raise AssertionError(result.stdout+result.stderr)
    return result.stdout

def load(path):
    return yaml.safe_load(path.read_text())

def save(path,data):
    path.write_text(yaml.safe_dump(data,sort_keys=False))

def series(name,values,**labels):
    rendered=','.join(f'{k}={json.dumps(v)}' for k,v in labels.items())
    return {'series':name+'{'+rendered+'}','values':values}

def defaults():
    return [series('up','1+0x40',namespace='staging',service='content-moderation',endpoint='http'),
            series('kube_deployment_status_replicas_available','1+0x40',namespace='staging',deployment='content-moderation'),
            series('kube_deployment_spec_replicas','1+0x40',namespace='staging',deployment='content-moderation')]+[series('reab_byteplus_analysis_'+field,'1+0x40' if field=='status_available' else '0+0x40',namespace='staging',service='content-moderation') for field in ['status_available','unresolved_paid_outcomes','policy_mismatches','active_review_jobs','active_halted_trials','oldest_pending_seconds']]

def expected(name,**extra):
    labels={**BASE_LABELS,**extra}
    if name in [NAMES[2],NAMES[4],NAMES[6]]:labels['severity']='warning'
    if name in NAMES[5:]:labels['pipeline']='byteplus'
    return {'exp_labels':labels,'exp_annotations':ANNOTATIONS[name]}

def case(name,data,observations):
    checks=[]
    for at,expectations in observations:
        for alert in NAMES:
            checks.append({'eval_time':at,'alertname':alert,'exp_alerts':expectations.get(alert,[])})
    return {'name':name,'interval':'30s','input_series':data,'alert_rule_test':checks}

def rule_tests(directory,promtool):
    rules=load(MANIFESTS/'rules/prometheus-rule.yaml')['spec']
    global ANNOTATIONS
    ANNOTATIONS={r['alert']:r['annotations'] for g in rules['groups'] for r in g['rules']}
    save(directory/'rules.yaml',rules)
    tests=[case('healthy service and worker',defaults(),[('10m',{})])]
    down=defaults();down[0]['values']='0+0x10 1+0x29'
    tests.append(case('scrape outage waits five minutes then recovers',down,[('4m30s',{}),('5m',{NAMES[0]:[expected(NAMES[0])]}),('6m',{})]))
    missing=defaults()[1:]
    tests.append(case('missing target is detected',missing,[('5m',{NAMES[0]:[expected(NAMES[0],endpoint='http')]})]))
    replicas=defaults();replicas[1]['values']='0+0x10 1+0x29'
    tests.append(case('ready replica outage waits and recovers',replicas,[('4m30s',{}),('5m',{NAMES[1]:[expected(NAMES[1])]}),('6m',{})]))
    scaled=defaults();scaled[1]['values']='0+0x40';scaled[2]['values']='0+0x40'
    tests.append(case('zero desired replicas does not trigger deployment readiness alert',scaled,[('10m',{})]))
    mixed=defaults()+[series('up','0+0x40',namespace='staging',service='content-moderation',endpoint='http',pod='replacing')]
    tests.append(case('one healthy scrape prevents false service outage',mixed,[('10m',{})]))
    aged=defaults()
    for pipeline,limit in [('classification',55),('publication',220)]:
        aged.append(series('reab_media_analysis_oldest_job_age_seconds',f'{limit}+0x4 {limit+1}+0x4 0+0x31',namespace='staging',service='content-moderation',pipeline=pipeline))
    tests.append(case('exact deadline boundaries and both worker pipelines',aged,[('2m',{}),('3m',{}),('3m30s',{NAMES[3]:[expected(NAMES[3],pipeline=p) for p in ('classification','publication')]}),('5m',{})]))
    failed=defaults()+[series('reab_media_analysis_stage_failures_total','0+0x2 1+0x37',namespace='staging',service='content-moderation',pipeline='publication',stage='job',failure='timeout')]
    tests.append(case('failed job warns once and clears outside lookback',failed,[('1m30s',{}),('4m',{NAMES[2]:[expected(NAMES[2],pipeline='publication')]}),('15m',{})]))
    child=defaults()+[series('reab_media_analysis_stage_failures_total','0+1x40',namespace='staging',service='content-moderation',pipeline='publication',stage='image_policy',failure='timeout')]
    tests.append(case('child-stage counts do not duplicate job alerts',child,[('10m',{})]))
    reset=defaults()+[series('reab_media_analysis_stage_failures_total','5 0+0x39',namespace='staging',service='content-moderation',pipeline='publication',stage='job',failure='timeout')]
    tests.append(case('counter reset alone is not a new failed job',reset,[('10m',{})]))
    for stage in ['shadow_transcription','evidence_export']:
        optional=defaults()+[
            series('reab_media_analysis_stage_failures_total','0+0x2 1+0x37',namespace='staging',service='content-moderation',pipeline='publication',stage=stage,failure='unavailable'),
            series('reab_media_analysis_stage_failures_total','0+0x40',namespace='staging',service='content-moderation',pipeline='publication',stage='job',failure='unavailable')]
        tests.append(case(f'{stage} failure is visible when the safety job succeeds',optional,[('1m30s',{}),('4m',{NAMES[4]:[expected(NAMES[4],pipeline='publication')]}),('15m',{})]))
    optional_reset=defaults()+[series('reab_media_analysis_stage_failures_total','5 0+0x39',namespace='staging',service='content-moderation',pipeline='publication',stage='shadow_transcription',failure='unavailable')]
    tests.append(case('optional stage counter reset is not a new failure',optional_reset,[('10m',{})]))
    first_failure=defaults()+[series('reab_media_analysis_stage_failures_total','1+0x40',namespace='staging',service='content-moderation',pipeline='publication',stage='shadow_transcription',failure='unavailable')]
    tests.append(case('first observed counter already includes one failure and still clears',first_failure,[('30s',{}),('1m',{NAMES[4]:[expected(NAMES[4],pipeline='publication')]}),('15m',{})]))
    production=defaults()+[series('reab_media_analysis_stage_failures_total','0+1x40',namespace='production',service='content-moderation',pipeline='classification',stage='job',failure='timeout'),series('reab_media_analysis_oldest_job_age_seconds','999+0x40',namespace='production',service='content-moderation',pipeline='classification'),series('reab_media_analysis_stage_failures_total','0+1x40',namespace='production',service='content-moderation',pipeline='publication',stage='shadow_transcription',failure='unavailable')]
    tests.append(case('production failure and age cannot trigger staging rules',production,[('10m',{})]))
    offline=defaults()
    next(row for row in offline if row['series'].startswith('reab_byteplus_analysis_status_available{'))['values']='0+0x10 1+0x29'
    tests.append(case('BytePlus status outage waits and recovers',offline,[('4m30s',{}),('5m',{NAMES[5]:[expected(NAMES[5])]}),('6m',{})]))
    absent=[row for row in defaults() if not row['series'].startswith('reab_byteplus_analysis_status_available{')]
    tests.append(case('missing durable status is unavailable rather than zero work',absent,[('5m',{NAMES[5]:[expected(NAMES[5])]})]))
    for field in ['unresolved_paid_outcomes','policy_mismatches','active_review_jobs','active_halted_trials']:
        review=defaults()
        next(row for row in review if row['series'].startswith('reab_byteplus_analysis_'+field+'{'))['values']='0+0x3 1+0x3 0+0x33'
        tests.append(case('BytePlus '+field+' warns and clears',review,[('1m30s',{}),('3m',{NAMES[6]:[expected(NAMES[6])]}),('5m',{})]))
    pending=defaults()
    next(row for row in pending if row['series'].startswith('reab_byteplus_analysis_oldest_pending_seconds{'))['values']='120+0x3 121+0x3 300+0x3 301+0x3 0+0x23'
    tests.append(case('BytePlus strict age boundaries and recovery',pending,[('1m30s',{}),('3m',{NAMES[6]:[expected(NAMES[6])]}),('5m',{NAMES[6]:[expected(NAMES[6])]}),('7m',{NAMES[6]:[expected(NAMES[6])],NAMES[7]:[expected(NAMES[7])]}),('8m',{})]))
    mixed=defaults()+[series('reab_byteplus_analysis_status_available','0+0x40',namespace='staging',service='content-moderation',pod='retiring')]
    tests.append(case('one valid ledger scrape prevents duplicate-pod outage',mixed,[('10m',{})]))
    production=defaults()+[series('reab_byteplus_analysis_status_available','0+0x40',namespace='production',service='content-moderation'),series('reab_byteplus_analysis_unresolved_paid_outcomes','1+0x40',namespace='production',service='content-moderation'),series('reab_byteplus_analysis_oldest_pending_seconds','999+0x40',namespace='production',service='content-moderation')]
    tests.append(case('production BytePlus metrics cannot trigger staging alerts',production,[('10m',{})]))
    save(directory/'test.yaml',{'rule_files':['rules.yaml'],'evaluation_interval':'30s','tests':tests})
    command(promtool,'check','rules',directory/'rules.yaml')
    command(promtool,'test','rules',directory/'test.yaml')
    print(f'Prometheus: {len(tests)} timing, recovery, missing-target and namespace cases passed')

def translate_receiver(config,base_url):
    sns=deepcopy(config['spec']['receivers'][0]['snsConfigs'][0])
    sns['topic_arn']=sns.pop('topicARN')
    sns['send_resolved']=sns.pop('sendResolved')
    sns['api_url']=base_url+'/sns'
    # Only dummy test credentials are ever used by the local signer.
    sns['sigv4']={'region':'eu-west-1','access_key':'local-test','secret_key':'local-test'}
    return {'name':'phase3-local','sns_configs':[sns]}

def combined_config(base_url,config=None):
    original=load(ROOT/'manifests/core/monitoring/prometheus/helm-release.yaml')['spec']['values']['alertmanager']['config']
    base=deepcopy(original);base.pop('global',None)
    for rec in base['receivers']:
        assert not rec.get('pagerduty_configs'), 'Retired PagerDuty notifier remains'
        for slack in rec.get('slack_configs',[]):slack['api_url']=base_url+'/slack'
    if config:
        source=config['spec']['route']
        route={'receiver':'phase3-local','continue':True,'matchers':['namespace="staging"']}
        route['matchers'] += [m['name']+m['matchType']+json.dumps(m['value']) for m in source['matchers']]
        route.update({dest:source[src] for src,dest in [('groupBy','group_by'),('groupWait','group_wait'),('groupInterval','group_interval'),('repeatInterval','repeat_interval')]})
        base['route']['routes'].insert(0,route)
        base['receivers'].append(translate_receiver(config,base_url))
    return base

def routing_tests(directory,amtool,base_url,config):
    count=0
    for active in [False,True]:
        path=directory/f'routes-{active}.yaml';save(path,combined_config(base_url,config if active else None))
        command(amtool,'check-config',path)
        for namespace in ['staging','production']:
            for severity in ['warning','critical']:
                for pipeline in ['classification','publication','none','byteplus']:
                    for alert in NAMES:
                        labels={**BASE_LABELS,'namespace':namespace,'severity':severity,'pipeline':pipeline,'alertname':alert}
                        receiver='phase3-local,phase3-staging-unconfigured' if active and namespace=='staging' else ('phase3-staging-unconfigured' if namespace=='staging' else 'slack-notifications')
                        command(amtool,'config','routes','test',f'--config.file={path}',f'--verify.receivers={receiver}',*[f'{k}={v}' for k,v in labels.items()]);count+=1
        for changed in [{'alertname':'UnreviewedAlert'},{'pipeline':'private-title-marker'},{'service':'other-service'},{'severity':'unknown'}]:
            labels={**BASE_LABELS,'alertname':NAMES[3],**changed}
            command(amtool,'config','routes','test',f'--config.file={path}','--verify.receivers=phase3-staging-unconfigured',*[f'{k}={v}' for k,v in labels.items()]);count+=1
        command(amtool,'config','routes','test',f'--config.file={path}','--verify.receivers=slack-notifications','namespace=staging','alertname=OtherStagingAlert','severity=critical');count+=1
    # Keep the email receiver and rules separate, with an explicit readiness dependency.
    root=list(yaml.safe_load_all((ROOT/'manifests/clusters/main/phase3-alerting-staging.yaml').read_text()))
    assert len(root)==2
    by_name={x['metadata']['name']:x for x in root}
    assert set(by_name)=={'phase3-staging-alert-receiver','phase3-staging-alert-rules'}
    assert all(x['metadata']['namespace']=='flux-system' and x['spec']['prune'] is True for x in root)
    assert by_name['phase3-staging-alert-receiver']['spec']['path']=='./manifests/phase3-alerting/staging/receiver'
    rule_link=by_name['phase3-staging-alert-rules']['spec']
    assert rule_link['path']=='./manifests/phase3-alerting/staging/rules'
    assert rule_link['dependsOn']==[{'name':'phase3-staging-alert-receiver'}]
    assert rule_link['sourceRef']=={'kind':'GitRepository','name':'flux-system'}
    assert not (MANIFESTS/'credentials/external-secret.yaml').exists()
    offline=list(yaml.safe_load_all(command('kubectl','kustomize',MANIFESTS)))
    assert len(offline)==1 and offline[0]['kind']=='PrometheusRule'
    sns=config['spec']['receivers'][0]['snsConfigs'][0]
    assert sns['topicARN']=='arn:aws:sns:eu-west-1:851725225123:reab-phase3-staging-alerts'
    assert sns['sigv4']=={'region':'eu-west-1'} and sns['sendResolved'] is True
    print(f'Alertmanager: {count} receiver-present/absent, all-alert, namespace and allowlist cases passed; staging rules require the email receiver')

class Capture(http.server.BaseHTTPRequestHandler):
    events=[]
    def do_POST(self):
        raw=self.rfile.read(int(self.headers['Content-Length']))
        path=self.path.split('?',1)[0].rstrip('/')
        if path=='/sns':
            parsed=parse_qs(raw.decode(),keep_blank_values=True)
            body={k:v[0] for k,v in parsed.items()}
            assert self.headers.get('Authorization','').startswith('AWS4-HMAC-SHA256 ')
            reply=b'<PublishResponse xmlns="http://sns.amazonaws.com/doc/2010-03-31/"><PublishResult><MessageId>local-only</MessageId></PublishResult><ResponseMetadata><RequestId>local-only</RequestId></ResponseMetadata></PublishResponse>'
            content='text/xml'
        else:
            body=json.loads(raw);reply=b'ok';content='text/plain'
        type(self).events.append((path,body))
        self.send_response(200);self.send_header('Content-Type',content);self.end_headers();self.wfile.write(reply)
    def log_message(self,*args):pass

def post(url,value):
    request=urllib.request.Request(url,data=json.dumps(value).encode(),headers={'Content-Type':'application/json'},method='POST')
    with urllib.request.urlopen(request,timeout=3) as r:r.read()

def until(predicate,limit=15):
    end=time.monotonic()+limit
    while time.monotonic()<end:
        if predicate():return
        time.sleep(.1)
    raise AssertionError('Local Alertmanager expectation timed out')

def payload_tests(directory,alertmanager,base_url,config):
    data=combined_config(base_url,config)
    data['route'].update(group_wait='1s',group_interval='1s',repeat_interval='1h')
    data['route']['routes'][0].update(group_wait='1s',group_interval='1s',repeat_interval='1h')
    path=directory/'live-local.yaml';save(path,data)
    with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
    api=f'http://127.0.0.1:{port}'
    with (directory/'alertmanager.log').open('w') as log:
        process=subprocess.Popen([str(alertmanager),f'--config.file={path}',f'--storage.path={directory}/data',f'--web.listen-address=127.0.0.1:{port}','--cluster.listen-address='],stdout=log,stderr=log)
        try:
            def ready():
                if process.poll() is not None:raise AssertionError('Local Alertmanager failed to start')
                try:
                    with urllib.request.urlopen(api+'/-/ready',timeout=1) as r:return r.status==200
                except OSError:return False
            until(ready)
            def timestamp(delta):return (datetime.now(timezone.utc)+timedelta(seconds=delta)).isoformat()
            alerts=[]
            for severity,alert,pipeline in [('critical',NAMES[3],'classification'),('warning',NAMES[2],'classification'),('warning',NAMES[4],'publication'),('warning',NAMES[6],'byteplus'),('critical',NAMES[5],'byteplus')]:
                alerts.append({'labels':{**BASE_LABELS,'pipeline':pipeline,'severity':severity,'alertname':alert,'title':'private-title-marker','owner':'private-person-marker'},'annotations':{'description':'private-url-marker','transcript':'private-transcript-marker'},'startsAt':timestamp(-10),'endsAt':timestamp(60)})
            firing_count=len(alerts)
            post(api+'/api/v2/alerts',alerts);until(lambda:len(Capture.events)==firing_count)
            post(api+'/api/v2/alerts',alerts);time.sleep(2)
            assert len(Capture.events)==firing_count,'Duplicate alert created another email publish'
            for path,event in Capture.events:
                assert path=='/sns' and event['Action']=='Publish'
                assert event['TopicArn']=='arn:aws:sns:eu-west-1:851725225123:reab-phase3-staging-alerts'
                assert 'private-' not in json.dumps(event),'Private labels or annotations leaked'
                assert len(event['Subject'])<=100 and 'FIRING' in event['Subject']
                assert 'Status: firing' in event['Message'] and 'Firing: 1' in event['Message']
                assert set(line.split(': ',1)[0] for line in event['Message'].splitlines())=={'Environment','Service','Alert','Pipeline','Severity','Status','Firing','Resolved','Runbook'}
            subjects={e['Subject'].replace('FIRING','RESOLVED') for _,e in Capture.events}
            for a in alerts:a['endsAt']=timestamp(-1)
            post(api+'/api/v2/alerts',alerts);until(lambda:len(Capture.events)==2*firing_count)
            assert {e['Subject'] for _,e in Capture.events[firing_count:]}==subjects
            assert all(path=='/sns' and 'Status: resolved' in e['Message'] and 'private-' not in json.dumps(e) for path,e in Capture.events[firing_count:])
            invalid={'labels':{**BASE_LABELS,'alertname':'UnreviewedAlert'},'annotations':{'summary':'private-invalid-marker'},'startsAt':timestamp(-10),'endsAt':timestamp(60)}
            post(api+'/api/v2/alerts',[invalid]);time.sleep(2)
            assert len(Capture.events)==2*firing_count,'An unreviewed alert escaped its guard'
            control={'labels':{'namespace':'staging','alertname':'OtherStagingAlert','severity':'critical'},'annotations':{'summary':'Local legacy route control','description':'No external delivery'},'startsAt':timestamp(-10),'endsAt':timestamp(60)}
            post(api+'/api/v2/alerts',[control]);until(lambda:len(Capture.events)==2*firing_count+1)
            assert Capture.events[-1][0]=='/slack'
        finally:
            process.terminate()
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.kill();process.wait()
    print('Local SNS notifier: signed firing, duplicate suppression, sanitized bodies and matched recovery passed; legacy Slack preserved; localhost only')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--tools',required=True,type=Path);args=parser.parse_args()
    config=load(MANIFESTS/'receiver/alertmanager-config.yaml')
    # No live resource or notification is created by this offline program.
    for name in ['promtool','amtool','alertmanager']:assert (args.tools/name).is_file()
    with tempfile.TemporaryDirectory(prefix='reab-phase3-alerts-') as folder:
        directory=Path(folder)
        rule_tests(directory,args.tools/'promtool')
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Capture)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        try:
            url=f'http://127.0.0.1:{server.server_port}'
            routing_tests(directory,args.tools/'amtool',url,config)
            payload_tests(directory,args.tools/'alertmanager',url,config)
        finally:server.shutdown();server.server_close();worker.join()

if __name__=='__main__':main()
