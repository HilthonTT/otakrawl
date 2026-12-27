"""The Swagger UI page.

FastAPI's own page loads an unpinned script and starts it inline, which needs a Content-Security-Policy
that allows any inline script. Here the files are pinned by version and hash, and the policy allows
only them and the one inline script below.
"""

from __future__ import annotations

import base64
import hashlib

_CDN = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.36.0/"
_CSS_HASH = "sha384-z/AtSaOHGn5MJ5auAHXUypohywlIWLBZo1jeGmhdpVIbCnFhxAH92cwdV41oyINc"
_JS_HASH = "sha384-fUpRgC19yPykTqzdrUbdAg8NTiu16NEKf9U12J+IJWCg8/1mEI8f2+PEIz60Wyd+"

_START = 'SwaggerUIBundle({url: "/openapi.json", dom_id: "#swagger-ui", deepLinking: true});'
_START_HASH = base64.b64encode(hashlib.sha256(_START.encode()).digest()).decode()

PAGE = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>otakrawl API</title>
<link rel="stylesheet" href="{_CDN}swagger-ui.css" integrity="{_CSS_HASH}" crossorigin="anonymous">
</head>
<body>
<div id="swagger-ui"></div>
<script src="{_CDN}swagger-ui-bundle.js" integrity="{_JS_HASH}" crossorigin="anonymous"></script>
<script>{_START}</script>
</body>
</html>
"""

#: Swagger UI sets inline styles, so those are allowed; other scripts are not.
CONTENT_SECURITY_POLICY = (
    f"default-src 'none'; script-src {_CDN} 'sha256-{_START_HASH}'; style-src {_CDN} 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
