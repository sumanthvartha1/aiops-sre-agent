# **AI SRE Agent**
A Python-based incident investigation agent that uses an LLM to investigate application failures in Kubernetes. It collects evidence from Prometheus, Jaeger and Kubernetes before generating an incident report.

## **Why I built this**
When an application fails, an engineer usually has to switch between dashboards, distributed traces, pod status and container logs to understand what went wrong. I wanted to explore how much of that initial investigation could be handled by an AI agent without giving it permission to change infrastructure.
I used the OpenTelemetry Astronomy Shop demo as my test application because it has multiple microservices and provides a realistic environment for investigating downstream service failures.
This repository covers Stage 1 of the project: a manually triggered, read-only investigation agent.

## **How it works**
The agent is not a chatbot with a fixed set of answers. Gemini decides which investigation tool to call based on the question and the evidence collected so far. Python handles tool execution, argument validation, API communication and evidence storage.
```mermaid
flowchart TD
    A[Engineer / CLI] --> B[Python agent]
    B --> C[LLM - Gemini or Groq]
    C -->|Tool request| B
    B --> D[Read-only tool registry]
    D --> E[Prometheus API]
    D --> F[Jaeger API]
    D --> G[Kubernetes via kubectl]
    E --> H[Collected evidence]
    F --> H
    G --> H
    H -->|Evidence for next round| B
    H --> I[Local evidence.json]
    C -->|Final assessment| B
    B --> J[Incident report / diagnosis.txt]
```
For example, if checkout is failing, the agent can inspect checkout metrics and traces, discover a call to the payment service, and then investigate payment. The sequence is selected at runtime rather than hardcoded for a particular incident.

The LLM does not execute shell commands or connect directly to the cluster. It requests one of the predefined Python tools. The application validates the request before executing it and sends the resulting evidence back to the model.

## **Available tools**

| Tool | Purpose |
| --- | --- |
| `discover_services` | Discover instrumented services through Jaeger. |
| `service_metrics` | Query recent span rates grouped by status and span kind in Prometheus. |
| `recent_traces` | Inspect sampled traces, error spans and observed service dependencies. |
| `pod_status` | Check container readiness, restarts and previous termination details. |
| `log_summary` | Inspect current and previous container logs locally and return keyword counts. |

## **Tech stack**
- Python 3, standard library, curl
- Gemini API (primary provider in my lab), with Groq as a manually selectable alternative
- Kubernetes, kubectl, Docker Desktop
- OpenTelemetry Astronomy Shop, Prometheus and Jaeger
- unittest for automated tests


## **Project structure**

```text
sre-agent/
├── main.py                 # CLI entry point
├── core/
│   └── agent.py            # Investigation loop and evidence handling
├── providers/
│   ├── select.py           # Provider selection
│   ├── gemini.py           # Gemini API integration
│   └── groq.py             # Groq API integration
├── tools/
│   └── read_only.py        # Observability and Kubernetes tools
├── tests/                  # Unit tests
├── runs/                   # Local investigation output (generated)
├── GEMINI_SETUP.md
└── README.md
```

---

## **Running locally**

### **Prerequisites**

* Python 3, `curl`, and `kubectl`
* A running Kubernetes cluster with the OpenTelemetry demo deployed
* Access to Prometheus and Jaeger HTTP APIs
* A Gemini API key with available API quota

My development environment is Windows 11 with WSL Ubuntu and Docker Desktop Kubernetes. Run the following commands from a Bash shell in the repository root.

### **1. Check the cluster**

```bash
kubectl config use-context docker-desktop
kubectl get nodes
kubectl get pods -n otel-demo
kubectl get svc -n otel-demo
```

### **2. Expose the observability endpoints**

In my lab, Prometheus is available on port `19090` and Jaeger is accessed through the demo frontend proxy on port `8084`.

Example port-forward commands (run in separate terminals):

```bash
kubectl -n otel-demo port-forward svc/prometheus 19090:9090
kubectl -n otel-demo port-forward svc/frontend-proxy 8084:8080
```

> **Note:** Check the service names and ports against your deployment before running these commands. If your endpoints are already accessible, port forwarding is unnecessary.

### **3. Configure the agent**

