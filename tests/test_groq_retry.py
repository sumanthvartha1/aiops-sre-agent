import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from providers.groq import complete, ToolGenerationError
from core.agent import investigate

BAD = {'error': {'code':'tool_use_failed','message':'Tool call validation failed: attempted to call tool pod_status<|channel|>commentary','failed_generation':'do not replay'}}
TOOLS = [{'type':'function','function':{'name':'pod_status','parameters':{'type':'object'}}}]
CALL = {'finish_reason':'tool_calls','message':{'role':'assistant','content':None,'tool_calls':[{'id':'a','type':'function','function':{'name':'pod_status','arguments':'{"service":"checkout"}'}}]}}
FINAL = {'finish_reason':'stop','message':{'content':'E1: incomplete evidence'}}

def reply(status, data):
    return SimpleNamespace(returncode=0,stdout=json.dumps(data)+'\n'+str(status))

class RetryTests(unittest.TestCase):
    def setUp(self):
        p=patch.dict(os.environ,{'GROQ_API_KEY':'dummy-key'}); p.start(); self.addCleanup(p.stop)
    def test_retry_same_context_and_tools(self):
        bodies=[]
        def run(cmd,**kwargs):
            body=json.loads(Path(next(x[1:] for x in cmd if x.startswith('@/'))).read_text()); bodies.append(body)
            return reply(400,BAD) if len(bodies)==1 else reply(200,{'choices':[CALL]})
        messages=[{'role':'user','content':'test'}]
        with patch('providers.groq.subprocess.run',side_effect=run):
            self.assertEqual(complete(messages,TOOLS),CALL)
        self.assertEqual([b['temperature'] for b in bodies],[0.6,0.4])
        for b in bodies:
            self.assertEqual(b['messages'],messages); self.assertEqual(b['tools'],TOOLS); self.assertNotIn('disable_tool_validation',b)
    def test_exhausted_retries(self):
        with patch('providers.groq.subprocess.run',return_value=reply(400,BAD)) as run:
            with self.assertRaises(ToolGenerationError): complete([],TOOLS)
            self.assertEqual(run.call_count,3)
    def test_no_retry_other_http_error(self):
        for status in (400,401,403):
            with self.subTest(status=status),patch('providers.groq.subprocess.run',return_value=reply(status,{'error':{'message':'unrelated error'}})) as run:
                with self.assertRaisesRegex(RuntimeError,f'HTTP {status}'): complete([],TOOLS)
                self.assertEqual(run.call_count,1)
    def test_recovery_does_not_repeat_tools(self):
        with tempfile.TemporaryDirectory() as d,patch('providers.groq.subprocess.run',side_effect=[reply(200,{'choices':[CALL]}),reply(400,BAD),reply(200,{'choices':[FINAL]})]):
            executed=[]; folder=Path(d)/'run'
            result=investigate('test',folder,complete,lambda *args: executed.append(args) or {'status':'ok'})
            self.assertEqual(result,FINAL['message']['content']); self.assertEqual(len(executed),1)
            self.assertEqual(len(json.loads((folder/'evidence.json').read_text())),1)
    def test_deadline_stops_retry(self):
        with patch('providers.groq.time.monotonic',side_effect=[0,0,26]),patch('providers.groq.subprocess.run',return_value=reply(400,BAD)) as run:
            with self.assertRaisesRegex(RuntimeError,'deadline'): complete([],TOOLS)
            self.assertEqual(run.call_count,1)
    def test_exhaustion_preserves_evidence(self):
        with tempfile.TemporaryDirectory() as d,patch('providers.groq.subprocess.run',side_effect=[reply(200,{'choices':[CALL]})]+[reply(400,BAD)]*3):
            folder=Path(d)/'run'
            with self.assertRaises(ToolGenerationError): investigate('test',folder,complete,lambda *args:{'status':'ok'})
            self.assertEqual(len(json.loads((folder/'evidence.json').read_text())),1)
            self.assertFalse((folder/'diagnosis.txt').exists())
