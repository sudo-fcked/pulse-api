FROM python:3.12-slim

WORKDIR /app

# 1. Copy only requirements first so this layer is cached
COPY requirements.txt .

# 2. Install the CPU-only torch wheel in its own step (no CUDA payload)
RUN --mount=type=cache,target=/root/.cache/pip python3 - <<'PYEOF'
# Download the CPU-only torch wheel (https://download.pytorch.org/whl/cpu)
# with HTTP Range resume: pip cannot resume a stalled wheel download,
# and this CDN connection stalls mid-file.
import os, time, urllib.request
url = "https://download.pytorch.org/whl/cpu/torch-2.13.0%2Bcpu-cp312-cp312-manylinux_2_28_x86_64.whl"
path = "/tmp/torch-2.13.0+cpu-cp312-cp312-manylinux_2_28_x86_64.whl"
for attempt in range(30):
    done = os.path.getsize(path) if os.path.exists(path) else 0
    req = urllib.request.Request(url, headers={"Range": f"bytes={done}-"} if done else {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
          mode = "ab" if done and r.status == 206 else "wb"
          with open(path, mode) as f:
            while chunk := r.read(1 << 20):
              f.write(chunk)
        break
    except Exception as e:
        print(f"attempt {attempt}: {e}; resuming at {os.path.getsize(path) if os.path.exists(path) else 0} bytes", flush=True)
        time.sleep(3)
else:
    raise SystemExit("torch wheel download failed after 30 attempts")
print("wheel bytes:", os.path.getsize(path))
PYEOF
RUN --mount=type=cache,target=/root/.cache/pip pip install --timeout 120 --retries 10 /tmp/torch-2.13.0+cpu-cp312-cp312-manylinux_2_28_x86_64.whl && rm /tmp/torch-2.13.0+cpu-cp312-cp312-manylinux_2_28_x86_64.whl

# 3. Install the remaining pinned dependencies
RUN --mount=type=cache,target=/root/.cache/pip pip install --timeout 120 --retries 10 -r requirements.txt

# 4. Copy the app package and the model checkpoint
COPY src/ src/
COPY models/ models/

ENV PYTHONPATH=/app/src
ENV MODEL_PATH=/app/models/latenet.pt

EXPOSE 8000
CMD ["uvicorn", "pulse_api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
