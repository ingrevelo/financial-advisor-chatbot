"""
Shared setup for the API tests: makes `app` and `main` importable from api/,
and sets the one required variable so importing main.py does not stop.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@db:5432/app")
