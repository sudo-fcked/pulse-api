# Pulse Model & API

## Overview

Machine learning model and production serving API for the MBTA bus reliability prediction service. The mobile team POSTs a stop event to `/predict` and gets back a late probability for the saved-trips badge; `/health` is the pollable health URL.

The app is a Python package under `src/pulse_api/` (model loading, schemas, routes, API key), tests live in `tests/`, and the Project 1 checkpoint is `models/latenet.pt`. The LateNet class and feature encoder in `src/pulse_api/model.py` are copied exactly from Project 1 training code (`src/train.py`) so serving encodes a stop event the same way training did. No feature is derived from the actual arrival time: the seven request fields (route, stop, direction, scheduled time, timepoint position, point type, standard type) are all known before the bus runs, and calendar features are derived from the scheduled time inside the service.

## Run it

Build and run the container:

```bash
docker build -t pulse-api:0.1.0 .
docker run -d --rm --name pulse-api -p 8000:8000 -e PULSE_API_KEY=evidence-key pulse-api:0.1.0
curl -s http://localhost:8000/health
```

Or run it directly from the repository root:

```bash
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
PYTHONPATH=src PULSE_API_KEY=evidence-key uvicorn pulse_api.app:app --host 0.0.0.0 --port 8000 --workers 1
```

Environment variables: `MODEL_PATH` (default `models/latenet.pt`; the process fails to start, naming the file, if the checkpoint is missing), `MODEL_VERSION` (default `pulse-latenet-v1`), `PULSE_THRESHOLD` (default `0.42`, the operating point recommended in `REPORT.md`), and `PULSE_API_KEY`.

## API authentication

`POST /predict` requires the `X-API-Key` header to match `PULSE_API_KEY`, read once from the environment at import. `GET /health` stays open, with no header, so container health checks and a proxy can poll it. **If `PULSE_API_KEY` is unset, the check is off** so laptop runs and tests need no key — that is a hole anywhere outside a laptop, so always set it in deployment. The key is never baked into the image; it arrives when the container starts.

## Tests

```bash
pip install pytest
pytest -q
```

Tests run against the real checkpoint in `models/latenet.pt`, not a fake model.

## Evidence

One real prediction, the 401 and 422 provoked on purpose, and measured latency. Commands were run against the running container (`docker run -d --rm --name pulse-api -p 8000:8000 -e PULSE_API_KEY=evidence-key pulse-api:0.1.0`).

Health (open, no header):

```bash
curl -s http://localhost:8000/health
```

```json
{"status":"healthy","model_loaded":true,"model_version":"pulse-latenet-v1","loaded_at":"2026-12-13T10:24:10.977005+00:00"}
```

Prediction (200):

```bash
curl -s -X POST http://localhost:8000/predict \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: evidence-key' \
  -d '{"route_id":"111","stop_id":"110","direction_id":"Inbound","scheduled":"2026-06-16T08:10:00","time_point_order":5,"point_type":"Midpoint","standard_type":"Schedule"}'
```

```json
{"probability":0.3632,"late_probability":0.3632,"is_late":false,"threshold":0.42,"model_version":"pulse-latenet-v1","unknown_fields":[],"latency_ms":9.825}
```

Same request without the header (401):

```bash
curl -s -X POST http://localhost:8000/predict \
  -H 'Content-Type: application/json' \
  -d '{"route_id":"111","stop_id":"110","direction_id":"Inbound","scheduled":"2026-06-16T08:10:00","time_point_order":5,"point_type":"Midpoint","standard_type":"Schedule"}'
```

```json
{"detail":"Invalid or missing X-API-Key"}
```

Nonsense direction (422, refused by schema validation before any handler code runs):

```bash
curl -s -X POST http://localhost:8000/predict \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: evidence-key' \
  -d '{"route_id":"111","stop_id":"110","direction_id":"Sideways","scheduled":"2026-06-16T08:10:00","time_point_order":5,"point_type":"Midpoint","standard_type":"Schedule"}'
```

```json
{"detail":[{"type":"literal_error","loc":["body","direction_id"],"msg":"Input should be 'Inbound' or 'Outbound'","input":"Sideways","ctx":{"expected":"'Inbound' or 'Outbound'"}}]}
```

Latency (one warm-up request, then 200 sequential requests):

```bash
PULSE_API_KEY=evidence-key python scripts/measure_latency.py http://localhost:8000 200
```

```text
requests: 200
round trip median: 13.85 ms
round trip p95: 15.05 ms
service latency_ms median: 10.89 ms
```

The round trip is what a client sees; `latency_ms` is encode + forward pass alone, so the gap is HTTP. Both are well inside the 200 ms bar from Project 1.

### Task 3: reproducible stack with OpenTofu

The stack in `infra/` describes both images, the network, `var.replicas`
API containers with the `api` network alias, and the nginx proxy with
`proxy/nginx.conf` uploaded. The stack is parameterized by `env`, `image_tag`, `proxy_port`,
`replicas`, and `api_key`, and outputs the stack URL and replica names.

First plan and apply (Compose stack stopped first; both cannot share
port 8090):

```bash
cd infra
tofu init
tofu fmt
tofu validate
tofu plan -out=tfplan
tofu apply tfplan
curl -s $(tofu output -raw url)/health
```

Plan output:

```text
$ tofu plan -out=tfplan
Plan: 6 to add, 0 to change, 0 to destroy.
Saved the plan to: tfplan
```

Apply output:

```text
$ tofu apply tfplan
Apply complete! Resources: 6 added, 0 changed, 0 destroyed.
Outputs:
api_container_names = [
  "pulse-local-api-1",
  "pulse-local-api-2",
]
image = "pulse-api:0.1.0"
url = "http://localhost:8090"
{"status":"healthy","model_loaded":true,"model_version":"0.1.0","loaded_at":"2026-12-13T20:47:06.656996+00:00"}
```

