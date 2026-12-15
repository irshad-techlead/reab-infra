#!/usr/bin/env python3
"""Temporarily wake staging for team testing without opening public access."""
import argparse
import json
import subprocess
from datetime import datetime, timedelta, timezone

CONTEXT = "arn:aws:eks:eu-west-1:851725225123:cluster/reab"
GROUP = "eks-search-staging-1b-50d139e8-6d59-eb73-7e56-31e19c5f8690"
AWS = ["aws", "--profile", "reab", "--region", "eu-west-1", "autoscaling"]
DUBAI = timezone(timedelta(hours=4))


def wake_search(now, expiry, dry):
    # Only allow an extension during an off-hours window. Never schedule
    # an override stop that could interrupt the normal weekday startup.
    if now.weekday() < 5 and 465 <= now.hour * 60 + now.minute < 1200:
        raise SystemExit("Search is on its normal weekday schedule. Omit --search.")
    data = json.loads(subprocess.check_output(AWS + [
        "describe-auto-scaling-groups", "--auto-scaling-group-names", GROUP, "--output", "json"]))
    group, = data["AutoScalingGroups"]
    if group["AutoScalingGroupName"] != GROUP or group["MaxSize"] > 1:
        raise SystemExit("Unexpected staging search configuration")
    start = now.replace(hour=7, minute=45, second=0, microsecond=0)
    while start <= now or start.weekday() >= 5:
        start += timedelta(days=1)
    if expiry >= start - timedelta(minutes=5):
        raise SystemExit("Use a shorter search override ending before the next weekday startup.")
    if dry:
        return
    # Schedule automatic shutdown first. Reusing the name replaces an older deadline.
    subprocess.run(AWS + ["put-scheduled-update-group-action", "--auto-scaling-group-name", GROUP,
                          "--scheduled-action-name", "temporary-staging-test-stop",
                          "--start-time", expiry.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                          "--min-size", "0", "--max-size", "0", "--desired-capacity", "0"], check=True)
    subprocess.run(AWS + ["update-auto-scaling-group", "--auto-scaling-group-name", GROUP,
                          "--min-size", "1", "--max-size", "1", "--desired-capacity", "1"], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("minutes", type=int, help="1–720 from now, or 0 to resume normal app scheduling")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--search", action="store_true", help="also wake the dedicated staging search worker")
    args = parser.parse_args()
    if not 0 <= args.minutes <= 720 or (args.search and args.minutes < 10):
        parser.error("minutes must be between 0 and 720, minimum 10 with --search")
    now = datetime.now(DUBAI)
    expiry = now + timedelta(minutes=args.minutes)
    expires = int(expiry.timestamp()) if args.minutes else 0
    command = ["kubectl", "--context", CONTEXT, "-n", "staging", "annotate",
               "cronjob/staging-workday", f"ops.reab.com/awake-until={expires}", "--overwrite"]
    subprocess.run(command + ["--dry-run=server"], check=True)
    if args.search:
        wake_search(now, expiry, args.dry_run)
    if not args.dry_run:
        subprocess.run(command, check=True)
    if expires:
        print("Override deadline", expiry.isoformat())


if __name__ == "__main__":
    main()
