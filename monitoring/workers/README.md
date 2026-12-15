# Reab general worker guard

The monitoring namespace CronJob samples Prometheus and Loki every five minutes. It runs in EKS independently of the operator's workstation. IRSA permits only publishing metrics to Reab/WorkerGuard in eu-west-1. No Kubernetes API token or node role is required. The dedicated staging search pod is excluded from Pending because its selector cannot use the general pool and its node is scheduled off overnight.

EventBridge runs the CloudFormation-managed Lambda three minutes after each five-minute boundary. Only the default general node group is in scope. Lambda checks its ARN and maximum and changes only minSize. The Cluster Autoscaler owns scheduling simulation, eviction and desired capacity. A minimum of five is permission to consolidate, never a forced reduction. The six-worker maximum stays unchanged.

## Policy

- Only open from 04:00 to 04:59 Dubai time. Require at least an hour of quiet, healthy samples, and seven complete days of quarter-hour buckets with at least three passing capacity samples each. The newest partial quarter must have no failing samples.
- Five workers have 19.6 allocatable cores. Reserve for one worker failure by requiring less than 14 requested cores and 100 GiB, below four workers' 15.68 cores and about 120 GiB. Also require workload CPU below 12 cores, working set below 96 GiB, per-node headroom, no HPA saturation and throttling below 5%. Count the whole shared pool, including daytime staging.
- Require no pending workloads or incomplete production deployment, an available autoscaler and backend disruption budget, at least two available backend replicas, feed slow fraction below 5% over five seconds, and gateway 5xx fraction below 0.5%. Quiet also requires less than eight active workload cores, two backend cores and one feed request per second. The five-minute samples cannot rule out shorter spikes.
- At five, recheck health every cycle. Unhealthy or missing evidence requests a floor of six. This is asynchronous, including node launch time. If Lambda or EKS is unavailable, recovery can be delayed. Never lower desired capacity or bypass autoscaler decisions. If six are still desired after the window, restore the floor to six.
- The CloudWatch dashboard reab-worker-guard shows the inputs and gates. Check alarms with the same prefix for incomplete telemetry, missing evaluator invocations or Lambda errors. No outbound notification targets are configured. The Lambda log group is /aws/lambda/reab-worker-guard.

## Deployment and recovery

Run from the repository root. The AWS stack is managed separately from Flux.

```sh
python3 -B monitoring/workers/test_guard.py
python3 -B monitoring/workers/stack.py > /tmp/reab-worker-guard.json
aws --profile reab cloudformation deploy --region eu-west-1 --stack-name reab-worker-guard --capabilities CAPABILITY_NAMED_IAM --template-file /tmp/reab-worker-guard.json
kubectl kustomize manifests/core/worker-guard | kubectl apply --dry-run=server -f -
```

Flux core reconciles the collector. Confirm scheduled jobs complete, the Complete metric reads one, and scheduled Lambda decisions appear in CloudWatch Logs. Verify pool size and unique 3920m allocatable CPU classification if instance types or node groups change. Before disabling the system, disable the stack's Tick rule, wait for in-flight evaluations, then restore minSize=6 on the general group and check six Ready workers. Do not lower the maximum or set a lower desired count. Revert the Flux collector only after that, then remove the stack if retiring the dashboard as well.
