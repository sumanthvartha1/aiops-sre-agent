"""Groq chat completions with bounded tool-generation and rate-limit retries."""
import json
import os
import re
import math
import subprocess
import tempfile
import time

URL = 'https://api.groq.com/openai/v1/chat/completions'
MODEL = 'openai/gpt-oss-20b'
TEMPERATURES = (0.6, 0.4, 0.2)
REQUEST_BUDGET = 25.0

class ToolGenerationError(RuntimeError):
    """Provider rejected model-generated tool call before execution."""


class RateLimitError(RuntimeError):
    def __init__(self, detail, retry_after=None):
        super().__init__('Groq HTTP 429: '+detail)
        self.retry_after = retry_after


def retry_delay(headers, detail):
    # Groq documents numeric Retry-After seconds. Use the error body as fallback.
    values = re.findall(r'^retry-after:[ \t]*([^\r\n]+)', headers, re.I | re.M)
    if values:
        try:
            delay = float(values[-1])
            if math.isfinite(delay) and delay >= 0:
                return delay
        except ValueError:
            pass
    match = re.search(r'try again in\s+(\d+(?:\.\d+)?)\s*s\b', detail, re.I)
    if match:
        delay = float(match.group(1))
        if math.isfinite(delay):
            return delay
    return None


def _request(body, key, remaining):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8') as f, tempfile.NamedTemporaryFile(mode='w+', encoding='utf-8') as headers:
        json.dump(body, f, allow_nan=False)
        f.flush()
        env = {k: v for k, v in os.environ.items() if k not in ('GROQ_API_KEY','GEMINI_API_KEY','GOOGLE_API_KEY')}
        p = subprocess.run(
            ['curl', '-q', '--silent', '--show-error', '--max-time',
             f'{remaining:.3f}', '--max-filesize', '2000000', '--header', '@-',
             '--data-binary', '@'+f.name, '--dump-header', headers.name, '--write-out', '\n%{http_code}', URL],
            input='Authorization: Bearer '+key+'\nContent-Type: application/json\n',
            text=True, capture_output=True, timeout=remaining+1, env=env)
        headers.seek(0)
        response_headers = headers.read()
    if p.returncode:
        raise RuntimeError(f'curl failed (exit {p.returncode})')
    raw, sep, status = p.stdout.rpartition('\n')
    if not sep or not status.isdigit():
        raise RuntimeError('Missing HTTP status')
    if int(status) != 200:
        try:
            err = json.loads(raw).get('error', {})
            if not isinstance(err, dict):
                err = {}
            detail = str(err.get('message', ''))
        except (ValueError, AttributeError):
            err = {}
            detail = 'Non-JSON gateway response'
        # Never execute or replay failed_generation, and do not log its contents.
        if status == '400' and (err.get('code') == 'tool_use_failed' or
                'tool call validation failed' in detail.lower()):
            raise ToolGenerationError('Groq HTTP 400: rejected model tool call')
        safe_detail = detail.replace(key, '[REDACTED]')[:400]
        if status == '429':
            raise RateLimitError(safe_detail, retry_delay(response_headers, detail))
        raise RuntimeError(f'Groq HTTP {status}: '+safe_detail)
    return json.loads(raw)['choices'][0]


def complete(messages, tools, allow_tools=True):
    key = os.getenv('GROQ_API_KEY', '')
    if not key or any(c in key for c in '\r\n'):
        raise ValueError('Missing or invalid GROQ_API_KEY')
    body = {'model': MODEL, 'messages': messages, 'stream': False,
            'max_completion_tokens': 700, 'include_reasoning': False,
            'reasoning_effort': 'low'}
    if allow_tools:
        body.update(tools=tools, tool_choice='auto')
    deadline = time.monotonic()+REQUEST_BUDGET
    malformed = 0
    limited = 0
    while True:
        remaining = deadline-time.monotonic()
        if remaining < 0.1:
            raise RuntimeError('Groq request/retry deadline reached; evidence retained')
        try:
            return _request(dict(body, temperature=TEMPERATURES[malformed]), key, remaining)
        except ToolGenerationError:
            if malformed == len(TEMPERATURES)-1:
                raise ToolGenerationError('Groq rejected tool generation after 3 attempts; investigation incomplete') from None
            malformed += 1
            print(f'[model] malformed tool call rejected; retry {malformed}/2', flush=True)
        except RateLimitError as exc:
            if limited >= 2:
                raise RuntimeError('Groq HTTP 429: rate-limit retries exhausted; evidence retained') from None
            # Respect the server delay and leave time for the next HTTP request.
            delay = max(1.0, exc.retry_after + 0.5) if exc.retry_after is not None else 2.0 ** (limited+1)
            if delay + 1.0 >= deadline-time.monotonic():
                raise RuntimeError('Groq HTTP 429: retry delay exceeds request budget; evidence retained') from None
            limited += 1
            print(f'[model] rate limited; waiting {delay:.2f}s before retry {limited}/2', flush=True)
            time.sleep(delay)
