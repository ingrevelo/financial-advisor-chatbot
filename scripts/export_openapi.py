"""
Write the API's OpenAPI spec to docs/openapi.json.

The spec is generated from the Pydantic models in api/app/schemas.py, so the
file never drifts from the code. Run it after changing the contract and commit
the result; api/tests/test_contract.py fails while the file is out of date.

    pip install -r api/requirements.txt
    python scripts/export_openapi.py

Owner: API role.
"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "openapi.json"


def build_spec() -> dict:
    """The spec as the running API serves it at /openapi.json."""
    # Only the routes and models matter here, not a real database.
    os.environ.setdefault("DATABASE_URL", "postgresql://unused")
    sys.path.insert(0, str(ROOT / "api"))
    from main import app

    return app.openapi()


def render(spec: dict) -> str:
    return json.dumps(spec, indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    OUTPUT.write_text(render(build_spec()), encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)}")
