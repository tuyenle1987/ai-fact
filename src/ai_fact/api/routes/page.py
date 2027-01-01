"""The page at / and /index.html: the built web/ app, one self-contained file, else a note to build it."""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from ai_fact import paths
from ai_fact.api.routing import CompatRoute

router = APIRouter(route_class=CompatRoute, include_in_schema=False)

NOT_BUILT = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>ai-fact</title></head>
<body>
<p>The ai-fact page isn't built yet. Build it with <code>npm ci &amp;&amp; npm run build</code> in <code>web/</code>,
then restart <code>ai-fact serve</code>.</p>
</body>
</html>
"""


@router.get("/", response_class=HTMLResponse)
@router.get("/index.html", response_class=HTMLResponse)
def index() -> HTMLResponse:
    # read on every request and sent without cache validators, as before: a rebuilt page shows on reload
    page = paths.index_html()
    return HTMLResponse(page.read_text() if page.is_file() else NOT_BUILT)
