import os
from pathlib import Path

# Set the environment before the app is imported: auth off for most
# tests, checkpoint path pointing at the real Project 1 model file.
os.environ.pop("PULSE_API_KEY", None)
os.environ.setdefault(
    "MODEL_PATH",
    str(Path(__file__).resolve().parent.parent / "models" / "latenet.pt"),
)
