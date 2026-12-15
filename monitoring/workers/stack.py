"""Render the reab-worker-guard CloudFormation stack, eu-west-1 only."""
import json
from pathlib import Path
from guard import GROUP, CLUSTER, NAMESPACE

account='851725225123'
region='eu-west-1'
group_arn=f'arn:aws:eks:{region}:{account}:nodegroup/{CLUSTER}/{GROUP}/fcce625a-e987-523d-060e-96c0f981f235'
oidc='oidc.eks.eu-west-1.amazonaws.com/id/E3BBB7D4D4FDB168FF2FE0AFD5047D7F'
name='reab-worker-guard'
resources={}
def resource(key,t,**props):
    resources[key]=dict(Type='AWS::'+t,Properties=props)
def arn(key): return {'Fn::GetAtt':[key,'Arn']}
def ref(key): return {'Ref':key}
def allow(actions,target='*',**other):return dict(Effect='Allow',Action=actions,Resource=target,**other)
def doc(*stmts):return dict(Version='2012-10-17',Statement=stmts)
def role(key,trust,*permissions):
    resource(key,'IAM::Role',RoleName=name+'-'+key,AssumeRolePolicyDocument=doc(dict(Effect='Allow',**trust)),
             Policies=[dict(PolicyName='guard',PolicyDocument=doc(*permissions))])

role('Publisher',dict(Principal={'Federated':f'arn:aws:iam::{account}:oidc-provider/{oidc}'},
    Action='sts:AssumeRoleWithWebIdentity',Condition={'StringEquals':{oidc+':aud':'sts.amazonaws.com',
    oidc+':sub':'system:serviceaccount:monitoring:worker-guard'}}),
    allow('cloudwatch:PutMetricData',Condition={'StringEquals':{'cloudwatch:namespace':NAMESPACE,'aws:RequestedRegion':region}}))
log='/aws/lambda/'+name
resource('Logs','Logs::LogGroup',LogGroupName=log,RetentionInDays=30)
role('Evaluator',dict(Principal={'Service':'lambda.amazonaws.com'},Action='sts:AssumeRole'),
    allow(['logs:CreateLogStream','logs:PutLogEvents'],f'arn:aws:logs:{region}:{account}:log-group:{log}:*'),
    allow(['eks:DescribeNodegroup','eks:UpdateNodegroupConfig'],group_arn),
    allow('cloudwatch:GetMetricStatistics',Condition={'StringEquals':{'aws:RequestedRegion':region}}))
resource('EvaluatorFunction','Lambda::Function',FunctionName=name,Runtime='python3.13',Timeout=45,MemorySize=256,
    Handler='index.handler',Role=arn('Evaluator'),Environment={'Variables':{'NODE_ARN':group_arn}},
    Code=dict(ZipFile=Path(__file__).with_name('guard.py').read_text()))
resources['EvaluatorFunction']['DependsOn']='Logs'
resource('Tick','Events::Rule',ScheduleExpression='cron(3/5 * * * ? *)',State='ENABLED',
    Targets=[dict(Id='WorkerCheck',Arn=arn('EvaluatorFunction'),RetryPolicy=dict(MaximumEventAgeInSeconds=120,MaximumRetryAttempts=1))])
resource('Invoke','Lambda::Permission',Action='lambda:InvokeFunction',FunctionName=ref('EvaluatorFunction'),
    Principal='events.amazonaws.com',SourceArn=arn('Tick'))
for key,namespace,metric,stat,operator,threshold,dimensions,period,missing in [
 ('MissingTelemetry',NAMESPACE,'Complete','Maximum','LessThanThreshold',1,[],900,'breaching'),
 ('MissingEvaluator','AWS/Lambda','Invocations','Sum','LessThanThreshold',1,[dict(Name='FunctionName',Value=name)],900,'breaching'),
 ('UpdateFailure','AWS/Lambda','Errors','Sum','GreaterThanThreshold',0,[dict(Name='FunctionName',Value=name)],300,'notBreaching')]:
    resource(key,'CloudWatch::Alarm',AlarmName=name+'-'+key,MetricName=metric,Namespace=namespace,Statistic=stat,
      ComparisonOperator=operator,Threshold=threshold,Dimensions=dimensions,Period=period,EvaluationPeriods=1,TreatMissingData=missing)
widgets=[]
for n,(title,metrics) in enumerate([
 ('CPU cores',['BackendCPU','WorkloadCPU','CPURequests']),
 ('Memory GiB',['WorkingGiB','MemoryRequestsGiB']),
 ('Worker and backend count',['Workers','Ready','BackendReady','Pending']),
 ('Saturation and feed health (fractions)',['HPARatio','Throttle','FeedSlow','GatewayErrorRate']),
 ('Five-worker gates (1 = pass)',['Healthy','CapacityOK','Complete','Quiet']),
 ('Feed requests per second',['FeedRPS'])]):
    widgets.append(dict(type='metric',x=n%2*12,y=n//2*6,width=12,height=6,
       properties=dict(region=region,period=300,stat='Maximum' if n!=4 else 'Minimum',title=title,
         metrics=[[NAMESPACE,m] for m in metrics],view='timeSeries',timezone='+0400')))
resource('Dashboard','CloudWatch::Dashboard',DashboardName=name,DashboardBody=json.dumps({'start':'-PT24H','widgets':widgets}))
print(json.dumps(dict(AWSTemplateFormatVersion='2010-09-09',Resources=resources)))
