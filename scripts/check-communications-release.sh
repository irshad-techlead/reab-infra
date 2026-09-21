#!/usr/bin/env bash

set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
production_dir="${repo_dir}/manifests/apps/production"
rendered_manifest="$(mktemp -t reab-production-render.XXXXXX)"
trap 'rm -f "${rendered_manifest}"' EXIT

usage() {
  cat <<'EOF'
Usage: scripts/check-communications-release.sh [--live] [--snapshots]

  --live       Perform read-only production Kubernetes checks.
  --snapshots  Verify the latest automated RDS snapshots are available and
               no more than 24 hours old. Requires BACKEND_DB_INSTANCE_ID and
               TOPUP_DB_INSTANCE_ID.
EOF
}

live_checks=false
snapshot_checks=false

while (($# > 0)); do
  case "$1" in
    --live) live_checks=true ;;
    --snapshots) snapshot_checks=true ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

for command_name in kubectl awk grep; do
  command -v "${command_name}" >/dev/null || {
    echo "Required command not found: ${command_name}" >&2
    exit 1
  }
done

kubectl kustomize "${production_dir}" >"${rendered_manifest}"

assert_env() {
  local variable_name="$1"
  local expected_value="$2"

  if ! awk -v target="${variable_name}" -v expected="${expected_value}" '
    $1 == "-" && $2 == "name:" && $3 == target {
      waiting = 1
      seen = 1
      next
    }
    waiting && $1 == "value:" {
      value = $2
      gsub(/^"|"$/, "", value)
      if (value == expected) matched = 1
      waiting = 0
    }
    END { exit !(seen && matched) }
  ' "${rendered_manifest}"; then
    echo "Unsafe or missing rendered value: ${variable_name}=${expected_value}" >&2
    exit 1
  fi
}

assert_env AUTOMATION_ENGINE_ENABLED true
assert_env AUTOMATION_DELIVERY_ENABLED false
assert_env AUTOMATION_SIGNAL_SCANS_ENABLED false
assert_env AUTOMATION_TEST_BATCH_ENABLED false
assert_env AUTOMATION_DELIVERY_ALLOWLIST_USER_IDS 0
assert_env AUTOMATION_GLOBAL_WEEKLY_CAP 3
assert_env REAB_API_BASE_URL http://backend
assert_env REAB_WEB_BASE_URL https://www.reab.com
assert_env REAB_ADMIN_BASE_URL https://admin.reab.com
assert_env TOPUP_STALE_PAYMENT_PENDING_MINUTES 60

if ! awk '
  $0 == "---" { kind = ""; name = ""; in_metadata = 0; next }
  $1 == "kind:" { kind = $2 }
  $1 == "metadata:" && name == "" { in_metadata = 1; next }
  in_metadata && $1 == "name:" { name = $2; in_metadata = 0 }
  kind == "Deployment" && name == "topup" &&
    $1 == "maxUnavailable:" && $2 == "0" { safe = 1 }
  END { exit !safe }
' "${rendered_manifest}"; then
  echo "Unsafe or missing TopUp rolling strategy: maxUnavailable must be 0" >&2
  exit 1
fi

if ! awk '
  $0 == "---" {
    kind = ""; name = ""; in_metadata = 0; in_readiness = 0
    next
  }
  $1 == "kind:" { kind = $2 }
  $1 == "metadata:" && name == "" { in_metadata = 1; next }
  in_metadata && $1 == "name:" { name = $2; in_metadata = 0 }
  kind == "Deployment" && name == "topup" &&
    $1 == "minReadySeconds:" && $2 == "10" { stable = 1 }
  kind == "Deployment" && name == "topup" &&
    $1 == "readinessProbe:" { in_readiness = 1; readiness = 1; next }
  in_readiness && $1 == "tcpSocket:" { tcp = 1; next }
  in_readiness && $1 == "port:" && $2 == "3000" { port = 1 }
  END { exit !(stable && readiness && tcp && port) }
' "${rendered_manifest}"; then
  echo "Unsafe or missing TopUp readiness gate on TCP port 3000" >&2
  exit 1
fi

echo "PASS: production manifests render with shadow mode and zero-downtime TopUp rollout settings."

if [[ "${live_checks}" == true ]]; then
  echo "Kubernetes context: $(kubectl config current-context)"
  if ! kubectl get namespace production --request-timeout=10s >/dev/null; then
    echo "Unable to read the production cluster. Refresh the AWS/Kubernetes session and retry." >&2
    exit 1
  fi

  for secret_name in backend-secrets topup-secrets; do
    ready_status="$(kubectl -n production get externalsecret "${secret_name}" \
      -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}')"
    if [[ "${ready_status}" != "True" ]]; then
      echo "ExternalSecret ${secret_name} is not Ready (status=${ready_status:-missing})." >&2
      exit 1
    fi
  done
  echo "PASS: production ExternalSecrets are Ready."

  kubectl -n production get deployment backend frontend admin topup \
    -o custom-columns='NAME:.metadata.name,READY:.status.readyReplicas,DESIRED:.spec.replicas,IMAGE:.spec.template.spec.containers[0].image'

  internal_api_key_missing=false
  for secret_name in backend-secrets topup-secrets; do
    if ! kubectl -n production get secret "${secret_name}" \
      -o jsonpath='{.data.REAB_INTERNAL_API_KEY}' | grep -q .; then
      echo "Missing REAB_INTERNAL_API_KEY in ${secret_name}" >&2
      internal_api_key_missing=true
    fi
  done
  if [[ "${internal_api_key_missing}" == true ]]; then
    exit 1
  fi
  echo "PASS: shared internal API key is present in both secrets (value not printed)."
fi

if [[ "${snapshot_checks}" == true ]]; then
  command -v aws >/dev/null || {
    echo "Required command not found: aws" >&2
    exit 1
  }
  command -v python3 >/dev/null || {
    echo "Required command not found: python3" >&2
    exit 1
  }
  : "${BACKEND_DB_INSTANCE_ID:?Set BACKEND_DB_INSTANCE_ID for snapshot checks}"
  : "${TOPUP_DB_INSTANCE_ID:?Set TOPUP_DB_INSTANCE_ID for snapshot checks}"

  verify_snapshot() {
    local instance_id="$1"
    local snapshot_json
    snapshot_json="$(aws rds describe-db-snapshots \
      --db-instance-identifier "${instance_id}" \
      --snapshot-type automated \
      --query 'reverse(sort_by(DBSnapshots,&SnapshotCreateTime))[0]' \
      --output json)"

    SNAPSHOT_JSON="${snapshot_json}" python3 - "${instance_id}" <<'PY'
import datetime
import json
import os
import sys

instance_id = sys.argv[1]
snapshot = json.loads(os.environ["SNAPSHOT_JSON"])
if not snapshot:
    raise SystemExit(f"No automated snapshot found for {instance_id}")

status = snapshot.get("Status")
created_raw = snapshot.get("SnapshotCreateTime")
if status != "available" or not created_raw:
    raise SystemExit(
        f"Latest snapshot for {instance_id} is not available: status={status}"
    )

created = datetime.datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
age = datetime.datetime.now(datetime.timezone.utc) - created
if age > datetime.timedelta(hours=24):
    raise SystemExit(
        f"Latest automated snapshot for {instance_id} is {age} old (limit: 24h)"
    )

print(
    "PASS: automated snapshot",
    snapshot.get("DBSnapshotIdentifier"),
    f"for {instance_id} is available and {age} old.",
)
PY
  }

  verify_snapshot "${BACKEND_DB_INSTANCE_ID}"
  verify_snapshot "${TOPUP_DB_INSTANCE_ID}"
fi
