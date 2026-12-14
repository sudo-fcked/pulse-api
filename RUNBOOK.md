# Pulse API Runbook

## The shape of the system

Two replicas of the Task 1 image (`pulse-api:${IMAGE_TAG:-0.1.0}`) behind
an nginx proxy. Replicas `expose` 8000 on the private Compose network
only; the proxy is the one published port (`${PROXY_PORT:-8090}` -> 80).
Each replica: `restart: always`, a `/health` healthcheck, a memory
limit. nginx re-resolves the `api` service name through Docker DNS
(127.0.0.11, 1s validity) and retries the other replica on error,
timeout, 502, 503, and 504, up to 3 tries.

- 2x API replicas (`pulse-api-api-1`, `pulse-api-api-2`) running FastAPI on internal port 8000.
- Nginx reverse proxy load-balancing requests on external port 8090.
- OpenTofu: `tofu init && tofu apply -auto-approve` to deploy,
  `tofu destroy -auto-approve` to tear down.

Proof (`docker compose config`, api service):

```text
services:
  api:
    deploy:
      replicas: 2
      resources:
        limits:
          cpus: 0.5
          memory: "536870912"
    restart: always
    environment:
      ENABLE_CRASH_ENDPOINT: "0"
      MODEL_VERSION: 0.1.0
      PULSE_API_KEY: laptop-dev-key
    image: pulse-api:0.1.0
    networks:
      default: null
    build:
      context: /home/swolfkil/Projects/Tripleten-Projects/pulse-api
      dockerfile: Dockerfile
    expose:
      - "8000"
```

## How to tell if it is up

```bash
docker compose ps
curl -s localhost:8090/health
```

Healthy looks like: two `api` containers `(healthy)`, one proxy, and
`/health` returning `model_loaded:true` with `model_version` matching
the running tag. Eight predictions through the proxy, status codes only,
then the per-replica log counts:

```text
{"status":"healthy","model_loaded":true,"model_version":"0.1.0","loaded_at":"2026-12-13T19:51:01.780353+00:00"}
200
200
200
200
200
200
200
200
      4 api-1
      4 api-2
```

Eight 200s, split exactly half and half. Both replicas serve.

## What you measured

A few milliseconds alone, a fraction of a second at twenty concurrent,
throughput leveling off at two single-threaded workers. Exact figures
are in the burst drill output under "What to do when latency is bad":
14.10 ms median alone, 327.09 ms median at twenty concurrent, and
throughput flat-to-down. Nothing failed; requests waited.

## What to do when a replica died

Prediction: with `restart: always`, a replica whose process dies comes
back on its own, and the proxy keeps answering from the other one.

Crash vs kill: a restart policy covers a process exiting with an error
code. It does not cover `docker kill` / `docker stop` — Docker records
those as decisions you made, and no restart policy overrides a
decision. A killed replica stays down until you recreate it:

```bash
docker compose up -d api
```

Drill 1, kill version. `docker kill pulse-api-api-1`, then six health
checks through the proxy:

```text
pulse-api-api-1
200
200
200
200
200
200
NAME                IMAGE               SERVICE   STATUS
pulse-api-api-2     pulse-api:0.1.0     api       Up About a minute (healthy)
pulse-api-proxy-1   nginx:1.27-alpine   proxy     Up 23 minutes
```

Proxy kept answering from the survivor; api-1 stayed down until
`docker compose up -d api` recreated it.

Drill 1, crash version. API brought up with
`ENABLE_CRASH_ENDPOINT=1`, crash route called on api-1 directly with
`docker exec`, then twelve health checks through the proxy half a
second apart:

```text
200
504
200
200
200
200
200
200
200
200
200
200
NAME                IMAGE               SERVICE   STATUS
pulse-api-api-1     pulse-api:0.1.0     api       Up 6 seconds (health: starting)
pulse-api-api-2     pulse-api:0.1.0     api       Up About a minute (healthy)
pulse-api-proxy-1   nginx:1.27-alpine   proxy     Up 25 minutes
RestartCount=1
```

The crashed replica came back on its own (RestartCount=1, uptime
reset). Eleven of twelve requests were 200; one 504 landed in the
restart window because nginx was not yet retrying on 504. That was
fixed by adding `http_504` to `proxy_next_upstream`.

