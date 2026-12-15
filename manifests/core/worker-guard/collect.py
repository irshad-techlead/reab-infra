import json
import math
import os
import urllib.parse
import urllib.request

PROM = os.getenv("PROM", "http://kube-prometheus-stack-prometheus.monitoring.svc:9090")
LOKI = os.getenv("LOKI", "http://loki.loki.svc:3100")


def read(url, query):
    with urllib.request.urlopen(url+"?"+urllib.parse.urlencode({"query": query}),timeout=10) as r:
        data = json.load(r)
    if data.get("status") != "success" or data.get("warnings"):
        raise ValueError("query not trustworthy")
    rows = data["data"]["result"]
    if len(rows)!=1 or not math.isfinite(float(rows[0]["value"][1])):
        raise ValueError("missing or ambiguous sample")
    return float(rows[0]["value"][1])


def collect():
    # General r5.xlarge workers are the only nodes with 3920m allocatable.
    workers = '(kube_node_status_allocatable{resource="cpu"} == 3.92)'
    backend = 'namespace="production",container="backend",pod=~"backend-.*"'
    feed = 'namespace="production",pod=~"backend-.*",route="/bytes/landing-bytes"'
    prod = 'namespace="production",deployment="backend"'
    pods = 'container!="",container!="POD"'
    def general(x): return '('+x+') and on(node) '+workers
    def total(x): return 'sum('+general(x)+')'
    cpu = 'rate(container_cpu_usage_seconds_total{'+pods+'}[5m])'
    mem = 'container_memory_working_set_bytes{'+pods+'}'
    q = {
      "Workers": 'count('+workers+')',
      "Ready": total('kube_node_status_condition{condition="Ready",status="true"}'),
      "CPUWorkers": 'count(count by(node)('+general(cpu)+'))',
      "MemoryWorkers": 'count(count by(node)('+general(mem)+'))',
      "CPURequests": total('kube_pod_container_resource_requests{resource="cpu"}'),
      "MemoryRequestsGiB": total('kube_pod_container_resource_requests{resource="memory"}')+'/1024^3',
      "WorkloadCPU": total(cpu),
      "WorkingGiB": total(mem)+'/1024^3',
      "BusiestCPU": 'max(sum by(node)('+general(cpu)+'))',
      "BusiestGiB": 'max(sum by(node)('+general(mem)+'))/1024^3',
      "BackendCPU": 'sum(rate(container_cpu_usage_seconds_total{'+backend+'}[5m]))',
      "BackendSamples": 'count(rate(container_cpu_usage_seconds_total{'+backend+'}[5m]))',
      "Throttle": 'sum(rate(container_cpu_cfs_throttled_periods_total{'+backend+'}[5m]))/sum(rate(container_cpu_cfs_periods_total{'+backend+'}[5m]))',
      "HPARatio": 'max(kube_horizontalpodautoscaler_status_current_replicas{namespace="production",horizontalpodautoscaler="backend-hpa"})/max(kube_horizontalpodautoscaler_spec_max_replicas{namespace="production",horizontalpodautoscaler="backend-hpa"})',
      "Pending": 'sum(kube_pod_status_phase{phase="Pending"} unless on(namespace,pod) kube_pod_status_phase{namespace="staging",pod="meilisearch-0"})',
      "Unavailable": 'sum(kube_deployment_status_replicas_unavailable{namespace="production"})',
      "Rollout": 'sum(abs(kube_deployment_spec_replicas{namespace="production"} - kube_deployment_status_replicas_updated{namespace="production"}))',
      "BackendReady": 'min(kube_deployment_status_replicas_available{'+prod+'})',
      "CanDisrupt": 'min(kube_poddisruptionbudget_status_pod_disruptions_allowed{namespace="production",poddisruptionbudget="backend-pdb"})',
      "Autoscaler": 'min(kube_deployment_status_replicas_available{namespace="kube-system",deployment="cluster-autoscaler-aws-cluster-autoscaler"})',
      "FeedRPS": 'sum(rate(ulearna_http_request_duration_seconds_count{'+feed+'}[5m]))',
      "FeedSlow": '1-sum(rate(ulearna_http_request_duration_seconds_bucket{'+feed+',le="5.0"}[5m]))/sum(rate(ulearna_http_request_duration_seconds_count{'+feed+'}[5m]))',
      "Fresh": 'time()-min(timestamp('+workers+'))',
    }
    values = {}
    for name, expression in q.items():
        try: values[name] = read(PROM+"/api/v1/query",expression)
        except Exception as exc: print("Missing",name,type(exc).__name__)
    stream = '{namespace="envoy",container="envoy",pod=~"envoy-production-.*"} |= "backend-httproute"'
    try:
        logs = LOKI+"/loki/api/v1/query"
        traffic = read(logs, 'sum(count_over_time('+stream+' [5m]))')
        bad = read(logs, 'sum(count_over_time('+stream+' | json response_code="response_code" | response_code=~"5.." [5m])) or vector(0)')
        values["GatewayErrorRate"] = bad/traffic
    except Exception as exc: print("Gateway evidence missing",type(exc).__name__)
    if len(values)!=len(q)+1:
        return dict(values, Healthy=0,CapacityOK=0,Complete=0,Quiet=0)
    return evaluate(values)


def evaluate(v):
    # Four surviving workers supply 15.68 cores and ~120 GiB. Leave surge
    # room even there. A high HPA reading alone does not imply node overload.
    capacity = (v["Workers"] in (5,6) and v["Ready"]==v["CPUWorkers"]==v["MemoryWorkers"]==v["Workers"]
        and v["CPURequests"]<14 and v["MemoryRequestsGiB"]<100
        and v["WorkloadCPU"]<12 and v["WorkingGiB"]<96
        and v["BusiestCPU"]<3.3 and v["BusiestGiB"]<26 and v["Fresh"]<90)
    health = (capacity and v["BackendReady"]>=2 and v["BackendSamples"]>=v["BackendReady"]
        and v["CanDisrupt"]>=1 and v["Autoscaler"]>=1 and v["Pending"]==0
        and v["Unavailable"]==v["Rollout"]==0 and v["HPARatio"]<1
        and v["Throttle"]<0.05 and v["FeedRPS"]>0 and v["FeedSlow"]<0.05
        and v["GatewayErrorRate"]<0.005)
    return dict(v, CapacityOK=int(capacity and v["HPARatio"]<1 and v["Throttle"]<0.05),
                Healthy=int(health),Complete=1,
                Quiet=int(health and v["WorkloadCPU"]<8 and v["BackendCPU"]<2 and v["FeedRPS"]<1.0))


if __name__ == "__main__":
    values = collect()
    print(json.dumps(values,sort_keys=True))
    if os.getenv("PUBLISH")=="yes":
        import boto3
        boto3.client("cloudwatch").put_metric_data(Namespace="Reab/WorkerGuard",
            MetricData=[dict(MetricName=k,Value=v) for k,v in values.items() if k in {
              "Healthy","CapacityOK","Quiet","Complete","Workers","Ready","BackendReady","Pending",
              "BackendCPU","CPURequests","WorkloadCPU","WorkingGiB","MemoryRequestsGiB",
              "HPARatio","Throttle","FeedRPS","FeedSlow","GatewayErrorRate"}])
