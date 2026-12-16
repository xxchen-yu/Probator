"""HTTP helpers that never forward credentials across origin redirects."""

from __future__ import annotations

import urllib.parse
import urllib.request

from .security import same_origin


class SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if not same_origin(req.full_url, target):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(SameOriginRedirectHandler())


def open_url(request, timeout):
    return _OPENER.open(request, timeout=timeout)
