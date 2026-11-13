"""Render the isolated pilot manifests. Requires PyYAML 6.0.3; never calls AWS/kubectl."""

from pathlib import Path
from copy import deepcopy
import yaml

ROOT = Path(__file__).parent
BASE = ROOT / "base"
BASE.mkdir(parents=True, exist_ok=True)


def write(path, docs):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump_all(docs, sort_keys=False))


def resource(api, kind, name, spec):
    return dict(apiVersion=api, kind=kind, metadata=dict(name=name), spec=spec)


def limits(cpu, memory, max_cpu, max_memory):
    return dict(
        requests=dict(cpu=cpu, memory=memory, **{"ephemeral-storage": "128Mi"}),
        limits=dict(cpu=max_cpu, memory=max_memory, **{"ephemeral-storage": "2Gi"}),
    )


objects = []
objects.append(
    resource(
        "v1",
        "ResourceQuota",
        "analytics-budget",
        dict(
            hard={
                "requests.cpu": "1600m",
                "limits.cpu": "4",
                "requests.memory": "11Gi",
                "limits.memory": "12Gi",
                "requests.storage": "120Gi",
                "persistentvolumeclaims": "3",
                "pods": "11",
            }
        ),
    )
)
objects.append(
    resource(
        "v1",
        "LimitRange",
        "analytics-defaults",
        dict(
            limits=[
                dict(
                    type="Container",
                    defaultRequest=dict(cpu="50m", memory="128Mi"),
                    default=dict(cpu="500m", memory="512Mi"),
                )
            ]
        ),
    )
)
objects.append(
    resource(
        "networking.k8s.io/v1",
        "NetworkPolicy",
        "default-deny",
        dict(podSelector={}, policyTypes=["Ingress", "Egress"]),
    )
)
objects.append(
    resource(
        "networking.k8s.io/v1",
        "NetworkPolicy",
        "dns-and-dependencies",
        dict(
            podSelector={},
            policyTypes=["Egress"],
            egress=[
                dict(
                    to=[
                        dict(
                            namespaceSelector=dict(
                                matchLabels={
                                    "kubernetes.io/metadata.name": "kube-system"
                                }
                            )
                        )
                    ],
                    ports=[
                        dict(protocol="UDP", port=53),
                        dict(protocol="TCP", port=53),
                    ],
                ),
                dict(
                    to=[dict(podSelector={})],
                    ports=[dict(protocol="TCP", port=p) for p in [3306, 6379, 8443]],
                ),
                dict(
                    to=[
                        dict(
                            ipBlock=dict(
                                cidr="0.0.0.0/0", **{"except": ["169.254.169.254/32"]}
                            )
                        )
                    ],
                    ports=[dict(protocol="TCP", port=443)],
                ),
            ],
        ),
    )
)
objects.append(
    resource(
        "networking.k8s.io/v1",
        "NetworkPolicy",
        "relay-to-outbox",
        dict(
            podSelector=dict(matchLabels={"app": "relay"}),
            policyTypes=["Egress"],
            egress=[
                dict(
                    to=[dict(ipBlock=dict(cidr="10.0.0.0/16"))],
                    ports=[dict(protocol="TCP", port=3306)],
                )
            ],
        ),
    )
)
objects.append(
    resource(
        "networking.k8s.io/v1",
        "NetworkPolicy",
        "internal-tls",
        dict(
            podSelector=dict(matchLabels={"analytics-role": "database"}),
            policyTypes=["Ingress"],
            ingress=[
                dict(
                    _from=[dict(podSelector={})],
                    ports=[dict(protocol="TCP", port=p) for p in [3306, 6379, 8443]],
                )
            ],
        ),
    )
)
objects[-1]["spec"]["ingress"][0]["from"] = objects[-1]["spec"]["ingress"][0].pop(
    "_from"
)
objects.append(resource("networking.k8s.io/v1", "NetworkPolicy", "collector-recovery-health", dict(
    podSelector=dict(matchLabels={"app": "collector"}), policyTypes=["Ingress"],
    ingress=[{"from": [dict(podSelector=dict(matchLabels={"app": name})) for name in ["backup", "backup-recovery"]],
              "ports": [dict(protocol="TCP", port=3011)]}]
)))
objects.append(resource("networking.k8s.io/v1", "NetworkPolicy", "collector-recovery-egress", dict(
    podSelector=dict(matchExpressions=[dict(key="app",operator="In",values=["backup","backup-recovery"])]),
    policyTypes=["Egress"],egress=[dict(to=[dict(podSelector=dict(matchLabels={"app":"collector"}))],
                                    ports=[dict(protocol="TCP",port=3011)])]
)))
objects.append(
    resource(
        "networking.k8s.io/v1",
        "NetworkPolicy",
        "collector-from-gateway",
        dict(
            podSelector=dict(matchLabels={"app": "collector"}),
            policyTypes=["Ingress"],
            ingress=[
                {
                    "from": [
                        dict(
                            namespaceSelector=dict(
                                matchLabels={"kubernetes.io/metadata.name": "envoy"}
                            )
                        )
                    ],
                    "ports": [dict(protocol="TCP", port=3011)],
                }
            ],
        ),
    )
)
objects.append(
    resource("cert-manager.io/v1", "Issuer", "analytics-bootstrap", dict(selfSigned={}))
)
objects.append(
    resource(
        "cert-manager.io/v1",
        "Certificate",
        "analytics-ca",
        dict(
            isCA=True,
            commonName="dashboard-pilot-ca",
            secretName="analytics-ca",
            duration="8760h",
            renewBefore="720h",
            issuerRef=dict(name="analytics-bootstrap", kind="Issuer"),
        ),
    )
)
objects.append(
    resource(
        "cert-manager.io/v1",
        "Issuer",
        "analytics-ca",
        dict(ca=dict(secretName="analytics-ca")),
    )
)
objects.append(
    resource(
        "cert-manager.io/v1",
        "Certificate",
        "analytics-server",
        dict(
            secretName="analytics-server-tls",
            duration="2160h",
            renewBefore="360h",
            issuerRef=dict(name="analytics-ca", kind="Issuer"),
            ipAddresses=["127.0.0.1"],
            dnsNames=["clickhouse", "report-db", "analytics-state"],
        ),
    )
)
tls_volume = dict(
    name="tls", secret=dict(secretName="analytics-server-tls", defaultMode=0o440)
)
config_volume = dict(
    name="config", configMap=dict(name="analytics-config", defaultMode=0o444)
)
configs = {
    "NODE_ENV": "production",
    "AWS_REGION": "eu-west-1",
    "AWS_EC2_METADATA_DISABLED": "true",
    "ANALYTICS_TRANSPORT": "tos_sqs",
    "ANALYTICS_BUDGET_PROFILE": "pilot200",
    "ANALYTICS_COLLECTION_ENABLED": "false",
    "DASHBOARD_GUEST_COLLECTION_ENABLED": "false",
    "DASHBOARD_LEARNING_INTERACTIONS_ENABLED": "false",
    "BYTE_PROGRESS_PIPELINE_ENABLED": "false",
    "ANALYTICS_PROCESSOR_ENABLED": "false",
    "ANALYTICS_MEASUREMENT_REDUCER_ENABLED": "false",
    "DASHBOARD_AUTOMATIC_REFRESH_ENABLED": "false",
    "DASHBOARD_COLLECTION_HISTORY_ENABLED": "false",
    "DASHBOARD_REFRESH_ALLOWED_OWNERS": "",
    "ANALYTICS_RECONCILER_ENABLED": "false",
    "DASHBOARD_OUTBOX_RELAY_ENABLED": "false",
    "DASHBOARD_REPORT_WORKER_ENABLED": "false",
    "CREATOR_DASHBOARD_REPORTS_ENABLED": "false",
    "DASHBOARD_REPORT_PROVIDER": "clickhouse",
    "DASHBOARD_MEASUREMENT_PROJECTIONS_ENABLED": "false",
    "DASHBOARD_PROJECTION_MAX_AGE_SECONDS": "3600",
    "DASHBOARD_REPORT_BUILDS_PER_MINUTE": "2",
    "ANALYTICS_CA_FILE": "/etc/analytics-tls/ca.crt",
    "NODE_EXTRA_CA_CERTS": "/etc/analytics-tls/ca.crt",
}
objects.append(
    dict(
        apiVersion="v1",
        kind="ConfigMap",
        metadata=dict(name="analytics-runtime"),
        data=configs,
    )
)

