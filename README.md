# AI SRE agent — dynamic investigation v1.1
Requires Python 3.10+, curl, kubectl, existing port-forwards, Groq API key. No pip dependencies. This is a demo-only read-only prototype; existing kubeconfig permissions are not restricted by this code, so use only the intended demo context. Do not send real production data or secrets to a third party. Bounded pod logs are read locally and summarized as keyword counts. Raw log lines are not persisted or sent to the model. Tool requests and normalized evidence are sent externally only with --cloud. Questions may also be transmitted; don't include secrets.

From WSL in this directory:
```
export SRE_CONTEXT=docker-desktop
export SRE_NAMESPACE=otel-demo
export PROM_URL=http://localhost:19090
export JAEGER_URL=http://localhost:8084/jaeger/ui
python3 -m unittest discover -s tests -v
time timeout 100s python3 main.py 'Investigate checkout health. Check metrics, traces and pod status; follow evidence to dependencies if needed.' --cloud
```
Use the existing working PROM_URL if different. Key must already be exported. If not, `read -rsp 'Groq API key: ' GROQ_API_KEY; export GROQ_API_KEY; echo`.

The model selects only five registered functions. The loop validates arguments, blocks duplicates, permits at most eight tool calls and eight model requests (seven tool-selection rounds and a final report), and checks elapsed time between calls; the shell timeout provides a hard limit. Each run gets its own runs/<id>/evidence.json and, if successful, diagnosis.txt. Local evidence is persisted after each tool. Evidence references are requested in the prompt but claims are not automatically validated. No live API tests were run by the developer; local mocked tests verify mechanics only. Groq rate limits may stop an investigation; do not repeatedly retry immediately. No automatic alert handling, OpenSearch integration, remediation, or dedicated RBAC identity yet. Log counts are coarse clues, not proof. Sampled trace edges are not a full dependency map. The model is instructed not to assert a confirmed root cause; this is not an automated factual guarantee.
