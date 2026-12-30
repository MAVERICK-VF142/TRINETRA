import base64
import hashlib
import re
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.staticfiles import StaticFiles

from godseye.core.config import get_settings

_INLINE = re.compile(rb"<script(?![^>]*\ssrc=)[^>]*>(.*?)</script>", re.S)


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


class Dashboard(StaticFiles):
    """Serves the built dashboard. Each page may run only the scripts it was built with."""

    def __init__(self, directory: str):
        super().__init__(directory=directory, html=True)
        s = get_settings()
        media = f"{_origin(s.webrtc_public_url)} {_origin(s.hls_public_url)}"
        self._policy = (
            "default-src 'none'; script-src 'self'{hashes}; style-src 'self' 'unsafe-inline'; "
            f"font-src 'self'; img-src 'self' data:; connect-src 'self' {media}; "
            "media-src 'self' blob:; worker-src blob:; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'none'"
        )
        self._cache: dict[str, str] = {}

    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        if str(full_path).endswith(".html"):
            response.headers["Content-Security-Policy"] = self._csp(str(full_path))
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def _csp(self, path: str) -> str:
        key = f"{path}:{Path(path).stat().st_mtime_ns}"
        if key not in self._cache:
            digests = (hashlib.sha256(s).digest() for s in _INLINE.findall(Path(path).read_bytes()))
            hashes = "".join(f" 'sha256-{base64.b64encode(d).decode()}'" for d in digests)
            self._cache[key] = self._policy.format(hashes=hashes)
        return self._cache[key]
