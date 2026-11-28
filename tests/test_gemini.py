import json, os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from providers import gemini
from providers.select import select_provider
from core.agent import investigate

class GeminiTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ, {'GEMINI_API_KEY':'dummy','SRE_MODEL':'gemini-3.5-flash-lite','SRE_PROVIDER':'gemini'})
        self.env.start(); self.addCleanup(self.env.stop)
    def test_selection(self):
        self.assertEqual(select_provider()[:3],('gemini','gemini-3.5-flash-lite','GEMINI_API_KEY'))
        with patch.dict(os.environ,{'SRE_PROVIDER':'groq'}):
            self.assertEqual(select_provider()[:3],('groq','openai/gpt-oss-20b','GROQ_API_KEY'))
    def test_invalid_provider(self):
        with patch.dict(os.environ,{'SRE_PROVIDER':'other'}), self.assertRaises(ValueError): select_provider()
    def test_payload_and_final_tool_choice(self):
        response={'choices':[{'message':{'content':'ok'},'finish_reason':'stop'}]}
        with patch.object(gemini,'_request',return_value=(200,response,'')) as req:
            gemini.complete([{'role':'user','content':'test'}],[{'type':'function'}],False)
            body=req.call_args.args[0]
            self.assertEqual(body['model'],'gemini-3.5-flash-lite'); self.assertEqual(body['tool_choice'],'none')
            self.assertNotIn('include_reasoning',body)
    def test_402_no_retry(self):
        with patch.object(gemini,'_request',return_value=(402,[{'error':{'message':'depleted'}}],'')) as req:
            with self.assertRaisesRegex(RuntimeError,'402'): gemini.complete([],[])
            self.assertEqual(req.call_count,1)
    def test_429_retry(self):
        with patch.object(gemini,'_request',side_effect=[(429,{'error':{'message':'limit'}},'retry-after: 1\n'),(200,{'choices':[{'message':{'content':'ok'}}]},'')]) as req, patch.object(gemini.time,'sleep') as sleep:
            self.assertEqual(gemini.complete([],[])['message']['content'],'ok'); sleep.assert_called_once_with(1.5)
            self.assertEqual(req.call_count,2)
    def test_signature_round_trip(self):
        sig={'google':{'thought_signature':'opaque-example'}}
        call={'id':'call-1','type':'function','function':{'name':'pod_status','arguments':'{"service":"checkout"}'},'extra_content':sig}
        first={'finish_reason':'tool_calls','message':{'role':'assistant','content':None,'tool_calls':[call],'extra_content':sig}}
        second={'finish_reason':'stop','message':{'content':'E1: uncertain'}}
        def reply(messages,tools,allowed):
            if len(messages)==2: return first
            self.assertEqual(messages[-2]['extra_content'],sig)
            self.assertEqual(messages[-2]['tool_calls'][0]['extra_content'],sig)
            self.assertEqual(messages[-1]['tool_call_id'],'call-1'); return second
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(investigate('test',Path(d)/'run',reply,lambda *_:{'status':'ok'}),'E1: uncertain')
