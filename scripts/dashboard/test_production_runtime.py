"""Production phase boundaries, role isolation, budget and rollback safety."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import yaml
ROOT=Path(__file__).resolve().parents[2]
BASE=ROOT/'manifests/analytics-pilot'
def render(name):return list(yaml.safe_load_all(subprocess.check_output(['kubectl','kustomize',str(BASE/name)],text=True)))
def resource(docs,kind,name):return next(d for d in docs if d['kind']==kind and d['metadata']['name']==name)
class ProductionRuntime(unittest.TestCase):
 def test_bootstrap_has_only_databases_and_no_admission(self):
  docs=render('production-bootstrap')
  for d in docs:
   if d['kind'] in ('Deployment','StatefulSet'):self.assertEqual(d['spec']['replicas'],int(d['kind']=='StatefulSet'))
   if d['kind']=='CronJob':self.assertTrue(d['spec']['suspend'])
  config=resource(docs,'ConfigMap','analytics-runtime')['data']
  self.assertTrue(all(v=='false' for k,v in config.items() if k.endswith('_ENABLED')))
  self.assertFalse(any(d['kind']=='HTTPRoute' for d in docs))
 def test_processing_is_private_and_does_not_change_progress_authority(self):
  docs=render('production-processing');config=resource(docs,'ConfigMap','analytics-runtime')['data']
  self.assertEqual(config['DASHBOARD_PRODUCTION_ALL_ACCOUNTS_ENABLED'],'true')
  self.assertEqual(config['DASHBOARD_STAGING_ALL_ACCOUNTS_ENABLED'],'false')
  self.assertEqual(config['BYTE_PROGRESS_PIPELINE_ENABLED'],'false')
  self.assertFalse(any(d['kind']=='HTTPRoute' for d in docs))
  for d in docs:
   if d['kind'] in ('Deployment','StatefulSet'):self.assertNotIn('replicas',d['spec'])
 def test_active_route_is_exact_and_cannot_expose_internal_health(self):
  docs=render('production-active');route=resource(docs,'HTTPRoute','dashboard-collector')
  self.assertEqual(route['metadata']['namespace'],'production')
  self.assertEqual(route['spec']['hostnames'],['api.reab.com'])
  self.assertEqual(route['spec']['rules'][0]['matches'],[{'path':{'type':'Exact','value':'/analytics/events/batch'}}])
  self.assertEqual(route['spec']['rules'][0]['backendRefs'][0]['namespace'],'dashboard-analytics-production')
 def test_progress_bridge_has_scoped_roles_and_keeps_operator_off_api_services(self):
  docs=render('production-progress')
  self.assertEqual(resource(docs,'ConfigMap','analytics-runtime')['data']['BYTE_PROGRESS_PIPELINE_ENABLED'],'true')
  for role,key in [('processor','DASHBOARD_PROGRESS_DB_URL'),('relay','DASHBOARD_PROGRESS_RELAY_DB_URL')]:
   env=resource(docs,'Deployment',role)['spec']['template']['spec']['containers'][0]['env']
   self.assertEqual(next(e for e in env if e['name']=='DASHBOARD_STORE_DB_URL')['valueFrom']['secretKeyRef']['key'],key)
  isolation=resource(docs,'NetworkPolicy','progress-cutover-isolation')
  self.assertEqual(isolation['spec']['ingress'],[])
  self.assertFalse(any('ipBlock' in str(rule) for rule in isolation['spec']['egress']))
  secret=resource(docs,'ExternalSecret','progress-cutover-credentials')
  self.assertEqual({v['secretKey'] for v in secret['spec']['data']},{'DASHBOARD_PROGRESS_OPERATOR_DB_URL','DASHBOARD_PROGRESS_CORE_PASSWORD'})
  self.assertFalse(any(d['kind'] in ['Service','HTTPRoute'] and 'cutover' in d['metadata']['name'] for d in docs))
 def test_production_database_has_memory_headroom_for_bounded_connections(self):
  docs=render('production-progress')
  self.assertEqual(resource(docs,'ResourceQuota','analytics-budget')['spec']['hard']['limits.memory'],'14Gi')
  db=resource(docs,'StatefulSet','report-db')['spec']['template']['spec']['containers'][0]
  self.assertEqual(db['resources']['limits']['memory'],'2Gi')
  self.assertEqual(db['resources']['requests']['memory'],'1Gi')
  args=db['args']
  for option in ['--innodb-buffer-pool-size=512M','--max-connections=64',
                 '--key-buffer-size=16M','--aria-pagecache-buffer-size=32M',
                 '--thread-cache-size=16','--table-open-cache=512',
                 '--tmp-table-size=8M','--max-heap-table-size=8M']:
   self.assertIn(option,args)
  staging=resource(render('staging-paused'),'StatefulSet','report-db')['spec']['template']['spec']['containers'][0]
  self.assertEqual(staging['resources']['limits']['memory'],'1Gi')
 def test_cost_profile_and_no_staging_credentials(self):
  docs=render('production-active');states=[d for d in docs if d['kind']=='StatefulSet']
  sizes={d['metadata']['name']:d['spec']['volumeClaimTemplates'][0]['spec']['resources']['requests']['storage'] for d in states}
  self.assertEqual(sizes,{'clickhouse':'16Gi','report-db':'16Gi','analytics-state':'2Gi'})
  for d in docs:
   if d['kind']=='ExternalSecret':self.assertTrue(d['spec']['dataFrom'][0]['extract']['key'].startswith('production/dashboard/'))
   if d['kind'] in ('Deployment','StatefulSet'):
    pod=d['spec']['template']['spec'];self.assertEqual(pod['nodeSelector']['analytics-environment'],'production')
    self.assertIn('@sha256:',pod['containers'][0]['image'])
  self.assertEqual(resource(docs,'NetworkPolicy','relay-to-outbox')['spec']['egress'],[])
 def test_expanded_collection_profile_matches_the_core_api_and_renewal_job(self):
  docs=render('production-progress')
  config=resource(docs,'ConfigMap','analytics-runtime')['data']
  expected={'ANALYTICS_VARIABLE_BUDGET_NANOUSD':'5000000000',
            'ANALYTICS_CLIENT_BATCHES_DAY':'20000','ANALYTICS_CORE_BATCHES_DAY':'30000',
            'ANALYTICS_BATCHES_MONTH':'1600000'}
  for key,value in expected.items():self.assertEqual(config[key],value)
  core=yaml.safe_load((ROOT/'manifests/apps/production/backend/dashboard-runtime.yaml').read_text())
  env={entry['name']:entry.get('value') for entry in core['spec']['template']['spec']['containers'][0]['env']}
  for key,value in expected.items():self.assertEqual(env[key],value)
  # Cover a full 31-day month at both daily limits without resetting counters.
  self.assertGreaterEqual(int(config['ANALYTICS_BATCHES_MONTH']),31*(int(config['ANALYTICS_CLIENT_BATCHES_DAY'])+int(config['ANALYTICS_CORE_BATCHES_DAY'])))
  job=resource(docs,'CronJob','dashboard-budget-renewal')['spec']['jobTemplate']['spec']['template']['spec']['containers'][0]
  self.assertIn({'configMapRef':{'name':'analytics-runtime'}},job['envFrom'])
  self.assertLessEqual(147+5+25+int(config['ANALYTICS_VARIABLE_BUDGET_NANOUSD'])/1e9,200)
  # The observer and runtime must recognize the same exact admission profile.
  images={resource(docs,'Deployment',role)['spec']['template']['spec']['containers'][0]['image']
          for role in ['collector','processor','relay','worker']}
  for name in ['dashboard-budget-renewal','dashboard-report-refresh','dashboard-archive-retention']:
   images.add(resource(docs,'CronJob',name)['spec']['jobTemplate']['spec']['template']['spec']['containers'][0]['image'])
  self.assertEqual(len(images),1)
 def test_staging_pause_preserves_storage_and_stops_schedules(self):
  docs=render('staging-paused')
  for d in docs:
   if d['kind'] in ('Deployment','StatefulSet'):self.assertEqual(d['spec']['replicas'],0)
   if d['kind']=='CronJob':self.assertTrue(d['spec']['suspend'])
  self.assertTrue(any(d['kind']=='PersistentVolumeClaim' for d in docs))
  self.assertFalse(any(d['kind']=='HTTPRoute' for d in docs))
 def test_production_dns_cannot_modify_staging_and_rejects_wrong_namespace(self):
  script=BASE/'production-relay-egress/reconcile.py'
  with patch.dict(os.environ,{'DASHBOARD_RDS_ENVIRONMENT':'production'}):
   spec=importlib.util.spec_from_file_location('prod_dns',script);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
  self.assertEqual(m.NAMESPACE,'dashboard-analytics-production')
  self.assertEqual(m.HOSTNAME,'production.c78qaw6caikt.eu-west-1.rds.amazonaws.com')
  with patch.object(m.Path,'read_text',return_value='dashboard-analytics-staging'):
   with self.assertRaises(m.DiagnosticFailure) as error:m.main()
  self.assertEqual(error.exception.details['error_code'],'PRODUCTION_NAMESPACE_REQUIRED')
  docs=render('production-bootstrap');role=resource(docs,'Role','relay-rds-egress')
  self.assertEqual(role['rules'][0]['resourceNames'],['relay-production-rds'])
  self.assertEqual(script.read_bytes(),(BASE/'staging-relay-egress/reconcile.py').read_bytes())
 def test_selected_all_account_rollout_preserves_scope_and_backup_ownership(self):
  docs=render('production-progress')
  route=resource(docs,'HTTPRoute','dashboard-collector')
  self.assertEqual(route['spec']['rules'][0]['matches'],[{'path':{'type':'Exact','value':'/analytics/events/batch'}}])
  for d in docs:
   if d['kind'] in ('Deployment','StatefulSet'):self.assertNotIn('replicas',d['spec'])
  api_docs=list(yaml.safe_load_all(subprocess.check_output(['kubectl','kustomize',str(ROOT/'manifests/apps/production/backend')],text=True)))
  deployment=resource(api_docs,'Deployment','backend')
  pod=deployment['spec']['template']['spec'];container=next(c for c in pod['containers'] if c['name']=='backend')
  values={e['name']:e.get('value') for e in container['env']}
  self.assertEqual(values['DASHBOARD_PRODUCTION_ALL_ACCOUNTS_ENABLED'],'true')
  self.assertEqual(values['DASHBOARD_STAGING_ALL_ACCOUNTS_ENABLED'],'false')
  self.assertEqual(values['BYTE_PROGRESS_PIPELINE_ENABLED'],'true')
  for k in ['DASHBOARD_RETAINED_HISTORY_ENABLED','DASHBOARD_RETAINED_READ_MODELS_ENABLED','DASHBOARD_DIRECT_READS_ENABLED','DASHBOARD_BACKGROUND_SECTIONS_ENABLED']:
   self.assertEqual(values[k],'true')
  self.assertNotIn('dashboard-runtime',str(container.get('envFrom',[])))
  self.assertTrue(all('dashboard-runtime' not in str(init) for init in pod.get('initContainers',[])))
  self.assertNotIn('dashboard-analytics-staging',str(deployment))
 def test_recovery_alerts_use_cron_ownership_in_both_environments(self):
  for env in ['staging','production']:
   docs=render(env);rules=resource(docs,'PrometheusRule','dashboard-pilot')['spec']['groups'][0]['rules']
   backup=next(r for r in rules if r['alert']=='DashboardAnalyticsBackupFailed')
   self.assertIn('owner_name="analytics-backup"',backup['expr'])
   self.assertIn('kube_cronjob_status_last_successful_time',backup['expr'])
   self.assertTrue(any(r['alert']=='DashboardAnalyticsBackupRecoveryFailed' for r in rules))
if __name__=='__main__':unittest.main()
