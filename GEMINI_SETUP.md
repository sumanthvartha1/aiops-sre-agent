# V1.2 — Gemini provider integration

Extract this patch into the existing aiops-v1.1 directory (not a nested folder).
It includes the earlier Groq retry patches, preserves existing runs, and adds Gemini.

```bash
python3 -m unittest discover -s tests -v
export SRE_PROVIDER=gemini
export SRE_MODEL=gemini-3.5-flash-lite
# Set GEMINI_API_KEY privately if not already exported.
export SRE_CONTEXT=docker-desktop
export SRE_NAMESPACE=otel-demo
export PROM_URL=http://localhost:19090
export JAEGER_URL=http://localhost:8084/jaeger/ui
python3 main.py 'Investigate checkout failures using metrics, traces, pod status and logs. Follow observed downstream dependencies. Cite evidence and do not make changes.' --cloud
```
`--cloud` consents to sending selected demo evidence to the selected provider.
Check project billing/usage and data terms before sending evidence. No automatic
provider failover: to select Groq use `export SRE_PROVIDER=groq` and set its key.
Groq retains its existing configured model. Gemini uses SRE_MODEL.
29 mocked unit tests passed; live Gemini tool-call rounds are not verified.
The prior 75-second loop budget is checked between rounds, not a strict global deadline.
Use the shell timeout as an outer bound. Raw logs remain local; only keyword counts
are supplied. Dedicated read-only Kubernetes RBAC and diagnosis validation remain pending.
