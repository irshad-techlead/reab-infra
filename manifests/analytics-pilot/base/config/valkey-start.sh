#!/bin/sh
set -eu
umask 077
role_hash() {
  secret_value="$(printenv "$1")"
  case "$secret_value" in ''|*[!A-Za-z0-9_-]*) exit 1;; esac
  test "${#secret_value}" -ge 32
  printf '%s' "$secret_value" | sha256sum | cut -d' ' -f1
}
operator_hash="$(role_hash VALKEY_OPERATOR_PASSWORD)"
api_hash="$(role_hash VALKEY_API_PASSWORD)"
collector_hash="$(role_hash VALKEY_COLLECTOR_PASSWORD)"
relay_hash="$(role_hash VALKEY_RELAY_PASSWORD)"
processor_hash="$(role_hash VALKEY_PROCESSOR_PASSWORD)"
privacy_hash="$(role_hash VALKEY_PRIVACY_PASSWORD)"
# Optional until the dedicated budget secret has been provisioned. Never fall
# back to operator credentials or prevent existing runtime identities starting.
budget_acl=''
if test -n "${VALKEY_BUDGET_PASSWORD:-}"; then
  budget_hash="$(role_hash VALKEY_BUDGET_PASSWORD)"
  budget_acl="user budget on #${budget_hash} ~analytics:budget:ready:* +get +set +eval +ping +info +select +client|setinfo"
fi
# Valkey #3983: AOF MULTI/EXEC replay checks the disabled default user's ACL.
# Keep authentication disabled (off, no password) while permitting internal
# replay. Named runtime identities retain their separate restricted ACLs.
# https://github.com/valkey-io/valkey/issues/3983
cat > /tmp/analytics-users.acl <<EOF
user default off +@all ~* &*
user operator on #${operator_hash} ~* +@all
user api on #${api_hash} ~dashboard:* ~analytics:account:* ~analytics:content:* ~analytics:issuer-quota:* ~analytics:guest-* %R~analytics:erased:* %R~analytics:collection:paused %R~analytics:budget:ready:* %R~analytics:capacity:healthy +get +mget +set +exists +eval +incr +incrby +expire +pexpire +ping +info +select +client|setinfo
user collector on #${collector_hash} %R~analytics:account:* %R~analytics:content:* %R~analytics:erased:* %R~analytics:collection:paused %R~analytics:budget:ready:* %R~analytics:capacity:healthy ~analytics:event-quota:* ~analytics:budget:day:client:* ~analytics:budget:month:* ~analytics:budget:nanousd:* +get +mget +eval +incr +incrby +expire +pexpire +ping +info +select +client|setinfo
user relay on #${relay_hash} %R~analytics:erased:* %R~analytics:collection:paused %R~analytics:budget:ready:* %R~analytics:capacity:healthy ~analytics:budget:day:core:* ~analytics:budget:month:* ~analytics:budget:nanousd:* +get +mget +eval +incr +incrby +expire +pexpire +ping +info +select +client|setinfo
user processor on #${processor_hash} ~analytics:capacity:healthy +get +set +ping +info +select +client|setinfo
user privacy on #${privacy_hash} ~analytics:erased:* ~analytics:collection:paused +get +mget +set +ping +info +select +client|setinfo
${budget_acl}
EOF
exec valkey-server --port 0 --tls-port 6379 --tls-auth-clients no \
  --tls-ca-cert-file /etc/analytics-tls/ca.crt --tls-cert-file /etc/analytics-tls/tls.crt --tls-key-file /etc/analytics-tls/tls.key \
  --appendonly yes --appendfsync everysec --maxmemory 256mb --maxmemory-policy noeviction --maxclients 200 \
  --aclfile /tmp/analytics-users.acl