```bash
export SRE_PROVIDER=gemini
export SRE_MODEL=gemini-3.5-flash-lite
export SRE_CONTEXT=docker-desktop
export SRE_NAMESPACE=otel-demo
export PROM_URL=http://localhost:19090
export JAEGER_URL=http://localhost:8084/jaeger/ui

read -rsp "Gemini API key: " GEMINI_API_KEY
export GEMINI_API_KEY
echo
```

The model name is the one used in my Stage 1 lab. Use a compatible model available to your API account if necessary. **Never commit API keys to the repository.**

### **4. Verify connectivity**

```bash
curl -fsS "$PROM_URL/api/v1/query?query=up"
curl -fsS "$JAEGER_URL/api/services"
kubectl --context "$SRE_CONTEXT" -n "$SRE_NAMESPACE" get pods
```

### **5. Start an investigation**

```bash
timeout 100s python3 main.py \
  "Customers are reporting checkout failures. Investigate using metrics, traces, pod status and logs. Follow downstream dependencies and cite evidence. Do not make changes." \
  --cloud
```

The `--cloud` flag explicitly authorizes sending selected demo evidence to the configured LLM provider. Review the data and provider terms before using it outside a demo environment.

To use Groq instead, set `SRE_PROVIDER=groq` and provide `GROQ_API_KEY`. Provider switching is manual; there is no automatic failover.

---

## **Example investigation**

In one of my live checkout investigations, the agent followed this sequence (terminal output shortened):

```text
[provider] gemini / gemini-3.5-flash-lite
[model] round 1
  [E1] discover_services {}: OK
[model] round 2
  [E2] service_metrics {"service": "checkout"}: OK
  [E3] recent_traces {"service": "checkout"}: OK
  [E4] pod_status {"service": "checkout"}: OK
  [E5] log_summary {"service": "checkout"}: OK
[model] round 3
  [E6] recent_traces {"service": "payment"}: OK
  [E7] recent_traces {"service": "shipping"}: OK
[model] round 4
  ...
Elapsed: 11.1s
```

The report identified checkout degradation and possible downstream payment involvement, but did not establish a confirmed root cause. That distinction matters: an error span or a historical pod restart alone is not enough to prove causation.

This run used seven tool calls and approximately 8,728 reported tokens. These are observations from one run, not performance benchmarks. `OK` indicates successful evidence collection, not that a service is healthy.

Each investigation creates a separate directory under `runs/`:

```text
runs/<run-id>/
├── evidence.json
└── diagnosis.txt
```

Evidence is saved after each tool call, so partial results can survive a failed investigation. The diagnosis file is created when a final report is accepted.

---

## **Testing**

```bash
python3 -m unittest discover -s tests -v
```

The Stage 1 baseline contains 29 mocked unit tests covering the investigation loop, tool validation, duplicate calls, evidence handling, trace summaries, and provider retry behavior. These tests do not replace live integration testing against a cluster.

---

## **Design decisions and limitations**

I kept the first version small so I could understand the complete investigation flow before adding more automation:

* Tools are restricted to an allowlist; the agent has no remediation tools.
* Investigations have a maximum of eight tool calls and seven tool-enabled rounds. A final report-only round is allowed if needed.
* API retries and timeouts are bounded. The internal time budget is checked between operations, not enforced as a strict global deadline.
* Raw container logs remain local; only bounded keyword summaries are returned by the log tool.
* The agent uses the configured `kubeconfig` permissions. Dedicated least-privilege RBAC is still needed.
* Metrics and traces are sampled or limited in scope. Missing evidence does not mean a service is healthy.
* Reports are prompted to cite evidence, but their claims are not independently verified by code.
* Repeatedly sending investigation history to the model increases token usage.

This is a working lab prototype, not a production-ready incident management system. It does not automatically receive alerts, perform remediation, or query Grafana directly.

---

## **What's next**

The next areas I want to work on are reducing investigation cost, improving evidence validation, integrating Prometheus Alertmanager for automatic incident triggers, and adding persistent incident history. Any future remediation should require explicit human approval and recovery verification.

---

## **What I learned**

The main lesson from building this project was that the LLM is only one part of an agent. The Python orchestration, tool interfaces, quality of telemetry, access controls, and failure handling are just as important as the model itself. A useful SRE agent needs to collect trustworthy evidence and acknowledge uncertainty rather than simply produce a convincing explanation.

