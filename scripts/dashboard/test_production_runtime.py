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
 def test_selected_rollout_is_private_with_independent_backup_recovery(self):
  docs=render('production-rollout')
  self.assertFalse(any(d['kind']=='HTTPRoute' for d in docs))
  self.assertFalse(resource(docs,'CronJob','analytics-backup-recovery')['spec']['suspend'])
  self.assertTrue(resource(docs,'CronJob','analytics-backup')['spec']['suspend'])
  self.assertTrue(resource(docs,'CronJob','dashboard-report-refresh')['spec']['suspend'])
  for d in docs:
   if d['kind'] in ('Deployment','StatefulSet'):self.assertNotIn('replicas',d['spec'])
  api=Path(ROOT/'manifests/apps/production/backend/deployment.yaml').read_text()
  self.assertNotIn('DASHBOARD_PRODUCTION_ALL_ACCOUNTS_ENABLED',api)
  self.assertNotIn('dashboard-runtime',api)
 def test_recovery_alerts_use_cron_ownership_in_both_environments(self):
  for env in ['staging','production']:
   docs=render(env);rules=resource(docs,'PrometheusRule','dashboard-pilot')['spec']['groups'][0]['rules']
   backup=next(r for r in rules if r['alert']=='DashboardAnalyticsBackupFailed')
   self.assertIn('owner_name="analytics-backup"',backup['expr'])
   self.assertIn('kube_cronjob_status_last_successful_time',backup['expr'])
   self.assertTrue(any(r['alert']=='DashboardAnalyticsBackupRecoveryFailed' for r in rules))
if __name__=='__main__':unittest.main()
