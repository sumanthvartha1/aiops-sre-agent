import argparse, os, sys, time, uuid
from pathlib import Path
from core.agent import investigate
from providers.select import select_provider

def main():
    p=argparse.ArgumentParser(description='Read-only AI SRE agent for demo data')
    p.add_argument('question'); p.add_argument('--cloud',action='store_true',help='Authorize sending selected demo evidence to the selected cloud provider')
    a=p.parse_args()
    try: provider, model_id, key_name, complete = select_provider()
    except ValueError as exc: p.error(str(exc))
    if not a.cloud: p.error(f'Use --cloud only after consenting to send selected demo evidence to {provider}')
    if not os.getenv(key_name): p.error(f'Set {key_name} first')
    print(f'[provider] {provider} / {model_id}',flush=True)
    if len(a.question)>1000: p.error('Question too long')
    folder=Path('runs')/uuid.uuid4().hex[:12]; start=time.monotonic()
    try:
        report=investigate(a.question,folder,model=complete)
        print('\n'+report); print(f'Elapsed: {time.monotonic()-start:.1f}s; saved to {folder}'); return 0
    except (Exception,KeyboardInterrupt) as exc:
        print(f'Incomplete: {str(exc)}. Local evidence: {folder}',file=sys.stderr); return 1
if __name__=='__main__': sys.exit(main())
