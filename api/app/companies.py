"""
The companies the assistant has indexed, for GET /companies (API-15).

The indexing job writes `companies.json` (scripts/index_documents.py). The API
reads it once at startup, so restart the API after indexing new reports.

Owner: API role.
"""

import logging
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from app.schemas import Company

logger = logging.getLogger(__name__)

_COMPANIES = TypeAdapter(list[Company])


def load_companies(path: Path) -> list[Company]:
    """The entries of `path`, or an empty list and a warning if it cannot be used."""
    try:
        return _COMPANIES.validate_json(path.read_bytes())
    except (OSError, ValidationError) as error:
        logger.warning("No company list: cannot read %s (%s)", path, error)
        return []