databases = [
    (
        "clickhouse",
        "clickhouse/clickhouse-server@sha256:7dfd56d5b9a5d17eb308bf79641b52c70e93800268e9f2137cad942b5e0e40c1",
        8443,
        "96Gi",
        "/var/lib/clickhouse",
        101,
        limits("650m", "6Gi", "1400m", "7Gi"),
        None,
    ),
    (
        "report-db",
        "mariadb@sha256:78a5047d3ba33975f183f183c2464cc7f1eab13ec8667e57cc9a5821d6da7577",
        3306,
        "16Gi",
        "/var/lib/mysql",
        999,
        limits("150m", "768Mi", "300m", "1Gi"),
        [
            "mariadbd",
            "--require-secure-transport=ON",
            "--ssl-ca=/etc/analytics-tls/ca.crt",
            "--ssl-cert=/etc/analytics-tls/tls.crt",
            "--ssl-key=/etc/analytics-tls/tls.key",
            "--innodb-buffer-pool-size=512M",
            "--max-connections=20",
            "--skip-log-bin",
        ],
    ),
    (
        "analytics-state",
        "valkey/valkey@sha256:3b55fbaa0cd93cf0d9d961f405e4dfcc70efe325e2d84da207a0a8e6d8fde4f9",
        6379,
        "8Gi",
        "/data",
        999,
        limits("50m", "256Mi", "150m", "640Mi"),
        ["sh", "/etc/analytics-config/valkey-start.sh"],
    ),
]
for name, image, port, size, mount, uid, budget, command in databases:
    container = dict(
        name=name,
        image=image,
        resources=budget,
        ports=[dict(name="tls", containerPort=port)],
        envFrom=[dict(secretRef=dict(name=f"{name}-credentials"))],
        securityContext=dict(
            allowPrivilegeEscalation=False,
            capabilities=dict(drop=["ALL"]),
            runAsNonRoot=True,
            runAsUser=uid,
        ),
        volumeMounts=[
            dict(name="data", mountPath=mount),
            dict(name="tls", mountPath="/etc/analytics-tls", readOnly=True),
            dict(name="config", mountPath="/etc/analytics-config", readOnly=True),
        ],
        readinessProbe=dict(
            tcpSocket=dict(port="tls"), initialDelaySeconds=20, periodSeconds=10
        ),
        startupProbe=dict(
            tcpSocket=dict(port="tls"), failureThreshold=60, periodSeconds=5
        ),
    )
    if command:
        # MariaDB's entrypoint initializes its system/schema tables and scoped
        # users. Kubernetes command would bypass it; pass its server args instead.
        container["args" if name == "report-db" else "command"] = command
    if name == "clickhouse":
        container["volumeMounts"] += [
            dict(
                name="config",
                mountPath="/etc/clickhouse-server/config.d/pilot.xml",
                subPath="clickhouse-config.xml",
                readOnly=True,
            ),
            dict(
                name="config",
                mountPath="/etc/clickhouse-server/users.d/pilot.xml",
                subPath="clickhouse-users.xml",
                readOnly=True,
            ),
        ]
    if name == "report-db":
        container["volumeMounts"] += [
            dict(
                name="config",
                mountPath="/docker-entrypoint-initdb.d/01-schema.sql",
                subPath="report-store.sql",
                readOnly=True,
            ),
            dict(
                name="config",
                mountPath="/docker-entrypoint-initdb.d/02-runtime.sh",
                subPath="mariadb-runtime.sh",
                readOnly=True,
            ),
        ]
    spec = dict(
        serviceName=name,
        replicas=0,
        selector=dict(matchLabels=dict(app=name)),
        template=dict(
            metadata=dict(labels={"app": name, "analytics-role": "database"}),
            spec=dict(
                automountServiceAccountToken=False,
                terminationGracePeriodSeconds=180,
                securityContext=dict(
                    fsGroup=2000, seccompProfile=dict(type="RuntimeDefault")
                ),
                nodeSelector={"workload": "dashboard-analytics"},
                tolerations=[
                    dict(
                        key="workload",
                        operator="Equal",
                        value="dashboard-analytics",
                        effect="NoSchedule",
                    )
                ],
                containers=[container],
                volumes=[tls_volume, config_volume],
            ),
        ),
        volumeClaimTemplates=[
            dict(
                metadata=dict(name="data"),
                spec=dict(
                    accessModes=["ReadWriteOnce"],
                    storageClassName="analytics-gp3",
                    resources=dict(requests=dict(storage=size)),
                ),
            )
        ],
    )
    objects.append(resource("apps/v1", "StatefulSet", name, spec))
    objects.append(
        resource(
            "v1",
            "Service",
            name,
            dict(
                selector=dict(app=name),
                ports=[dict(name="tls", port=port, targetPort=port)],
            ),
        )
    )

