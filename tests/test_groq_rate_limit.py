import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from providers.groq import complete, retry_delay
from core.agent import investigate
from test_groq_retry import reply, CALL, FINAL, BAD, TOOLS

LIMIT = {'error': {'message': 'Rate limit reached. Please try again in 10.6275s.'}}

class RateLimitTests(unittest.TestCase):
    def setUp(self):
        p=patch.dict(os.environ,{'GROQ_API_KEY':'dummy-key'}); p.start(); self.addCleanup(p.stop)
    def test_header_preferred(self):
        self.assertEqual(retry_delay('HTTP/2 429\r\nRetry-After: 11\r\n',LIMIT['error']['message']),11)
    def test_message_fallback(self):
        self.assertEqual(retry_delay('',LIMIT['error']['message']),10.6275)
        self.assertIsNone(retry_delay('Retry-After: nan','unrelated'))
    def test_retry_identical_context(self):
        bodies=[]
        def run(cmd,**kwargs):
            bodies.append(json.loads(Path(next(x[1:] for x in cmd if x.startswith('@/'))).read_text()))
            return reply(429,LIMIT) if len(bodies)==1 else reply(200,{'choices':[FINAL]})
        with patch('providers.groq.subprocess.run',side_effect=run),patch('providers.groq.time.sleep') as sleep:
            self.assertEqual(complete([{'role':'user','content':'demo'}],TOOLS),FINAL)
            sleep.assert_called_once_with(11.1275)
        self.assertEqual(bodies[0],bodies[1])
    def test_long_delay_fails_safely(self):
        with patch('providers.groq.subprocess.run',return_value=reply(429,{'error':{'message':'Please try again in 60s.'}})) as run,patch('providers.groq.time.sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError,'exceeds request budget'): complete([],TOOLS)
            self.assertEqual(run.call_count,1); sleep.assert_not_called()
    def test_exhausted_rate_retries(self):
        with patch('providers.groq.subprocess.run',return_value=reply(429,LIMIT)) as run,patch('providers.groq.time.sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError,'rate-limit retries exhausted'): complete([],TOOLS)
            self.assertEqual(run.call_count,3); self.assertEqual(sleep.call_count,2)
    def test_mixed_recovery_preserves_evidence(self):
        with tempfile.TemporaryDirectory() as d,patch('providers.groq.subprocess.run',side_effect=[reply(200,{'choices':[CALL]}),reply(400,BAD),reply(429,LIMIT),reply(200,{'choices':[FINAL]})]),patch('providers.groq.time.sleep'):
            folder=Path(d)/'run'; executed=[]
            result=investigate('test',folder,complete,lambda *args: executed.append(args) or {'status':'ok'})
            self.assertEqual(result,FINAL['message']['content']); self.assertEqual(len(executed),1)
            self.assertEqual(len(json.loads((folder/'evidence.json').read_text())),1)
    def test_exhaustion_preserves_partial_run(self):
        with tempfile.TemporaryDirectory() as d,patch('providers.groq.subprocess.run',side_effect=[reply(200,{'choices':[CALL]})]+[reply(429,LIMIT)]*3),patch('providers.groq.time.sleep'):
            folder=Path(d)/'run'
            with self.assertRaisesRegex(RuntimeError,'rate-limit retries exhausted'):
                investigate('test',folder,complete,lambda *args:{'status':'ok'})
            self.assertEqual(len(json.loads((folder/'evidence.json').read_text())),1)
            self.assertFalse((folder/'diagnosis.txt').exists())
