"""Select once per run; no implicit external-provider failover."""
import os
from . import groq, gemini


def select_provider():
    name=os.getenv('SRE_PROVIDER','groq').strip().lower()
    if name=='groq':
        return name, groq.MODEL, 'GROQ_API_KEY', groq.complete
    if name=='gemini':
        return name, os.getenv('SRE_MODEL') or gemini.MODEL, 'GEMINI_API_KEY', gemini.complete
    raise ValueError('SRE_PROVIDER must be groq or gemini')
