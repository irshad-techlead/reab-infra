"""Run the shipped TLS/ACL startup script and prove Lua counters survive AOF replay.

Only disposable local Docker state is used; no cloud or application credentials.
"""
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "valkey/valkey@sha256:3b55fbaa0cd93cf0d9d961f405e4dfcc70efe325e2d84da207a0a8e6d8fde4f9"


class RestartTest(unittest.TestCase):
    def test_replay_preserves_budget_and_runtime_permissions(self):
        name = "reab-valkey-restart-" + secrets.token_hex(4)
        password = "local_fixture_" + secrets.token_hex(24)
        def run(*args):
            return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT).strip()
        def cli(*args, user="operator", authenticated=True):
            command = ["docker", "exec"]
            if authenticated:
                command += ["-e", "REDISCLI_AUTH=" + password]
            command += [name, "valkey-cli", "--tls", "--cacert", "/etc/analytics-tls/ca.crt", "-h", "localhost", "--raw"]
            if authenticated:
                command += ["--user", user]
            return run(*command, *args)
        def ready():
            for _ in range(50):
                try:
                    if cli("PING") == "PONG":
                        return
                except subprocess.CalledProcessError:
                    pass
                time.sleep(.1)
            self.fail("Fixture did not become ready")
        with tempfile.TemporaryDirectory(prefix="reab-valkey-restart-") as directory:
            root = Path(directory); tls = root / "tls"; tls.mkdir()
            run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                "-keyout", str(tls / "tls.key"), "-out", str(tls / "tls.crt"))
            (tls / "ca.crt").write_bytes((tls / "tls.crt").read_bytes())
            command = ["docker", "run", "-d", "--name", name,
                       "--mount", f"type=bind,source={tls},target=/etc/analytics-tls,readonly",
                       "--mount", f"type=bind,source={ROOT / 'manifests/analytics-pilot/base/config/valkey-start.sh'},target=/fixture/start.sh,readonly"]
            for role in ["OPERATOR", "API", "COLLECTOR", "RELAY", "PROCESSOR", "PRIVACY", "BUDGET"]:
                command += ["-e", f"VALKEY_{role}_PASSWORD={password}"]
            try:
                run(*command, "--entrypoint", "sh", IMAGE, "/fixture/start.sh")
                ready()
                self.assertIn("NOAUTH", cli("PING", authenticated=False))
                self.assertIn("WRONGPASS", cli("PING", user="default"))
                self.assertIn("NOPERM", cli("SET", "analytics:collection:paused", "0", user="collector"))
                self.assertIn("NOPERM", cli("SET", "analytics:budget:month:fixture", "0", user="api"))
                self.assertEqual(cli("EVAL", "redis.call('SET',KEYS[1],ARGV[1],'PXAT',ARGV[2]); return 1", "1",
                    "analytics:budget:ready:fixture", "proof", str(int(time.time() * 1000) + 60000), user="budget"), "1")
                for protected in ["analytics:collection:paused", "analytics:budget:nanousd:fixture", "analytics:budget:month:fixture", "analytics:erased:fixture"]:
                    self.assertIn("NOPERM", cli("SET", protected, "0", user="budget"))
                    self.assertIn("NOPERM", cli("EVAL", "redis.call('SET',KEYS[1],'0'); return 1", "1", protected, user="budget"))
                self.assertIn("NOPERM", cli("INCR", "analytics:budget:ready:fixture", user="budget"))
                guest_reservation = "if redis.call('EXISTS',KEYS[1])==1 then return 0 end; redis.call('SET',KEYS[1],'1','EX',8640000); return 1"
                self.assertEqual(cli("EVAL", guest_reservation, "1", "analytics:guest-session:fixture", user="api"), "1")
                self.assertEqual(cli("EVAL", guest_reservation, "1", "analytics:guest-session:fixture", user="api"), "0")
                self.assertIn("NOPERM", cli("SET", "analytics:guest-session:fixture", "1", user="collector"))
                self.assertEqual(cli("SET", "analytics:collection:paused", "1"), "OK")
                self.assertEqual(cli("SET", "analytics:erased:fixture", "1", user="privacy"), "OK")
                lua = "redis.call('INCRBY',KEYS[1],7); redis.call('INCR',KEYS[2]); redis.call('EXPIRE',KEYS[1],3600); return 1"
                self.assertEqual(cli("EVAL", lua, "2", "analytics:budget:nanousd:fixture", "analytics:budget:month:fixture", user="relay"), "1")
                run("docker", "stop", "--time", "15", name)
                run("docker", "start", name)
                ready()
                self.assertEqual(cli("MGET", "analytics:budget:nanousd:fixture", "analytics:budget:month:fixture", "analytics:collection:paused", "analytics:erased:fixture"), "7\n1\n1\n1")
                self.assertIn("NOAUTH", cli("PING", authenticated=False))
                self.assertIn("WRONGPASS", cli("PING", user="default"))
                self.assertNotIn("CRITICAL", run("docker", "logs", name))
            finally:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)


if __name__ == "__main__":
    unittest.main()
