from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import Field

from web.reports import catalogue

from ..auth import Viewer
from ..deps import Body, Guid, Read

router = APIRouter(prefix="/reports")

# For the frame that shows a report. Styles are inside the page; scripts never run, even if
# the page is opened on its own. The app needs same-origin access to print the frame.
PAGE_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'self'; sandbox allow-same-origin allow-modals",
    "X-Frame-Options": "SAMEORIGIN",
}


class Run(Body):
    options: dict = Field(default_factory=dict)  # web.reports checks these against the catalogue.


@router.get("")
async def list_reports(user: Viewer, read: Read):
    year_start = (await read("book.settings"))["fiscal_year_start"]
    return {"items": catalogue(fiscal_year_start=year_start), "next_cursor": None}


@router.post("/{report}/run")
async def run(user: Viewer, request: Request, report: str, body: Run):
    """A POST only because a list of accounts can be too long for an address."""
    id = await request.app.state.reports.run(user.email, report, body.options)
    return {"id": id, "url": f"/api/v1/reports/pages/{id}"}


@router.get("/pages/{id}")
async def page(user: Viewer, request: Request, id: Guid):
    html = request.app.state.reports.page(user.email, id)
    return Response(html, media_type="text/html; charset=utf-8", headers=PAGE_HEADERS)
