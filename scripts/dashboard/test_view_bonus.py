"""Staging bonus policy consistency; no quota or production activation."""
from pathlib import Path
import subprocess
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[2]
KEYS = ['DASHBOARD_BONUS_VIEWS_ENABLED', 'VIEW_MULTIPLIER_TIERS',
        'DASHBOARD_HISTORICAL_VIEW_MULTIPLIER_TIERS', 'VIEW_BONUS_REVEAL_SECONDS']


class BonusViews(unittest.TestCase):
    def render(self, overlay):
        return list(yaml.safe_load_all(subprocess.check_output(
            ['kubectl', 'kustomize', str(ROOT / 'manifests/analytics-pilot' / overlay)], text=True)))

    def test_api_and_analytics_use_the_same_explicit_policy(self):
        deployment = yaml.safe_load((ROOT / 'manifests/apps/staging/backend/deployment.yaml').read_text())
        container = next(c for c in deployment['spec']['template']['spec']['containers'] if c['name'] == 'backend')
        env = {e['name']: e.get('value') for e in container['env']}
        docs = self.render('staging-cohort')
        runtime = next(d['data'] for d in docs if d['kind'] == 'ConfigMap' and d['metadata']['name'] == 'analytics-runtime')
        for key in KEYS:
            self.assertEqual(env[key], runtime[key], key)
        self.assertEqual(runtime['DASHBOARD_BONUS_VIEWS_ENABLED'], 'true')
        self.assertEqual(runtime['DASHBOARD_HISTORICAL_VIEW_MULTIPLIER_TIERS'], '0:4,10:7,30:10')
        self.assertEqual(runtime['ANALYTICS_BATCHES_MONTH'], '60000')
        self.assertEqual(runtime['ANALYTICS_VARIABLE_BUDGET_NANOUSD'], '1000000000')
        for d in docs:
            if d['kind'] == 'Deployment':
                container = d['spec']['template']['spec']['containers'][0]
            elif d['kind'] == 'CronJob' and d['metadata']['name'] == 'dashboard-report-refresh':
                container = d['spec']['jobTemplate']['spec']['template']['spec']['containers'][0]
            else:
                continue
            configured = {e['name']: e for e in container.get('env', [])}
            for key in ['VIEW_MULTIPLIER_TIERS', 'VIEW_BONUS_REVEAL_SECONDS']:
                self.assertEqual(configured[key]['valueFrom']['configMapKeyRef'],
                                 {'name': 'analytics-runtime', 'key': key})

    def test_production_and_paused_overlays_do_not_enable_bonus_views(self):
        for overlay in ['staging', 'production']:
            for d in self.render(overlay):
                if d['kind'] == 'ConfigMap' and d['metadata']['name'] == 'analytics-runtime':
                    self.assertNotEqual(d['data'].get('DASHBOARD_BONUS_VIEWS_ENABLED'), 'true')
        production = (ROOT / 'manifests/apps/production/backend/deployment.yaml').read_text()
        self.assertNotIn('DASHBOARD_BONUS_VIEWS_ENABLED', production)


if __name__ == '__main__':
    unittest.main()
