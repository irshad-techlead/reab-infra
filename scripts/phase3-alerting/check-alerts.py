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
import yaml

ROOT=Path(__file__).resolve().parents[2]
MANIFESTS=ROOT/'manifests/phase3-alerting/staging'
NAMES=['ReabPhase3ModerationTargetUnavailable','ReabPhase3ModerationDeploymentUnavailable','ReabPhase3AnalysisJobFailed','ReabPhase3AnalysisJobOverdue']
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
            series('kube_deployment_spec_replicas','1+0x40',namespace='staging',deployment='content-moderation')]

def expected(name,**extra):
    labels={**BASE_LABELS,**extra}
    if name==NAMES[2]:labels['severity']='warning'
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
    production=defaults()+[series('reab_media_analysis_stage_failures_total','0+1x40',namespace='production',service='content-moderation',pipeline='classification',stage='job',failure='timeout'),series('reab_media_analysis_oldest_job_age_seconds','999+0x40',namespace='production',service='content-moderation',pipeline='classification')]
    tests.append(case('production failure and age cannot trigger staging rules',production,[('10m',{})]))
    save(directory/'test.yaml',{'rule_files':['rules.yaml'],'evaluation_interval':'30s','tests':tests})
    command(promtool,'check','rules',directory/'rules.yaml')
    command(promtool,'test','rules',directory/'test.yaml')
    print(f'Prometheus: {len(tests)} timing, recovery, missing-target and namespace cases passed')

def combined_config(base_url):
    original=load(ROOT/'manifests/core/monitoring/prometheus/helm-release.yaml')['spec']['values']['alertmanager']['config']
    base=deepcopy(original)
    base.pop('global',None)
    # Retired Phase 3 has no notifier. Redirect legacy Slack to localhost only.
    for rec in base['receivers']:
        assert not rec.get('pagerduty_configs'), 'Retired PagerDuty notifier remains'
        for slack in rec.get('slack_configs',[]):slack['api_url']=base_url+'/slack'
    return base

def routing_tests(directory,amtool,base_url):
    path=directory/'routes.yaml';save(path,combined_config(base_url))
    command(amtool,'check-config',path)
    count=0
    for namespace in ['staging','production']:
        for severity in ['warning','critical']:
            for pipeline in ['classification','publication','none']:
                labels={**BASE_LABELS,'namespace':namespace,'severity':severity,'pipeline':pipeline,'alertname':NAMES[3]}
                receiver='phase3-staging-unconfigured' if namespace=='staging' else 'slack-notifications'
                command(amtool,'config','routes','test',f'--config.file={path}',f'--verify.receivers={receiver}',*[f'{k}={v}' for k,v in labels.items()]);count+=1
    for changed in [{'alertname':'UnreviewedAlert'},{'pipeline':'private-title-marker'},{'service':'other-service'},{'severity':'unknown'}]:
        labels={**BASE_LABELS,'alertname':NAMES[3],**changed}
        command(amtool,'config','routes','test',f'--config.file={path}','--verify.receivers=phase3-staging-unconfigured',*[f'{k}={v}' for k,v in labels.items()]);count+=1
    command(amtool,'config','routes','test',f'--config.file={path}','--verify.receivers=slack-notifications','namespace=staging','alertname=OtherStagingAlert','severity=critical');count+=1
    # Future edits must not accidentally restore credential or rule activation.
    assert not (ROOT/'manifests/clusters/main/phase3-alerting-staging.yaml').exists()
    assert not (MANIFESTS/'receiver/alertmanager-config.yaml').exists()
    assert not (MANIFESTS/'credentials/external-secret.yaml').exists()
    offline=list(yaml.safe_load_all(command('kubectl','kustomize',MANIFESTS)))
    assert len(offline)==1 and offline[0]['kind']=='PrometheusRule'
    print(f'Alertmanager: {count} retired-scope, namespace and legacy-routing cases passed; rules offline only')

class Capture(http.server.BaseHTTPRequestHandler):
    events=[]
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        type(self).events.append((self.path,body))
        self.send_response(200);self.send_header('Content-Type','text/plain');self.end_headers();self.wfile.write(b'ok')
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

def payload_tests(directory,alertmanager,base_url):
    data=combined_config(base_url)
    data['route'].update(group_wait='1s',group_interval='1s',repeat_interval='1h')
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
            for severity,alert in [('critical',NAMES[3]),('warning',NAMES[2])]:
                alerts.append({'labels':{**BASE_LABELS,'pipeline':'classification','severity':severity,'alertname':alert,'title':'private-title-marker','owner':'private-person-marker'},'annotations':{'description':'private-url-marker','transcript':'private-transcript-marker'},'startsAt':timestamp(-10),'endsAt':timestamp(60)})
            post(api+'/api/v2/alerts',alerts)
            post(api+'/api/v2/alerts',alerts)
            time.sleep(3)
            assert not Capture.events,'Retired Phase 3 alert escaped its non-notifying guard'
            for a in alerts:a['endsAt']=timestamp(-1)
            post(api+'/api/v2/alerts',alerts)
            time.sleep(2)
            assert not Capture.events,'Retired Phase 3 recovery escaped its guard'
            # Positive control proves the notifier is running, rather than silently broken.
            control={'labels':{'namespace':'staging','alertname':'OtherStagingAlert','severity':'critical'},'annotations':{'summary':'Local legacy route control','description':'No external delivery'},'startsAt':timestamp(-10),'endsAt':timestamp(60)}
            post(api+'/api/v2/alerts',[control]);until(lambda:len(Capture.events)==1)
            assert Capture.events[0][0]=='/slack' and Capture.events[0][1]['attachments'][0]['color']=='danger'
            control['endsAt']=timestamp(-1)
            post(api+'/api/v2/alerts',[control]);until(lambda:len(Capture.events)==2)
            assert all(p=='/slack' and 'private-' not in json.dumps(e) for p,e in Capture.events)
        finally:
            process.terminate()
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.kill();process.wait()
    print('Local notifier: retired firing, duplicate and recovery events suppressed; legacy Slack control delivered locally; no external messages')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--tools',required=True,type=Path);args=parser.parse_args()
    # No live resource or notification is created by this offline program.
    for name in ['promtool','amtool','alertmanager']:assert (args.tools/name).is_file()
    with tempfile.TemporaryDirectory(prefix='reab-phase3-alerts-') as folder:
        directory=Path(folder)
        rule_tests(directory,args.tools/'promtool')
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Capture)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        try:
            url=f'http://127.0.0.1:{server.server_port}'
            routing_tests(directory,args.tools/'amtool',url)
            payload_tests(directory,args.tools/'alertmanager',url)
        finally:server.shutdown();server.server_close();worker.join()

if __name__=='__main__':main()
