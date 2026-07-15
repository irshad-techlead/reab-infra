#!/usr/bin/env sh
set -eu

ENVIRONMENT="${1:-production}"

case "$ENVIRONMENT" in
  production|prod)
    NAMESPACE="gorse-redis-production"
    POD="gorse-redis-master-0"
    ;;
  staging|stg)
    NAMESPACE="gorse-redis-staging"
    POD="gorse-redis-master-0"
    ;;
  *)
    echo "Usage: $0 [production|staging]" >&2
    exit 64
    ;;
esac

echo "Checking Gorse Redis in namespace ${NAMESPACE}..."

MODULES="$(kubectl exec -n "$NAMESPACE" "$POD" -- redis-cli INFO modules)"
echo "$MODULES" | grep -q "module:name=search" || {
  echo "FAIL: Redis Search module is not loaded." >&2
  exit 1
}

if echo "$MODULES" | grep -q "module:name=timeseries"; then
  echo "OK: RedisTimeSeries module is loaded."
else
  echo "WARN: RedisTimeSeries module is not loaded. Gorse recommendations can still work, but metrics writes may log TS.ADD warnings."
fi

INDEXES="$(kubectl exec -n "$NAMESPACE" "$POD" -- redis-cli FT._LIST)"
echo "$INDEXES" | grep -q "gorse_documents" || {
  echo "FAIL: gorse_documents RediSearch index is missing. Restart the gorse deployment after Redis is healthy." >&2
  exit 1
}

echo "OK: Gorse Redis Search index is present."
