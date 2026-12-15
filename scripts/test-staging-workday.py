import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "manifests/apps/staging/schedule"))
import reconcile as job


class Workday(unittest.TestCase):
    def test_dubai_hours(self):
        for stamp, expected in [("2026-12-14T03:29", False), ("2026-12-14T03:30", True),
                                ("2026-12-18T15:59", True), ("2026-12-18T16:00", False),
                                ("2026-12-19T08:00", False), ("2026-12-20T08:00", False)]:
            now = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
            self.assertEqual(job.open_now(now, None), expected)
            self.assertTrue(job.open_now(now, int(now.timestamp()) + 60))
            self.assertEqual(job.open_now(now, int(now.timestamp())), expected)

    @patch.dict(job.os.environ, {"STAGING_ALWAYS_ON": "true"})
    def test_continuous(self):
        for date in ("2026-12-15T19:59", "2026-12-19T21:00", "2026-12-20T03:00"):
            self.assertTrue(job.open_now(datetime.fromisoformat(date).replace(tzinfo=timezone.utc), None))

    def test_cycle(self):
        counts, writes, annotations = {}, [], {}
        def simulate(path, patch=None):
            self.assertNotIn("production", path)
            if path == job.KEDA:
                if patch:
                    for key, val in patch["metadata"]["annotations"].items():
                        if val is None:
                            annotations.pop(key)
                        else:
                            annotations[key] = val
                    writes.append("keda")
                return {"metadata": {"resourceVersion": "1", "annotations": annotations}}
            name = path.split("/")[-2]
            if patch:
                counts[name] = patch["spec"]["replicas"]
                writes.append(name)
            value = counts.get(name, 1)
            return {"metadata": {"resourceVersion": "2"}, "spec": {"replicas": value} if value else {}, "status": {"replicas": value}}
        with patch.object(job, "api", simulate), patch.object(job.time, "sleep") as warmup:
            job.reconcile(True)
            self.assertFalse(writes)
            job.reconcile(False)
            self.assertEqual(annotations[job.PAUSE], "0")
            self.assertEqual(set(writes), set(job.APPS) | {"keda"})
            counts["backend"] = 0
            job.reconcile(False)
            self.assertEqual(set(writes), set(job.APPS) | {"keda"} | {t[2] for t in job.STORES})
            writes.clear()
            job.reconcile(False)
            self.assertFalse(writes)
            job.reconcile(True)
            warmup.assert_called_once_with(60)
            self.assertEqual(writes[:len(job.STORES)], [t[2] for t in job.STORES])
            self.assertFalse(annotations)
            self.assertTrue(all(counts[k] == n for k,n in job.APPS.items()))
            self.assertNotIn("backend", writes)
            counts["topup"] = 3
            writes.clear()
            job.reconcile(True)
            self.assertFalse(writes)
            annotations[job.PAUSE] = "2"
            with self.assertRaises(RuntimeError):
                job.reconcile(False)
            self.assertEqual(annotations[job.PAUSE], "2")


if __name__ == "__main__":
    unittest.main()