Turn the crash route back off and prove it:

```bash
docker compose up -d api
docker compose exec api env | grep ENABLE_CRASH_ENDPOINT
```

```text
ENABLE_CRASH_ENDPOINT=0
```

## What to do when latency is bad

Prediction: two replicas, one worker each, means at most two
predictions compute at once. Extra requests wait in line, latency
rises with concurrency, nothing fails.

```bash
python3 scripts/burst.py
```

Drill 2 output, 200 prediction requests through the proxy each run:

```text
concurrency=1 requests=200 success=200/200 median_ms=14.10 p95_ms=14.91 throughput_rps=69.76
concurrency=20 requests=200 success=200/200 median_ms=327.09 p95_ms=473.22 throughput_rps=58.86
```

Success 200/200 at both concurrency 1 and 20. Median latency rose
from 14.10 ms to 327.09 ms, p95 from 14.91 ms to 473.22 ms, and
throughput went from 69.76 to 58.86 requests per second — flat to
down. The ceiling is compute: two single-threaded workers. The lever
is more replicas (`docker compose up -d --scale api=4`), not a bigger
timeout.

## How to roll out a new version

Prediction: only the tag changes. Compose replaces the replicas, the
proxy keeps sending to whichever is up, and `/health` reports the new
tag because `MODEL_VERSION` follows `IMAGE_TAG`.

```bash
docker tag pulse-api:0.1.0 pulse-api:0.2.0
IMAGE_TAG=0.2.0 docker compose up -d --no-build api
curl -s localhost:8090/health
```

Drill 3 output, with a 40-request health loop running through the
deploy and the rollback:

```text
{"status":"healthy","model_loaded":true,"model_version":"0.2.0","loaded_at":"2026-12-13T20:21:49.200016+00:00"}
     12 200
     27 502
      1 504
```

Measured honestly: the badge does vanish briefly during a deploy done
this way. Compose recreates both replicas at the same time, so for
about eight seconds no replica is up and nginx has nowhere to retry
to. Before shortening the resolver validity to 1s and adding 504 to
the retry list it was worse (6 of 40 requests 200, 34 502); after,
12 of 40 were 200. The production fix is rolling replacement — one
replica at a time, wait for healthy, then the next — which Compose
does not do natively.

The same deploy through OpenTofu (`infra/`):

```bash
cd infra
tofu plan -var image_tag=0.2.0 -out=tfplan-deploy
tofu apply tfplan-deploy
curl -s $(tofu output -raw url)/health
```

Measured 2026-12-13 with a 40-request health loop through the swap:
9 requests 200, 30 502, 1 504, then `/health` reported 0.2.0. The
Docker provider destroys both replicas before creating their
replacements, so for several seconds there is no healthy replica
behind the proxy and requests fail. That is worse than the Compose
gap above, not better: a rollback promise has to say which tool it
means. The proxy itself is not replaced; `depends_on` orders
creation, it does not force replacement. Plans are saved with `-out`
and applied from the saved plan so apply runs exactly what was
reviewed.

## How to roll back

Rollback is the deploy command with the previous tag — the machinery
does not know or care which direction the tag moved:

```bash
IMAGE_TAG=0.1.0 docker compose up -d --no-build api
curl -s localhost:8090/health
```

```text
{"status":"healthy","model_loaded":true,"model_version":"0.1.0","loaded_at":"2026-12-13T20:22:13.141198+00:00"}
```

`/health` back at 0.1.0. The same both-replicas-at-once gap applies
during rollback; see the status codes in the rollout section.

Through OpenTofu a rollback is the previous description applied again;
there is no separate rollback command:

```bash
cd infra
tofu plan -var image_tag=0.1.0 -out=tfplan-rollback
tofu apply tfplan-rollback
curl -s $(tofu output -raw url)/health
```

Measured 2026-12-13: 8 of 40 loop requests 200, 32 502 during the
swap, then `/health` reported 0.1.0. Same replacement gap as the
deploy; traffic is not preserved through either direction.

## How to turn it off

```bash
docker compose down
docker compose ps
```

`docker compose down` stops and removes both replicas and the proxy;
`docker compose ps` then shows nothing running. The image stays on
the laptop, so `docker compose up -d` brings the stack back.