roles = [
    ("collector", "collector.main.js", "100m", "256Mi", "300m", "384Mi"),
    ("processor", "analytics-processor.main.js", "150m", "512Mi", "400m", "768Mi"),
    ("worker", "report-worker.main.js", "100m", "384Mi", "400m", "512Mi"),
    ("relay", "outbox-relay.main.js", "50m", "256Mi", "200m", "384Mi"),
]
for role, entry, cpu, mem, maxcpu, maxmem in roles:
    objects.append(
        dict(
            apiVersion="v1",
            kind="ServiceAccount",
            metadata=dict(name=role),
            automountServiceAccountToken=role != "worker",
        )
    )
    container = dict(
        name=role,
        image="analytics-backend",
        command=["node", f"dist/creator-dashboard/{entry}"],
        env=[dict(name="DASHBOARD_PROCESS_ROLE", value=role)],
        envFrom=[
            dict(configMapRef=dict(name="analytics-runtime")),
            dict(secretRef=dict(name=f"{role}-credentials")),
        ],
        resources=limits(cpu, mem, maxcpu, maxmem),
        securityContext=dict(
            runAsNonRoot=True,
            runAsUser=1000,
            readOnlyRootFilesystem=True,
            allowPrivilegeEscalation=False,
            capabilities=dict(drop=["ALL"]),
        ),
        volumeMounts=[
            dict(name="ca", mountPath="/etc/analytics-tls", readOnly=True),
            dict(name="tmp", mountPath="/tmp"),
        ],
    )
    if role == "relay":
        container["env"].append(
            dict(name="ANALYTICS_OUTBOX_CA_FILE", value="/etc/rds-ca/ca.pem")
        )
        container["volumeMounts"].append(
            dict(name="rds-ca", mountPath="/etc/rds-ca", readOnly=True)
        )
    if role == "collector":
        container.update(
            ports=[dict(name="http", containerPort=3011)],
            readinessProbe=dict(
                httpGet=dict(path="/analytics/health/ready", port="http"),
                periodSeconds=10,
            ),
            livenessProbe=dict(
                httpGet=dict(path="/analytics/health/live", port="http"),
                periodSeconds=20,
            ),
        )
        objects.append(
            resource(
                "v1",
                "Service",
                "collector",
                dict(
                    selector=dict(app="collector"),
                    ports=[dict(name="http", port=3011, targetPort=3011)],
                ),
            )
        )
    objects.append(
        resource(
            "apps/v1",
            "Deployment",
            role,
            dict(
                replicas=0,
                strategy=dict(type="Recreate"),
                selector=dict(matchLabels=dict(app=role)),
                template=dict(
                    metadata=dict(labels=dict(app=role)),
                    spec=dict(
                        serviceAccountName=role,
                        terminationGracePeriodSeconds=60,
                        securityContext=dict(
                            seccompProfile=dict(type="RuntimeDefault")
                        ),
                        nodeSelector={"workload": "dashboard-analytics"},
                        tolerations=[
                            dict(
                                key="workload",
                                operator="Equal",
                                value="dashboard-analytics",
                                effect="NoSchedule",
                            )
                        ],
                        containers=[container],
                        volumes=[
                            dict(
                                name="ca",
                                secret=dict(
                                    secretName="analytics-server-tls",
                                    items=[dict(key="ca.crt", path="ca.crt")],
                                ),
                            ),
                            dict(name="tmp", emptyDir=dict(sizeLimit="256Mi")),
                        ]
                        + (
                            [
                                dict(
                                    name="rds-ca",
                                    configMap=dict(
                                        name="analytics-config",
                                        items=[dict(key="rds-ca.pem", path="ca.pem")],
                                    ),
                                )
                            ]
                            if role == "relay"
                            else []
                        ),
                    ),
                ),
            ),
        )
    )
