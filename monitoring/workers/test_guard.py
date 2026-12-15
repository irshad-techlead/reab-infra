import datetime as dt
import importlib.util
from pathlib import Path
import unittest
from guard import decide, evidence, UTC

spec=importlib.util.spec_from_file_location('collect',Path(__file__).resolve().parents[2]/'manifests/core/worker-guard/collect.py')
c=importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
now=dt.datetime(2026,12,16,0,3,tzinfo=UTC)

class CW:
    def get_metric_statistics(self, **k):
        points=[dict(Timestamp=dt.datetime.fromtimestamp(t,UTC),Minimum=1,SampleCount=k["Period"]//300)
          for t in range(int(k['StartTime'].timestamp()),int(k['EndTime'].timestamp()),k['Period'])]
        if k["MetricName"]==getattr(self,'gap',''): points.pop(1)
        if k["MetricName"]==getattr(self,'bad',''): points[1]["Minimum"]=0
        return dict(Datapoints=points)

class Guard(unittest.TestCase):
    def test_open(self):
        self.assertEqual(decide(now,6,6,*evidence(CW(),now,True))[0],5)
    def test_closed(self):
        for metric in ['Healthy','CapacityOK']:
            for issue in ['gap','bad']:
                cw=CW()
                setattr(cw,issue,metric)
                self.assertEqual(decide(now,6,6,*evidence(cw,now,True))[0],6)
    def test_day(self):
        self.assertEqual(decide(now.replace(hour=15),6,6,[True],True)[0],6)
    def test_stabilized(self):
        self.assertEqual(decide(now.replace(hour=15),5,5,[True],False)[0],5)
    def test_rollback(self):
        for r in ([],[True,False]):
            self.assertEqual(decide(now,5,5,r,False)[0],6)
    def test_scope(self):
        with self.assertRaises(ValueError): decide(now,2,6,[True],True)
    def test_health(self):
        v=dict(Workers=6,Ready=6,CPUWorkers=6,MemoryWorkers=6,CPURequests=13,MemoryRequestsGiB=80,
               WorkloadCPU=8,WorkingGiB=75,BusiestCPU=2,BusiestGiB=23,Fresh=5,BackendReady=6,BackendSamples=6,
               CanDisrupt=1,Autoscaler=1,Pending=0,Unavailable=0,Rollout=0,HPARatio=.7,Throttle=.01,
               FeedRPS=1,FeedSlow=.02,GatewayErrorRate=0)
        self.assertEqual(c.evaluate(v)['Healthy'],1)
        for key,val in dict(Ready=5,CPURequests=15,Fresh=120,MemoryRequestsGiB=105,WorkloadCPU=13,
                BackendReady=1,CanDisrupt=0,Autoscaler=0,Pending=1,Rollout=1,HPARatio=1,
                Throttle=.1,FeedSlow=.15,GatewayErrorRate=.01).items():
            self.assertEqual(c.evaluate({**v,key:val})['Healthy'],0,key)

if __name__=='__main__': unittest.main()
