"""
GET /documents/{file_name}: the annual report PDF that a source points to.

The UI links the File column of the sources table here, with `#page=N`, so a
reader can check a figure on the page it came from. The PDFs are public SEC
filings, so the route needs no token: a link opens in a new tab, which carries
no Authorization header.

Only names like NASDAQ_AAPL_2022.pdf are served, and only from DOCUMENTS_DIR.
The name is checked against a pattern, so no other file in that folder can be
read and a path cannot leave it.

Owner: API role.
"""

import re
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, Response

from app.errors import error_response
from app.schemas import CHAT_RESPONSES
from app.settings import get_settings

router = APIRouter()

# NASDAQ_<ticker>_<year>.pdf, as the source files are named in the index.
REPORT_NAME = re.compile(r"NASDAQ_[A-Z0-9][A-Z0-9.\-]{0,11}_(?:19|20)\d{2}\.pdf")


@router.get(
    "/documents/{file_name}",
    response_class=FileResponse,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "The report, to show in the browser."},
        # Declared so the spec shows the API's error body, not FastAPI's default 422.
        404: CHAT_RESPONSES[422] | {"description": "No such report. Code `invalid_request`."},
        422: CHAT_RESPONSES[422],
    },
    summary="Open an annual report PDF",
)
async def document(file_name: str) -> Response:
    """The PDF of one annual report. Add `#page=N` to the URL to open it on that page."""
    not_found = error_response(
        "invalid_request", f"There is no report named {file_name}.", status=404
    )
    if not REPORT_NAME.fullmatch(file_name):
        return not_found
    path = Path(get_settings().documents_dir) / file_name
    if not path.is_file():
        return not_found
    return FileResponse(
        path, media_type="application/pdf", filename=file_name, content_disposition_type="inline"
    )
