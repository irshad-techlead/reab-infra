import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "backup", Path(__file__).with_name("snapshot-backup.py")
)
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


def generation(name, count=3, state="completed"):
    return [
        dict(
            SnapshotId=f"{name}-{i}",
            VolumeId=f"volume-{i}",
            State=state,
            Tags=[dict(Key="BackupGeneration", Value=name)],
        )
        for i in range(count)
    ]


class BackupRetention(unittest.TestCase):
    def test_runtime_patches_keep_flux_operational_ownership_and_scale_only_rbac(self):
        import json
        with patch.object(backup, "kube", return_value="") as kube:
            backup.scale("dashboard-analytics-staging", "deployment", "worker", 0)
            args = kube.call_args.args
            self.assertEqual(args[:4], ("dashboard-analytics-staging", "patch", "deployment", "worker"))
            self.assertIn("--subresource=scale", args)
            self.assertIn("--field-manager=flux-client-side-apply", args)
            self.assertEqual(json.loads(args[-1]), {"spec": {"replicas": 0}})
            backup.suspend_cron("dashboard-analytics-staging", "dashboard-report-refresh", True)
            self.assertIn("--field-manager=flux-client-side-apply", kube.call_args.args)

    def test_collector_recovery_keeps_admission_closed_but_requires_private_live_state(self):
        import json
        from unittest.mock import MagicMock
        pod={"metadata": {}, "status": {"phase": "Running", "podIP": "10.0.2.15"}}
        response=MagicMock()
        response.__enter__.return_value.read.return_value=json.dumps({"status": "ready", "admission": "closed"}).encode()
        opener=MagicMock();opener.open.return_value=response
        with patch.object(backup,"kube",return_value=json.dumps({"items":[pod]})), patch.object(backup,"build_opener",return_value=opener):
            self.assertTrue(backup.collector_recovered("dashboard-analytics-staging",1,lambda:None))
            response.__enter__.return_value.read.return_value=b'{"status":"failed"}'
            self.assertFalse(backup.collector_recovered("dashboard-analytics-staging",1,lambda:None))
            response.__enter__.return_value.read.return_value=b'{"status":"ready","admission":"closed"}'
            pod["status"]["podIP"]="203.0.113.1"
            with patch.object(backup,"kube",return_value=json.dumps({"items":[pod]})):
                self.assertFalse(backup.collector_recovered("dashboard-analytics-staging",1,lambda:None))

    def test_collector_admission_does_not_block_process_recovery_or_mask_other_workload_failures(self):
        import json
        workload={"metadata":{"generation":1},"spec":{"replicas":1},"status":{"observedGeneration":1,"availableReplicas":0}}
        with patch.object(backup,"kube",return_value=json.dumps(workload)),patch.object(backup,"collector_recovered",return_value=True) as recovery:
            backup.wait_ready("dashboard-analytics-staging","deployment","collector",1,lambda:None)
            self.assertEqual(recovery.call_count,1)
        with patch.object(backup,"kube",return_value=json.dumps(workload)),patch.object(backup,"collector_recovered",return_value=True) as recovery,patch.object(backup.time,"monotonic",side_effect=[0,76]):
            with self.assertRaises(RuntimeError):
                backup.wait_ready("dashboard-analytics-staging","deployment","processor",1,lambda:None)
            recovery.assert_not_called()
    def test_terminal_maintenance_pods_do_not_prevent_a_cold_backup(self):
        import json

        with patch.object(
            backup,
            "kube",
            return_value=json.dumps(
                {
                    "items": [
                        {"status": {"phase": "Succeeded"}},
                        {"status": {"phase": "Failed"}},
                    ]
                }
            ),
        ):
            backup.wait_gone("dashboard-analytics-staging", ["worker"])

    def test_arbitrary_schedules_cannot_be_injected_into_a_recovery_journal(self):
        import json

        state = {
            "replicas": {f"{kind}/{name}": 0 for kind, name in backup.WORKLOADS},
            "cron_suspensions": {"unrelated-production-job": False},
        }
        with self.assertRaises(ValueError):
            backup.state_of({"data": {"state": json.dumps(state)}})

    def test_keep_two_complete_generations(self):
        rows = generation("20261019") + generation("20261020") + generation("20261021")
        self.assertEqual(
            set(backup.obsolete_snapshots(rows)),
            {"20261019-0", "20261019-1", "20261019-2"},
        )

    def test_partial_or_pending_generation_never_evicts_a_usable_backup(self):
        rows = (
            generation("20261019")
            + generation("20261020")
            + generation("20261021", 2)
            + generation("20261022", 3, "pending")
        )
        self.assertEqual(backup.obsolete_snapshots(rows), [])

    def test_duplicate_volume_is_not_a_complete_generation(self):
        rows = generation("20261019") + generation("20261020") + generation("20261021")
        rows[-1]["VolumeId"] = rows[-2]["VolumeId"]
        self.assertEqual(backup.obsolete_snapshots(rows), [])

    def test_empty_cli_success_is_not_a_prune_failure(self):
        with patch.object(backup, "command", return_value=""):
            self.assertEqual(
                backup.aws("ec2", "delete-snapshot", "--snapshot-id", "fixture"), {}
            )


