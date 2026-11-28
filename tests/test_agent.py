import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from core.agent import investigate
from tools.read_only import invoke, summarize_traces, service_metrics, pod_status
from providers.groq import complete

def call(id, name, args):
    return {'finish_reason':'tool_calls','message':{'role':'assistant','content':None,'tool_calls':[{'id':id,'type':'function','function':{'name':name,'arguments':json.dumps(args)}}]}}

class Tests(unittest.TestCase):
    def test_dynamic_loop(self):
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/'run'; calls=[]
            def model(messages,tools,allowed):
                calls.append(len(messages))
                if len(calls)==1: return call('a','pod_status',{'service':'checkout'})
                if len(calls)==2:
                    self.assertEqual(messages[-1]['tool_call_id'],'a')
                    self.assertTrue((dest/'evidence.json').exists())
                    return call('b','recent_traces',{'service':'payment'})
                self.assertEqual(messages[-1]['tool_call_id'],'b')
                return {'finish_reason':'stop','message':{'content':'E1 and E2: uncertain'}}
            executed=[]
            def tool(name,args): executed.append((name,args)); return {'test':True}
            result=investigate('test',dest,model,tool)
            self.assertEqual(result,'E1 and E2: uncertain')
            self.assertEqual(executed,[('pod_status',{'service':'checkout'}),('recent_traces',{'service':'payment'})])
            self.assertEqual(len(json.loads((dest/'evidence.json').read_text())),2)
    def test_allowlist(self):
        for name,args in [('delete_pod',{}),('pod_status',{'service':'checkout','namespace':'default'}),('service_metrics',{'service':'x"}'})]:
            with self.assertRaises(ValueError): invoke(name,args)
    def test_trace_target_priority(self):
        trace={'processes':{'p':{'serviceName':'checkout'},'q':{'serviceName':'frontend'}},'spans':[{'spanID':'a','processID':'p','duration':1000,'tags':[]},{'spanID':'b','processID':'q','duration':2000000,'tags':[]}]}
        r=summarize_traces([trace],'checkout')['samples'][0]
        self.assertEqual(r['target_span_count'],1); self.assertEqual(r['spans'][0]['service'],'checkout')
    def test_metric_timestamp_not_rate(self):
        with patch('tools.read_only.read',side_effect=[{'data':['traces_span_metrics_calls_total']},{'status':'success','data':{'result':[{'metric':{'span_kind':'SPAN_KIND_SERVER','status_code':'STATUS_CODE_UNSET'},'value':[1795705744,'0.05']}]}}]):
            self.assertEqual(service_metrics('checkout')['samples'][0]['spans_per_second'],0.05)
    def test_duplicate_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/'run'; replies=iter([call('a','pod_status',{'service':'checkout'}),call('b','pod_status',{'service':'checkout'}),{'finish_reason':'stop','message':{'content':'E1 only'}}]); executed=[]
            investigate('test',dest,lambda *args:next(replies),lambda *args:executed.append(args) or {'ok':True})
            self.assertEqual(len(executed),1); self.assertFalse(json.loads((dest/'evidence.json').read_text())[1]['ok'])
    def test_no_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(RuntimeError,'No successful evidence'):
                investigate('test',Path(d)/'run',lambda *a:{'finish_reason':'stop','message':{'content':'healthy'}})
    def test_cloud_protocol(self):
        from types import SimpleNamespace
        import os
        def mock_run(cmd,**kwargs):
            self.assertNotIn('dummy-key',' '.join(cmd)); self.assertIn('dummy-key',kwargs['input']); self.assertNotIn('GROQ_API_KEY',kwargs['env'])
            data=json.loads(Path(next(x[1:] for x in cmd if x.startswith('@/'))).read_text())
            self.assertEqual(data['tool_choice'],'auto'); self.assertTrue(data['tools'])
            return SimpleNamespace(returncode=0,stdout=json.dumps({'choices':[call('a','discover_services',{})]})+'\n200')
        with patch.dict(os.environ,{'GROQ_API_KEY':'dummy-key'}),patch('providers.groq.subprocess.run',side_effect=mock_run):
            self.assertEqual(complete([], [{'type':'function'}])['finish_reason'],'tool_calls')
    def test_log_summary_no_raw_content(self):
        from tools.read_only import log_summary
        from types import SimpleNamespace
        pod={'metadata':{'name':'checkout-abc'},'status':{'containerStatuses':[{'name':'checkout','restartCount':3}]}}
        with patch('tools.read_only.kubectl_json',return_value={'items':[pod]}),patch('tools.read_only.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout='ERROR timeout secret=DEMO_SECRET')) as run:
            result=log_summary('checkout')
            self.assertEqual(result['containers'][0]['current']['keyword_matching_lines']['timeout'],1)
            self.assertNotIn('DEMO_SECRET',json.dumps(result)); self.assertEqual(run.call_count,2)
            self.assertIn('--previous=true',run.call_args.args[0])
            self.assertIn('--since=15m',run.call_args_list[0].args[0])
    def test_logs_missing_is_not_healthy(self):
        from tools.read_only import log_summary
        from types import SimpleNamespace
        pod={'metadata':{'name':'checkout-abc'},'status':{'containerStatuses':[{'name':'checkout','restartCount':0}]}}
        with patch('tools.read_only.kubectl_json',return_value={'items':[pod]}),patch('tools.read_only.subprocess.run',return_value=SimpleNamespace(returncode=1,stdout='')):
            self.assertEqual(log_summary('checkout')['status'],'no_data')
    def test_trace_dependencies(self):
        trace={'traceID':'abc','processes':{'p':{'serviceName':'checkout'},'q':{'serviceName':'payment'}},'spans':[{'spanID':'a','processID':'p','duration':2000,'tags':[]},{'spanID':'b','processID':'q','duration':1000,'tags':[],'references':[{'refType':'CHILD_OF','traceID':'abc','spanID':'a'}]}]}
        self.assertEqual(summarize_traces([trace],'checkout')['observed_dependency_edges'],[{'caller':'checkout','callee':'payment','sampled_edges':1}])
if __name__=='__main__': unittest.main()
