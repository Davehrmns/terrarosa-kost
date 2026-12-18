import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python_backend"))
from app import application as app  # noqa: E402, F401
