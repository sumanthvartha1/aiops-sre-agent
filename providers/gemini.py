"""Gemini OpenAI-compatible transport; keep provider metadata opaque."""
import json
import os
import subprocess
import tempfile
import time
from .groq import retry_delay

URL = 'https://generativelanguage.googleapis.com/v1beta/openai/chat/completions'
MODEL = 'gemini-3.5-flash-lite'


def _request(body, key, remaining):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8') as f, tempfile.NamedTemporaryFile(mode='w+', encoding='utf-8') as headers:
        json.dump(body, f, allow_nan=False)
        f.flush()
        env = {k:v for k,v in os.environ.items() if k not in ('GROQ_API_KEY','GEMINI_API_KEY','GOOGLE_API_KEY')}
        p = subprocess.run(['curl','-q','--silent','--show-error','--max-time',f'{remaining:.3f}',
            '--max-filesize','2000000','--header','@-','--data-binary','@'+f.name,
            '--dump-header',headers.name,'--write-out','\n%{http_code}',URL],
            input='Authorization: Bearer '+key+'\nContent-Type: application/json\n',
            text=True,capture_output=True,timeout=remaining+1,env=env)
        headers.seek(0)
        header_text=headers.read()
    if p.returncode:
        raise RuntimeError(f'Gemini curl failed (exit {p.returncode})')
    raw, sep, status=p.stdout.rpartition('\n')
    if not sep or not status.isdigit():
        raise RuntimeError('Gemini response missing HTTP status')
    try:
        data=json.loads(raw)
    except ValueError:
        raise RuntimeError(f'Gemini HTTP {status}: non-JSON response') from None
    return int(status), data, header_text


def complete(messages, tools, allow_tools=True):
    key=os.getenv('GEMINI_API_KEY','')
    if not key or any(c in key for c in '\r\n'):
        raise ValueError('Missing or invalid GEMINI_API_KEY')
    body={'model':os.getenv('SRE_MODEL') or MODEL,'messages':messages,'stream':False,
          'max_completion_tokens':2048}
    # Keep declarations available when finishing a tool conversation, but forbid new calls.
    if tools:
        body.update(tools=tools, tool_choice='auto' if allow_tools else 'none')
    deadline=time.monotonic()+25
    for attempt in range(3):
        remaining=deadline-time.monotonic()
        if remaining<0.1: raise RuntimeError('Gemini request deadline reached')
        status,data,headers=_request(body,key,remaining)
        if status==200:
            try: choice=data['choices'][0]; msg=choice['message']
            except (KeyError,IndexError,TypeError): raise RuntimeError('Gemini response lacks a choice') from None
            if not isinstance(msg,dict): raise RuntimeError('Invalid Gemini message')
            usage=data.get('usage',{})
            if isinstance(usage,dict):
                print('[gemini] tokens:', ', '.join(f'{k}={usage[k]}' for k in ('prompt_tokens','completion_tokens','total_tokens') if isinstance(usage.get(k),int)),flush=True)
            return choice
        error=data[0] if isinstance(data,list) and data else data
        error=error.get('error',{}) if isinstance(error,dict) else {}
        detail=str(error.get('message','')) if isinstance(error,dict) else ''
        # Do not echo provider error bodies: they may contain telemetry or credentials.
        if status==402: raise RuntimeError('Gemini HTTP 402: billing/prepaid credits unavailable')
        if status not in (429,503): raise RuntimeError(f'Gemini HTTP {status}: request rejected; inspect project/model configuration')
        delay=retry_delay(headers,detail)
        if delay is None and isinstance(error,dict):
            for item in error.get('details',[]) or []:
                if isinstance(item,dict) and str(item.get('@type','')).endswith('RetryInfo'):
                    try: delay=float(str(item['retryDelay']).removesuffix('s'))
                    except (ValueError,KeyError): pass
        delay=max(1.0,delay+0.5) if delay is not None else 2.0**(attempt+1)
        if attempt==2 or delay+1>=deadline-time.monotonic():
            raise RuntimeError(f'Gemini HTTP {status}: retry budget exhausted; evidence retained')
        print(f'[gemini] HTTP {status}; waiting {delay:.2f}s before retry {attempt+1}/2',flush=True)
        time.sleep(delay)