class BackupCancellation(unittest.TestCase):
    def setUp(self):
        import json, tempfile, os

        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "state.json"
        self.marker = Path(self.tmp.name) / "marker"
        self.original = {
            f"{k}/{n}": (0 if n in ["collector", "relay"] else 1)
            for k, n in backup.WORKLOADS
        }
        self.original_crons = {
            "dashboard-report-refresh": False,
            "dashboard-archive-retention": True,
        }
        self.state.write_text(
            json.dumps(
                dict(
                    replicas=self.original,
                    cron_suspensions=self.original_crons,
                    events=[],
                    journal={
                        "metadata": {"name": backup.JOURNAL, "resourceVersion": "1"},
                        "data": {},
                    },
                )
            )
        )
        self.env = dict(
            os.environ,
            ANALYTICS_BACKUP_EXECUTE="true",
            POD_NAME="original",
            POD_UID="original-uid",
            FIXTURE_STATE=str(self.state),
            FIXTURE_MARKER=str(self.marker),
        )
        self.children = []

    def tearDown(self):
        for p in self.children:
            if p.poll() is None:
                p.kill()
                p.wait()
        for p in self.children:
            if p.stderr:
                p.stderr.close()
        self.tmp.cleanup()

    def run_child(self, mode="--execute", **extra):
        import subprocess, sys

        p = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).with_name("backup_fixture.py")),
                "dashboard-analytics-staging",
                mode,
            ],
            env=dict(self.env, **extra),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.children.append(p)
        return p

    def stopped(self, p):
        import time

        until = time.monotonic() + 10
        while not self.marker.exists():
            if p.poll() is not None:
                self.fail(p.communicate()[1])
            if time.monotonic() > until:
                self.fail("Fixture did not reach shutdown")
            time.sleep(0.02)

    def read(self):
        import json

        return json.loads(self.state.read_text())

    def test_sigterm_restores_original_counts_and_database_readiness_first(self):
        import signal

        p = self.run_child()
        self.stopped(p)
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=10)
        value = self.read()
        self.assertEqual(value["replicas"], self.original)
        self.assertEqual(value["cron_suspensions"], self.original_crons)
        self.assertEqual(value["journal"]["data"]["state"], "{}")
        events = value["events"]
        first_app = events.index("scale:deployment/collector:0", 7)
        self.assertLess(events.index("ready:statefulset/report-db"), first_app)
        self.assertLess(
            events.index("suspend:dashboard-report-refresh:True"),
            events.index("scale:deployment/collector:0"),
        )
        self.assertLess(
            events.index("ready:statefulset/report-db"),
            events.index("suspend:dashboard-report-refresh:False"),
        )

    def test_sigkill_cannot_overwrite_journal_and_independent_recovery_restores_it(
        self,
    ):
        p = self.run_child()
        self.stopped(p)
        p.kill()
        p.wait()
        self.assertTrue(all(v == 0 for v in self.read()["replicas"].values()))
        retry = self.run_child()
        retry.wait(timeout=10)
        self.assertNotEqual(retry.returncode, 0)
        recovered = self.run_child(
            "--recover", POD_NAME="recovery", POD_UID="recovery-uid"
        )
        recovered.wait(timeout=10)
        self.assertEqual(recovered.returncode, 0, recovered.communicate()[1])
        self.assertEqual(self.read()["replicas"], self.original)

    def test_live_backup_owner_is_never_recovered_over(self):
        import json

        p = self.run_child()
        self.stopped(p)
        value = self.read()
        value["owner_active"] = True
        self.state.write_text(json.dumps(value))
        recovery = self.run_child(
            "--recover", POD_NAME="recovery", POD_UID="recovery-uid"
        )
        recovery.wait(timeout=10)
        self.assertTrue(all(v == 0 for v in self.read()["replicas"].values()))

    def test_killed_recovery_itself_resumes_from_the_original_journal(self):
        p = self.run_child()
        self.stopped(p)
        p.kill()
        p.wait()
        self.marker.unlink()
        recovery = self.run_child(
            "--recover",
            POD_NAME="recovery",
            POD_UID="recovery-uid",
            FIXTURE_KILL_RECOVERY="true",
        )
        self.stopped(recovery)
        recovery.kill()
        recovery.wait()
        resumed = self.run_child(
            "--recover", POD_NAME="recovery2", POD_UID="recovery2-uid"
        )
        resumed.wait(timeout=10)
        self.assertEqual(resumed.returncode, 0, resumed.communicate()[1])
        self.assertEqual(self.read()["replicas"], self.original)


if __name__ == "__main__":
    unittest.main()
