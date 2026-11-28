"""Bounded read-only demo tools. No arbitrary commands, URLs or PromQL from model."""
import json, os, re, subprocess, urllib.parse, urllib.request, math

PROM = os.getenv('PROM_URL', 'http://127.0.0.1:19090').rstrip('/')
JAEGER = os.getenv('JAEGER_URL', 'http://localhost:8084/jaeger/ui').rstrip('/')
NS = os.getenv('SRE_NAMESPACE', 'otel-demo')
CONTEXT = os.getenv('SRE_CONTEXT', 'docker-desktop')

def service_name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}', value):
        raise ValueError('Invalid service name')
    return value

def read(base, path, params=None):
    url = base + path + ('?' + urllib.parse.urlencode(params) if params else '')
    with urllib.request.urlopen(url, timeout=10) as resp:
        raw = resp.read(12_000_001)
    if len(raw)>12_000_000: raise ValueError('Response too large')
    return json.loads(raw)

def discover_services():
    names = read(JAEGER, '/api/services')['data']
    return {'services':[n for n in names if isinstance(n,str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}', n)][:40], 'note':'Instrumented names, not a health check.'}

def service_metrics(service):
    service=service_name(service)
    names=read(PROM,'/api/v1/label/__name__/values',{'match[]':'{__name__=~".*calls_total"}'})['data']
    candidates=[n for n in ('traces_span_metrics_calls_total','span_metrics_calls_total','calls_total') if n in names]
    candidates += [n for n in names if 'span' in n and n not in candidates]
    for name in candidates[:3]:
        if not re.fullmatch(r'[a-zA-Z_:][a-zA-Z0-9_:]*',name): continue
        q=f'sum by (status_code, span_kind) (rate({name}{{service_name="{service}"}}[5m]))'
        r=read(PROM,'/api/v1/query',{'query':q,'timeout':'8s'})
        if r.get('status')!='success': raise ValueError('Prometheus query failed')
        samples=[]
        for s in r['data']['result'][:12]:
            try: rate=float(s['value'][1])
            except (ValueError,TypeError,KeyError,IndexError): continue
            if not math.isfinite(rate): continue
            labels=s.get('metric',{})
            kind=labels.get('span_kind'); status=labels.get('status_code')
            samples.append({'span_kind':kind if kind in ('SPAN_KIND_CLIENT','SPAN_KIND_SERVER','SPAN_KIND_INTERNAL','SPAN_KIND_PRODUCER','SPAN_KIND_CONSUMER','SPAN_KIND_UNSPECIFIED') else 'unknown', 'span_status':status if status in ('STATUS_CODE_UNSET','STATUS_CODE_OK','STATUS_CODE_ERROR') else 'unknown', 'spans_per_second':round(rate,6)})
        if samples: return {'window':'5m','samples':samples,'query_warnings_present':bool(r.get('warnings')),'note':'No baseline. Span rates are not customer rates. UNSET is neither success nor failure; absent series is not zero.'}
    return {'status':'no_data','note':'No compatible metric series found.'}

def summarize_traces(traces, service):
    output=[]; edges={}
    for trace in traces[:6]:
        spans=[]
        for s in trace.get('spans',[]):
            name=trace.get('processes',{}).get(s.get('processID'),{}).get('serviceName','')
            if not isinstance(name,str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}',name): name='unknown'
            tags={t.get('key'):t.get('value') for t in s.get('tags',[])}
            status=str(tags.get('otel.status_code',tags.get('status.code',''))).upper()
            http=str(tags.get('http.response.status_code',tags.get('http.status_code','')))
            error=str(tags.get('error','')).lower()=='true' or status in ('ERROR','STATUS_CODE_ERROR','2') or (http.isdigit() and int(http)>=500)
            spans.append({'id':s.get('spanID'),'service':name,'duration_ms':round(s.get('duration',0)/1000,2),'error_marker':error})
        by_id={s['id']:s for s in spans if s['id']}
        for raw in trace.get('spans',[]):
            child=by_id.get(raw.get('spanID'))
            if not child: continue
            for ref in raw.get('references',[]):
                if ref.get('refType')!='CHILD_OF' or ref.get('traceID')!=trace.get('traceID'): continue
                parent=by_id.get(ref.get('spanID'))
                if parent and parent['service']!=child['service'] and service in (parent['service'],child['service']):
                    edge=(parent['service'],child['service']); edges[edge]=edges.get(edge,0)+1
        targets=[s for s in spans if s['service']==service]; errors=[s for s in spans if s['error_marker']]
        selected=[]; seen=set()
        for s in sorted(targets,key=lambda s:(not s['error_marker'],-s['duration_ms']))[:2]+sorted(errors,key=lambda s:-s['duration_ms'])[:2]+sorted(spans,key=lambda s:-s['duration_ms'])[:1]:
            key=s['id'] or (s['service'],s['duration_ms'],s['error_marker'])
            if key not in seen:
                seen.add(key); selected.append({k:s[k] for k in ('service','duration_ms','error_marker')})
        output.append({'target_span_count':len(targets),'error_span_count':len(errors),'spans':selected})
    return {'sample_count':len(output),'window':'15m','samples':output,'observed_dependency_edges':[{'caller':a,'callee':b,'sampled_edges':n} for (a,b),n in sorted(edges.items(),key=lambda e:-e[1])[:8]],'note':'Target spans prioritized. Edges are sampled cross-service parent-child links, not a complete dependency graph. Sample not representative; parent durations include children; false marker is not proof of success.'}

def recent_traces(service):
    service=service_name(service)
    traces=read(JAEGER,'/api/traces',{'service':service,'lookback':'15m','limit':6})['data'] or []
    return summarize_traces(traces,service) if traces else {'status':'no_data','note':'No traces returned.'}

def kubectl_json(*args):
    cmd=['kubectl','--context',CONTEXT,'-n',NS,*args,'-o','json','--request-timeout=8s']
    env={k:v for k,v in os.environ.items() if k not in ('GROQ_API_KEY','GEMINI_API_KEY','GOOGLE_API_KEY')}
    p=subprocess.run(cmd,capture_output=True,text=True,check=True,timeout=12,env=env)
    return json.loads(p.stdout)

def pod_status(service):
    service=service_name(service)
    pods=kubectl_json('get','pods')['items']
    matched=[p for p in pods if p['metadata']['name']==service or p['metadata']['name'].startswith(service+'-') or p['metadata'].get('labels',{}).get('app.kubernetes.io/name')==service]
    result=[]
    for p in matched[:3]:
        st=p.get('status',{}); containers=[]
        for typ, field in [('app','containerStatuses'),('init','initContainerStatuses')]:
            for c in st.get(field,[])[:4]:
                state=c.get('state',{}); prev=c.get('lastState',{}).get('terminated',{})
                current=next(iter(state),'unknown')
                def clean(v): return v if isinstance(v,str) and re.fullmatch(r'[a-zA-Z0-9_.:+-]{1,64}',v) else None
                containers.append({'type':typ,'target':c.get('name')==service,'ready':c.get('ready'),'state':current,'reason':clean(state.get(current,{}).get('reason')),'historical_restarts':c.get('restartCount'),'previous_reason':clean(prev.get('reason')),'previous_exit_code':prev.get('exitCode'),'previous_finished_at':clean(prev.get('finishedAt'))})
        result.append({'phase':st.get('phase'),'containers':containers})
    return {'matched_pod_count':len(matched),'pods':result,'note':'Label or name-prefix matching. Historical failures are not current failures.'} if matched else {'status':'no_data','note':'No matching pods; not proof of absence.'}

# No raw log lines, messages, or arbitrary labels leave this function.
LOG_PATTERNS = {
    'timeout': r'\b(?:time[ -]?out|timed out|deadline exceeded)\b',
    'connection_refused': r'\bconnection refused\b',
    'out_of_memory': r'\b(?:out of memory|oomkilled|memoryerror)\b',
    'configuration': r'\b(?:invalid configuration|configuration error|missing configuration)\b',
    'panic_or_fatal': r'\b(?:panic|fatal)\b',
    'error_word': r'\b(?:error|exception|failed|failure)\b',
}

def classify_logs(text):
    lines=text.splitlines(); counts={k:0 for k in LOG_PATTERNS}
    for line in lines:
        for name,pattern in LOG_PATTERNS.items():
            if re.search(pattern,line,re.I): counts[name]+=1
    return {'lines_examined':len(lines),'keyword_matching_lines':counts}

def read_log(pod, container, previous=False):
    if not re.fullmatch(r'[a-z0-9][a-z0-9.-]{0,252}',pod) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,62}',container):
        raise ValueError('Invalid workload identity')
    cmd=['kubectl','--context',CONTEXT,'-n',NS,'logs',pod,'-c',container,'--tail=100','--limit-bytes=65536','--request-timeout=8s']
    cmd+=['--previous=true'] if previous else ['--since=15m']
    env={k:v for k,v in os.environ.items() if k not in ('GROQ_API_KEY','GEMINI_API_KEY','GOOGLE_API_KEY')}
    try:
        p=subprocess.run(cmd,capture_output=True,text=True,errors='replace',timeout=12,env=env)
    except (OSError,subprocess.TimeoutExpired): return {'available':False,'note':'Log request failed or timed out.'}
    if p.returncode: return {'available':False,'note':'Logs unavailable or access denied.'}
    return {'available':True,**classify_logs(p.stdout)}

def log_summary(service):
    service=service_name(service)
    pods=kubectl_json('get','pods')['items']; summaries=[]
    for pod in pods:
        meta=pod['metadata']; name=meta['name']; labels=meta.get('labels',{})
        if not (name==service or name.startswith(service+'-') or labels.get('app.kubernetes.io/name')==service): continue
        for c in pod.get('status',{}).get('containerStatuses',[]):
            if c.get('name')!=service: continue
            current=read_log(name,service)
            previous=read_log(name,service,True) if c.get('restartCount',0)>0 else {'available':False,'note':'No recorded restarts.'}
            summaries.append({'current':current,'previous':previous})
            break
        if len(summaries)>=2: break
    if not summaries: return {'status':'no_data','note':'No exact matching application container.'}
    status='ok' if any(s[k]['available'] for s in summaries for k in ('current','previous')) else 'no_data'
    return {'status':status,'containers':summaries,'note':'Only keyword counts leave this tool; no raw log content. Current: last 15m; previous: last terminated instance if retained. Each bounded to 100 lines/64KiB. Counts can overlap, match benign text, and do not establish causes; empty logs do not prove health.'}

FUNCTIONS={'discover_services':discover_services,'service_metrics':service_metrics,'recent_traces':recent_traces,'pod_status':pod_status,'log_summary':log_summary}
DESCRIPTIONS={'discover_services':'Find instrumented service names when unknown.','service_metrics':'Get recent span rates by status and kind for a service.','recent_traces':'Inspect target spans and error spans in sampled distributed traces.','pod_status':'Inspect application and init container readiness, restarts and last termination time in configured namespace.','log_summary':'Inspect current and previous application container logs locally and return bounded keyword counts only. Useful after errors or historical restarts.'}
TOOLS=[{'type':'function','function':{'name':name,'description':DESCRIPTIONS[name],'parameters':{'type':'object','properties':{} if name=='discover_services' else {'service':{'type':'string','description':'Exact service name'}},'required':[] if name=='discover_services' else ['service'],'additionalProperties':False}}} for name in FUNCTIONS]

def invoke(name,args):
    if name not in FUNCTIONS or not isinstance(args,dict): raise ValueError('Unknown tool or arguments')
    if set(args)!= (set() if name=='discover_services' else {'service'}): raise ValueError('Unexpected arguments')
    if 'service' in args: service_name(args['service'])
    return FUNCTIONS[name](**args)