# Reuse the worker's private-store network policy and tokenless service account.
# No core DB credential, BytePlus key, AWS identity or new node is added.
refresh_template = deepcopy(
    next(
        o
        for o in objects
        if o["kind"] == "Deployment" and o["metadata"]["name"] == "worker"
    )["spec"]["template"]
)
refresh_template["metadata"]["labels"]["component"] = "measurement-refresh"
refresh_pod = refresh_template["spec"]
refresh_pod["restartPolicy"] = "Never"
refresh_container = refresh_pod["containers"][0]
refresh_container["name"] = "measurement-refresh"
refresh_container["command"] = [
    "node",
    "dist/creator-dashboard/analytics-maintenance.main.js",
    "refresh-projections",
]
refresh_container["envFrom"] = [dict(configMapRef=dict(name="analytics-runtime"))]
refresh_container["env"] = [
    dict(name="DASHBOARD_PROCESS_ROLE", value="maintenance"),
    dict(name="ANALYTICS_MAINTENANCE_ENABLED", value="true"),
    dict(name="NODE_OPTIONS", value="--max-old-space-size=384"),
    dict(name="ANALYTICS_CLICKHOUSE_READER", value="publisher"),
    dict(name="ANALYTICS_CLICKHOUSE_WRITER", value="publisher"),
    dict(name="ANALYTICS_CLICKHOUSE_URL", value="https://clickhouse:8443/"),
    *[
        dict(
            name=name,
            valueFrom=dict(
                secretKeyRef=dict(
                    name="clickhouse-credentials",
                    key="ANALYTICS_PUBLISHER_PASSWORD",
                )
            ),
        )
        for name in [
            "ANALYTICS_CLICKHOUSE_READER_PASSWORD",
            "ANALYTICS_CLICKHOUSE_WRITER_PASSWORD",
        ]
    ],
    dict(
        name="DASHBOARD_STORE_DB_URL",
        valueFrom=dict(
            secretKeyRef=dict(name="worker-credentials", key="DASHBOARD_STORE_DB_URL")
        ),
    ),
]
refresh_container["resources"] = limits("50m", "384Mi", "300m", "512Mi")
next(e for e in refresh_container["env"] if e["name"] == "NODE_OPTIONS")[
    "value"
] = "--max-old-space-size=256"
objects.append(
    resource(
        "batch/v1",
        "CronJob",
        "dashboard-report-refresh",
        dict(
            schedule="* * * * *",
            suspend=True,
            concurrencyPolicy="Forbid",
            successfulJobsHistoryLimit=1,
            failedJobsHistoryLimit=2,
            jobTemplate=dict(
                spec=dict(
                    backoffLimit=0, activeDeadlineSeconds=120, template=refresh_template
                )
            ),
        ),
    )
)
# Retention can only remove expired raw partitions. Its selected TOS identity
# cannot upload data or controls, and its SQL identity only owns one checkpoint.
retention_template = deepcopy(refresh_template)
retention_template["metadata"]["labels"]["component"] = "archive-retention"
retention_container = retention_template["spec"]["containers"][0]
retention_container["name"] = "archive-retention"
retention_container["command"][-1] = "expire-archives"
retention_container["resources"] = limits("25m", "128Mi", "50m", "256Mi")
retention_container["env"] = [
    dict(name="DASHBOARD_PROCESS_ROLE", value="maintenance"),
    dict(name="ANALYTICS_MAINTENANCE_ENABLED", value="true"),
    dict(name="ANALYTICS_PRIVACY_MAINTENANCE_ENABLED", value="true"),
    dict(name="NODE_OPTIONS", value="--max-old-space-size=128"),
    *[
        dict(
            name=target,
            valueFrom=dict(secretKeyRef=dict(name="privacy-credentials", key=source)),
        )
        for target, source in [
            ("DASHBOARD_STORE_DB_URL", "DASHBOARD_RETENTION_DB_URL"),
            ("ANALYTICS_TOS_ACCESS_KEY", "ANALYTICS_RETENTION_TOS_ACCESS_KEY"),
            ("ANALYTICS_TOS_SECRET_KEY", "ANALYTICS_RETENTION_TOS_SECRET_KEY"),
            ("ANALYTICS_TOS_BUCKET", "ANALYTICS_TOS_BUCKET"),
            ("ANALYTICS_TOS_REGION", "ANALYTICS_TOS_REGION"),
            ("ANALYTICS_TOS_ENDPOINT", "ANALYTICS_TOS_ENDPOINT"),
        ]
    ],
]
objects.append(
    resource(
        "batch/v1",
        "CronJob",
        "dashboard-archive-retention",
        dict(
            schedule="*/10 * * * *",
            suspend=True,
            concurrencyPolicy="Forbid",
            successfulJobsHistoryLimit=1,
            failedJobsHistoryLimit=2,
            jobTemplate=dict(
                spec=dict(
                    backoffLimit=0,
                    activeDeadlineSeconds=120,
                    template=retention_template,
                )
            ),
        ),
    )
)
objects.append(
    dict(apiVersion="v1", kind="ServiceAccount", metadata=dict(name="backup"))
)
objects.append(
    dict(
        apiVersion="rbac.authorization.k8s.io/v1",
        kind="Role",
        metadata=dict(name="backup"),
        rules=[
            dict(
                apiGroups=["batch"],
                resources=["cronjobs"],
                verbs=["get", "patch"],
                resourceNames=[
                    "dashboard-report-refresh",
                    "dashboard-archive-retention",
                ],
            ),
            dict(
                apiGroups=[""],
                resources=["pods", "persistentvolumeclaims"],
                verbs=["get", "list", "watch"],
            ),
            dict(
                apiGroups=[""],
                resources=["configmaps"],
                resourceNames=["analytics-backup-state"],
                verbs=["get", "update"],
            ),
            dict(
                apiGroups=["apps"],
                resources=["deployments", "statefulsets"],
                verbs=["get"],
                resourceNames=[
                    "collector",
                    "processor",
                    "worker",
                    "relay",
                    "clickhouse",
                    "report-db",
                    "analytics-state",
                ],
            ),
            dict(
                apiGroups=["apps"],
                resources=["deployments/scale", "statefulsets/scale"],
                verbs=["get", "patch", "update"],
                resourceNames=[
                    "collector",
                    "processor",
                    "worker",
                    "relay",
                    "clickhouse",
                    "report-db",
                    "analytics-state",
                ],
            ),
        ],
    )
)
objects.append(
    dict(
        apiVersion="rbac.authorization.k8s.io/v1",
        kind="RoleBinding",
        metadata=dict(name="backup"),
        roleRef=dict(apiGroup="rbac.authorization.k8s.io", kind="Role", name="backup"),
        subjects=[dict(kind="ServiceAccount", name="backup")],
    )
)
objects.append(
    resource(
        "batch/v1",
        "CronJob",
        "analytics-backup",
        dict(
            schedule="0 3 * * *",
            suspend=True,
            concurrencyPolicy="Forbid",
            successfulJobsHistoryLimit=1,
            failedJobsHistoryLimit=2,
            jobTemplate=dict(
                spec=dict(
                    backoffLimit=0,
                    activeDeadlineSeconds=1800,
                    template=dict(
                        metadata=dict(labels=dict(app="backup")),
                        spec=dict(
                            restartPolicy="Never",
                            terminationGracePeriodSeconds=600,
                            serviceAccountName="backup",
                            nodeSelector={"workload": "dashboard-analytics"},
                            tolerations=[
                                dict(
                                    key="workload",
                                    operator="Equal",
                                    value="dashboard-analytics",
                                    effect="NoSchedule",
                                )
                            ],
                            securityContext=dict(
                                runAsNonRoot=True,
                                runAsUser=1000,
                                fsGroup=1000,
                                seccompProfile=dict(type="RuntimeDefault"),
                            ),
                            containers=[
                                dict(
                                    name="backup",
                                    image="analytics-ops",
                                    command=[
                                        "python3",
                                        "/etc/analytics-config/snapshot-backup.py",
                                    ],
                                    args=["$(POD_NAMESPACE)", "--execute"],
                                    env=[
                                        dict(
                                            name="POD_NAMESPACE",
                                            valueFrom=dict(
                                                fieldRef=dict(
                                                    fieldPath="metadata.namespace"
                                                )
                                            ),
                                        ),
                                        dict(
                                            name="POD_NAME",
                                            valueFrom=dict(
                                                fieldRef=dict(fieldPath="metadata.name")
                                            ),
                                        ),
                                        dict(
                                            name="POD_UID",
                                            valueFrom=dict(
                                                fieldRef=dict(fieldPath="metadata.uid")
                                            ),
                                        ),
                                        dict(name="AWS_REGION", value="eu-west-1"),
                                        dict(
                                            name="AWS_EC2_METADATA_DISABLED",
                                            value="true",
                                        ),
                                        dict(
                                            name="ANALYTICS_BACKUP_EXECUTE",
                                            value="true",
                                        ),
                                    ],
                                    resources=limits("50m", "128Mi", "250m", "256Mi"),
                                    securityContext=dict(
                                        allowPrivilegeEscalation=False,
                                        readOnlyRootFilesystem=True,
                                        capabilities=dict(drop=["ALL"]),
                                    ),
                                    volumeMounts=[
                                        dict(
                                            name="config",
                                            mountPath="/etc/analytics-config",
                                            readOnly=True,
                                        ),
                                        dict(
                                            name="cache",
                                            mountPath="/home/analytics/.aws",
                                        ),
                                        dict(name="tmp", mountPath="/tmp"),
                                    ],
                                )
                            ],
                            volumes=[
                                config_volume,
                                dict(name="cache", emptyDir=dict(sizeLimit="16Mi")),
                                dict(name="tmp", emptyDir=dict(sizeLimit="16Mi")),
                            ],
                        )
                    ),
                )
            ),
        ),
    )
)
# Stateful operational data must survive rendering/apply. No data field here:
# only the backup/recovery processes manage journal contents with resourceVersion.
objects.append(
    dict(
        apiVersion="v1", kind="ConfigMap", metadata=dict(name="analytics-backup-state")
    )
)
objects.append(
    dict(apiVersion="v1", kind="ServiceAccount", metadata=dict(name="backup-recovery"))
)
objects.append(
    dict(
        apiVersion="rbac.authorization.k8s.io/v1",
        kind="RoleBinding",
        metadata=dict(name="backup-recovery"),
        roleRef=dict(apiGroup="rbac.authorization.k8s.io", kind="Role", name="backup"),
        subjects=[dict(kind="ServiceAccount", name="backup-recovery")],
    )
)
recovery = deepcopy(
    next(
        o
        for o in objects
        if o["kind"] == "CronJob" and o["metadata"]["name"] == "analytics-backup"
    )
)
recovery["metadata"]["name"] = "analytics-backup-recovery"
recovery["spec"]["schedule"] = "*/5 * * * *"
recovery["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"] = 1200
recovery["spec"]["jobTemplate"]["spec"]["template"]["metadata"]["labels"]["app"] = "backup-recovery"
pod = recovery["spec"]["jobTemplate"]["spec"]["template"]["spec"]
pod["serviceAccountName"] = "backup-recovery"  # No AWS role or snapshot permissions.
pod["terminationGracePeriodSeconds"] = 600
pod["containers"][0]["args"] = ["$(POD_NAMESPACE)", "--recover"]
objects.append(recovery)
write(BASE / "resources.yaml", objects)
write(
    BASE / "kustomization.yaml",
    [
        dict(
            apiVersion="kustomize.config.k8s.io/v1beta1",
            kind="Kustomization",
            resources=["resources.yaml"],
            configMapGenerator=[
                dict(
                    name="analytics-config",
                    files=[
                        "config/clickhouse-config.xml",
                        "config/clickhouse-users.xml",
                        "config/mariadb-runtime.sh",
                        "config/report-store.sql",
                        "config/privacy-runtime-grants.sql",
                        "config/report-collection-grants.sql",
                        "config/progress-runtime-grants.sql",
                        "config/analytics.sql",
                        "config/snapshot-backup.py",
                        "config/valkey-start.sh",
                        "config/rds-ca.pem",
                    ],
                )
            ],
        )
    ],
)