Prediction through the proxy matches the Compose stack for the same row
(same image, same model):

```json
{"probability":0.3632,"late_probability":0.3632,"is_late":false,"threshold":0.42,"model_version":"0.1.0","unknown_fields":[],"latency_ms":13.286}
```

A second plan reported no changes after declaring
`memory_swap = 1024`, the value Docker fills in next to the 512 MB
memory limit; without it every plan wanted to remove the swap limit.
`tofu plan -var replicas=3 -out=tfplan-replicas` offered exactly
`Plan: 1 to add, 0 to change, 0 to destroy.` and was not applied.

Tag deploy and rollback through OpenTofu, with a 40-request health loop
running through each swap:

```bash
tofu plan -var image_tag=0.2.0 -out=tfplan-deploy
tofu apply tfplan-deploy
curl -s $(tofu output -raw url)/health
tofu plan -var image_tag=0.1.0 -out=tfplan-rollback
tofu apply tfplan-rollback
curl -s $(tofu output -raw url)/health
```

```text
Plan: 3 to add, 0 to change, 3 to destroy.
Apply complete! Resources: 3 added, 0 changed, 3 destroyed.
      9 200
     30 502
      1 504
{"status":"healthy","model_loaded":true,"model_version":"0.2.0","loaded_at":"2026-12-13T20:51:01.097063+00:00"}
Plan: 3 to add, 0 to change, 3 to destroy.
Apply complete! Resources: 3 added, 0 changed, 3 destroyed.
      8 200
     32 502
{"status":"healthy","model_loaded":true,"model_version":"0.1.0","loaded_at":"2026-12-13T20:52:01.141018+00:00"}
```

Both replicas are replaced at once, so requests fail during the swap;
see RUNBOOK.md. The proxy is not replaced: `depends_on` orders
creation, it does not force replacement.

Destroy and apply again, nothing done by hand in between:

```bash
tofu destroy
docker ps -a --filter name=pulse-local
tofu plan -out=tfplan
tofu apply tfplan
curl -s $(tofu output -raw url)/health
```

Destroy output:

```text
$ tofu destroy
Destroy complete! Resources: 6 destroyed.
$ docker ps -a --filter name=pulse-local
CONTAINER ID   IMAGE     COMMAND   CREATED   STATUS    PORTS     NAMES
```

Second apply output:

```text
$ tofu plan -out=tfplan
Plan: 6 to add, 0 to change, 0 to destroy.
Saved the plan to: tfplan
$ tofu apply tfplan
Apply complete! Resources: 6 added, 0 changed, 0 destroyed.
{"status":"healthy","model_loaded":true,"model_version":"0.1.0","loaded_at":"2026-12-13T20:53:39.168270+00:00"}
```

Images stay on the laptop (`keep_locally`); containers and network go.
State (`terraform.tfstate`), `.terraform/`, and saved plan files are
gitignored: state and plans can hold the API key in plain text.
`api_key` is a sensitive variable with the local default `devkey`;
a real key is passed with `TF_VAR_api_key` and never committed.

CI (`.github/workflows/ci.yml`) runs two jobs on every push and pull
request: `test` (flake8, pytest against the real checkpoint) and
`plan` (needs `test`; `tofu fmt -check`, init, validate, plan with a
placeholder key). Red run (deliberately broken test, plan job skipped):
https://github.com/sudo-fcked/pulse-api/actions/runs/49163919580
Green run:
https://github.com/sudo-fcked/pulse-api/actions/runs/49163618635

### Mobile copy (variables and outputs)

A second copy of the stack for the mobile team, beside the Compose
stack on 8090, with its own port and key:

```bash
cd infra
tofu fmt
tofu validate
tofu plan -var env=mobile -var proxy_port=8095
TF_VAR_api_key=mobile-key tofu apply -var env=mobile -var proxy_port=8095
tofu output url
curl -s localhost:8095/health
```

Plan: 6 to add, 0 to change, 0 to destroy. Apply complete:
6 added, 0 changed, 0 destroyed. Outputs:
`url = "http://localhost:8095"`,
`api_container_names = ["pulse-mobile-api-1", "pulse-mobile-api-2"]`.
Health returned 200 through the proxy once the replicas finished
loading the model, and a second plan with the same variables
reported "No changes. Your infrastructure matches the configuration."

### Project 1 model results (from `REPORT.md` and `mlflow_runs.csv`)

- Data: April–June 2026 MBTA records; 7,420,000 raw rows, 6,980,000 after cleaning. Late rate: train 45.7%, validation 49.2%, test 43.3%.
- Baselines (validation): majority class 50.8% accuracy / 0.5000 AUC; logistic regression 65.7% / 0.7214 AUC-ROC / 0.6840 PR-AUC.
- Model selection (MLflow `pulse-latenet`): latenet_base Val AUC 0.7380, latenet_wide 0.7410, latenet_deep 0.7365, latenet_dropout04 0.7340, latenet_lr0005 0.7370, latenet_emb32 0.7425, latenet_final (hidden 256, embedding 32) **0.7452**, the selected configuration in `configs/final.yaml`.
- Held-out test: 66.8% accuracy at 0.5, AUC-ROC 0.7385, PR-AUC 0.7020, recall 68.2%, precision 64.5%. At the recommended 0.42 threshold: recall 78.4%, precision 62.1%.
- Calibration tracks within 2.5 percentage points by hour (06:00–22:00); top-5 predicted-late routes match the actual top 5 (Pearson r = 0.89).
- Reproduction: `dvc pull && python src/train.py --config configs/final.yaml` (training dependencies in `requirements-train.txt`).
# pulse-api