for env in ["staging", "production"]:
    directory = ROOT / env
    ns = f"dashboard-analytics-{env}"
    write(
        directory / "namespace.yaml",
        [
            dict(
                apiVersion="v1",
                kind="Namespace",
                metadata=dict(
                    name=ns, labels={"pod-security.kubernetes.io/enforce": "restricted"}
                ),
            )
        ],
    )
    extras = [
        dict(
            apiVersion="storage.k8s.io/v1",
            kind="StorageClass",
            metadata=dict(name=f"analytics-gp3-{env}"),
            provisioner="ebs.csi.aws.com",
            parameters={
                "type": "gp3",
                "encrypted": "true",
                "tagSpecification_1": "Project=dashboard-pilot",
                "tagSpecification_2": f"Environment={env}",
            },
            volumeBindingMode="WaitForFirstConsumer",
            reclaimPolicy="Retain",
            allowVolumeExpansion=False,
        )
    ]
    extras += [
        dict(
            apiVersion="rbac.authorization.k8s.io/v1",
            kind="ClusterRole",
            metadata=dict(name=f"dashboard-{env}-backup-pv-metadata"),
            rules=[
                dict(apiGroups=[""], resources=["persistentvolumes"], verbs=["get"])
            ],
        ),
        dict(
            apiVersion="rbac.authorization.k8s.io/v1",
            kind="ClusterRoleBinding",
            metadata=dict(name=f"dashboard-{env}-backup-pv-metadata"),
            roleRef=dict(
                apiGroup="rbac.authorization.k8s.io",
                kind="ClusterRole",
                name=f"dashboard-{env}-backup-pv-metadata",
            ),
            subjects=[dict(kind="ServiceAccount", name="backup", namespace=ns)],
        ),
    ]
    extras.append(
        resource(
            "networking.k8s.io/v1",
            "NetworkPolicy",
            "core-dashboard-access",
            dict(
                podSelector=dict(matchLabels={"analytics-role": "database"}),
                policyTypes=["Ingress"],
                ingress=[
                    {
                        "from": [
                            dict(
                                namespaceSelector=dict(
                                    matchLabels={"kubernetes.io/metadata.name": env}
                                ),
                                podSelector=dict(matchLabels={"app": "backend"}),
                            )
                        ],
                        "ports": [
                            dict(protocol="TCP", port=3306),
                            dict(protocol="TCP", port=6379),
                        ],
                    }
                ],
            ),
        )
    )
    for name in [
        "clickhouse",
        "report-db",
        "analytics-state",
        "collector",
        "processor",
        "worker",
        "relay",
        "privacy",
    ]:
        extras.append(
            resource(
                "external-secrets.io/v1",
                "ExternalSecret",
                f"{name}-credentials",
                dict(
                    refreshInterval="5m0s",
                    secretStoreRef=dict(
                        name="aws-secrets-manager", kind="ClusterSecretStore"
                    ),
                    target=dict(name=f"{name}-credentials", creationPolicy="Owner"),
                    dataFrom=[dict(extract=dict(key=f"{env}/dashboard/{name}"))],
                ),
            )
        )
    refresh_failure = f'max by(namespace) (kube_job_status_start_time{{namespace="{ns}",job_name=~"dashboard-report-refresh.*"}} and on(namespace,job_name) (kube_job_status_failed{{namespace="{ns}",job_name=~"dashboard-report-refresh.*"}} > 0))'
    refresh_success = f'max by(namespace) (kube_cronjob_status_last_successful_time{{namespace="{ns}",cronjob="dashboard-report-refresh"}})'
    rules = [
        dict(
            alert="DashboardReportRefreshFailed",
            expr=f"({refresh_failure} > on(namespace) {refresh_success}) or ({refresh_failure} unless on(namespace) {refresh_success})",
            **{"for": "5m"},
            labels={"severity": "critical"},
            annotations={
                "summary": "Measured report refresh failed without a newer successful run"
            },
        ),
        dict(
            alert="DashboardAnalyticsDiskLow",
            expr=f'kubelet_volume_stats_available_bytes{{namespace="{ns}"}} / kubelet_volume_stats_capacity_bytes{{namespace="{ns}"}} < 0.2',
            **{"for": "10m"},
            labels={"severity": "warning"},
            annotations={
                "summary": "Analytics PVC has less than 20% free space; restrict admission before expanding storage"
            },
        ),
        dict(
            alert="DashboardAnalyticsWorkloadUnavailable",
            expr=f'(kube_statefulset_replicas{{namespace="{ns}"}} - kube_statefulset_status_replicas_ready{{namespace="{ns}"}}) > 0',
            **{"for": "10m"},
            labels={"severity": "critical"},
            annotations={
                "summary": "A requested analytics database replica is unavailable"
            },
        ),
        dict(
            alert="DashboardAnalyticsWorkerUnavailable",
            expr=f'(kube_deployment_spec_replicas{{namespace="{ns}"}} - kube_deployment_status_replicas_available{{namespace="{ns}"}}) > 0',
            **{"for": "10m"},
            labels={"severity": "critical"},
            annotations={
                "summary": "A requested analytics worker replica is unavailable"
            },
        ),
        dict(
            alert="DashboardAnalyticsBackupFailed",
            expr=f'kube_job_status_failed{{namespace="{ns}",job_name=~"analytics-backup.*"}} > 0',
            **{"for": "5m"},
            labels={"severity": "critical"},
            annotations={
                "summary": "Analytics backup failed; inspect replicas and partial snapshots"
            },
        ),
        dict(
            alert="DashboardAnalyticsBackupStale",
            expr=f'((time() - kube_cronjob_status_last_successful_time{{namespace="{ns}",cronjob="analytics-backup"}} > 90000) or ((time() - kube_cronjob_created{{namespace="{ns}",cronjob="analytics-backup"}} > 90000) unless on(namespace,cronjob) kube_cronjob_status_last_successful_time{{namespace="{ns}",cronjob="analytics-backup"}})) and on(namespace,cronjob) (kube_cronjob_spec_suspend{{namespace="{ns}",cronjob="analytics-backup"}} == 0)',
            **{"for": "15m"},
            labels={"severity": "critical"},
            annotations={"summary": "No successful analytics backup within 25 hours"},
        ),
        dict(
            alert="DashboardArchiveRetentionFailed",
            expr=f'kube_job_status_failed{{namespace="{ns}",job_name=~"dashboard-archive-retention.*"}} > 0',
            **{"for": "5m"},
            labels={"severity": "critical"},
            annotations={
                "summary": "Accepted-date raw archive retention job failed; inspect its checkpoint"
            },
        ),
        dict(
            alert="DashboardArchiveRetentionStale",
            expr=f'((time() - kube_cronjob_status_last_successful_time{{namespace="{ns}",cronjob="dashboard-archive-retention"}} > 3600) or ((time() - kube_cronjob_created{{namespace="{ns}",cronjob="dashboard-archive-retention"}} > 3600) unless on(namespace,cronjob) kube_cronjob_status_last_successful_time{{namespace="{ns}",cronjob="dashboard-archive-retention"}})) and on(namespace,cronjob) (kube_cronjob_spec_suspend{{namespace="{ns}",cronjob="dashboard-archive-retention"}} == 0)',
            **{"for": "10m"},
            labels={"severity": "critical"},
            annotations={
                "summary": "Enabled raw archive retention scheduler has not succeeded for one hour"
            },
        ),
    ]
    if env in ("staging", "production"):
        def cron_failure(name):
            # Ownership excludes recovery/manual jobs from the daily backup.
            # Aggregate away job IDs so each five-minute retry cannot create
            # a new alert identity or bypass Alertmanager's repeat interval.
            failure = f'max by(namespace) (kube_job_status_start_time{{namespace="{ns}"}} and on(namespace,job_name) (kube_job_status_failed{{namespace="{ns}"}} > 0) and on(namespace,job_name) kube_job_owner{{namespace="{ns}",owner_kind="CronJob",owner_name="{name}"}})'
            success = f'max by(namespace) (kube_cronjob_status_last_successful_time{{namespace="{ns}",cronjob="{name}"}})'
            suspended = f'kube_cronjob_spec_suspend{{namespace="{ns}",cronjob="{name}"}} == 1'
            return f"(({failure} > on(namespace) {success}) or ({failure} unless on(namespace) {success})) unless on(namespace) ({suspended})"

        for rule in rules:
            cron = {
                "DashboardAnalyticsBackupFailed": "analytics-backup",
                "DashboardArchiveRetentionFailed": "dashboard-archive-retention",
                "DashboardReportRefreshFailed": "dashboard-report-refresh",
            }.get(rule["alert"])
            if cron:
                rule["expr"] = cron_failure(cron)
                rule["labels"]["cronjob"] = cron
                rule["annotations"]["summary"] = f"{cron} failed without a newer successful run"
                rule["annotations"]["description"] = f"Inspect the latest failed Job owned by {cron} in {ns}. Older failures clear after a verified newer success."
        rules.append(dict(
            alert="DashboardAnalyticsBackupRecoveryFailed",
            expr=cron_failure("analytics-backup-recovery"),
            **{"for": "5m"},
            labels={"severity": "critical", "cronjob": "analytics-backup-recovery"},
            annotations={
                "summary": "Analytics backup recovery failed without a newer successful run",
                "description": f"Inspect analytics-backup-recovery and the durable analytics-backup-state journal in {ns}; verify the original workload replicas are restored.",
            },
        ))
    for rule in rules:
        rule["labels"]["namespace"] = ns
    extras.append(
        dict(
            apiVersion="monitoring.coreos.com/v1",
            kind="PrometheusRule",
            metadata=dict(
                name="dashboard-pilot", labels={"release": "kube-prometheus-stack"}
            ),
            spec=dict(groups=[dict(name="dashboard-pilot", rules=rules)]),
        )
    )
    if env == "staging":
        # Keep the existing namespace-scoped SNS route under the same GitOps
        # ownership as its alerts; the global Slack routes exclude this namespace.
        extras.append(
            yaml.safe_load(
                (ROOT / "routing/alertmanager-staging.yaml.example").read_text()
            )
        )
    write(directory / "environment.yaml", extras)
    patches = [
        dict(
            target=dict(kind="ConfigMap", name="analytics-runtime"),
            patch=yaml.safe_dump(
                [dict(op="add", path="/data/ANALYTICS_ENVIRONMENT", value=env)]
            ),
        )
    ]
    dns = []
    for service in ["clickhouse", "report-db", "analytics-state"]:
        dns += [service, f"{service}.{ns}.svc", f"{service}.{ns}.svc.cluster.local"]
    patches.append(
        dict(
            target=dict(kind="Certificate", name="analytics-server"),
            patch=yaml.safe_dump(
                [dict(op="replace", path="/spec/dnsNames", value=dns)]
            ),
        )
    )
    for role in ["collector", "processor", "relay", "backup"]:
        patches.append(
            dict(
                target=dict(kind="ServiceAccount", name=role),
                patch=yaml.safe_dump(
                    [
                        dict(
                            op="add",
                            path="/metadata/annotations",
                            value={
                                "eks.amazonaws.com/role-arn": f"arn:aws:iam::851725225123:role/dashboard-{env}-{role}"
                            },
                        )
                    ]
                ),
            )
        )
    for name in ["clickhouse", "report-db", "analytics-state"]:
        patches.append(
            dict(
                target=dict(kind="StatefulSet", name=name),
                patch=yaml.safe_dump(
                    [
                        dict(
                            op="replace",
                            path="/spec/volumeClaimTemplates/0/spec/storageClassName",
                            value=f"analytics-gp3-{env}",
                        )
                    ]
                ),
            )
        )
    if env == "staging":
        patches.append(
            dict(
                target=dict(
                    kind="CronJob",
                    name="analytics-backup|dashboard-report-refresh|dashboard-archive-retention",
                ),
                patch=yaml.safe_dump(
                    [
                        dict(
                            op="replace",
                            path="/spec/jobTemplate/spec/template/spec/nodeSelector",
                            value={
                                "kubernetes.io/hostname": "REPLACE_WITH_VERIFIED_EXISTING_NODE"
                            },
                        ),
                        dict(
                            op="remove",
                            path="/spec/jobTemplate/spec/template/spec/tolerations",
                        ),
                    ]
                ),
            )
        )
        for name in [
            "clickhouse",
            "report-db",
            "analytics-state",
            "collector",
            "processor",
            "worker",
            "relay",
        ]:
            patches.append(
                dict(
                    target=dict(
                        kind=(
                            "StatefulSet"
                            if name in ["clickhouse", "report-db", "analytics-state"]
                            else "Deployment"
                        ),
                        name=name,
                    ),
                    patch=yaml.safe_dump(
                        [
                            dict(
                                op="replace",
                                path="/spec/template/spec/nodeSelector",
                                value={
                                    "kubernetes.io/hostname": "REPLACE_WITH_VERIFIED_EXISTING_NODE"
                                },
                            ),
                            dict(op="remove", path="/spec/template/spec/tolerations"),
                        ]
                    ),
                )
            )
        for name, size in [
            ("clickhouse", "4Gi"),
            ("report-db", "2Gi"),
            ("analytics-state", "1Gi"),
        ]:
            patches.append(
                dict(
                    target=dict(kind="StatefulSet", name=name),
                    patch=yaml.safe_dump(
                        [
                            dict(
                                op="replace",
                                path="/spec/volumeClaimTemplates/0/spec/resources/requests/storage",
                                value=size,
                            )
                        ]
                    ),
                )
            )
    write(
        directory / "kustomization.yaml",
        [
            dict(
                apiVersion="kustomize.config.k8s.io/v1beta1",
                kind="Kustomization",
                namespace=ns,
                resources=["../base", "namespace.yaml", "environment.yaml"],
                patches=patches,
                images=[
                    dict(
                        name="analytics-backend",
                        newName="851725225123.dkr.ecr.eu-west-1.amazonaws.com/reab-backend",
                        newTag="dashboard-budget-200-REVIEW-REQUIRED",
                    ),
                    dict(
                        name="analytics-ops",
                        newName="851725225123.dkr.ecr.eu-west-1.amazonaws.com/reab-backend",
                        newTag="dashboard-budget-200-ops-REVIEW-REQUIRED",
                    ),
                ],
            )
        ],
    )
