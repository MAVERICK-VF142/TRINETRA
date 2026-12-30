"""Client for the MediaMTX control API (v3)."""

import httpx

from godseye.core.config import get_settings


class MediaUnavailable(Exception):
    """The media server cannot be reached or refuses our credentials."""


class MediaRejected(Exception):
    """The media server refused one particular request."""


class MediaServer:
    def __init__(self) -> None:
        s = get_settings()
        self._http = httpx.Client(
            base_url=f"{s.media_api_url}/v3",
            auth=("backend", s.media_api_password.get_secret_value()),
            timeout=5,
            trust_env=False,
        )

    def _call(self, method: str, url: str, **kwargs) -> dict:
        try:
            response = self._http.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise MediaUnavailable(type(exc).__name__) from exc
        if response.status_code in (401, 403) or response.status_code >= 500:
            raise MediaUnavailable(f"HTTP {response.status_code}")
        if response.status_code >= 400:
            # The body is left out: it can quote the settings, which hold credentials.
            raise MediaRejected(f"HTTP {response.status_code}")
        return response.json() if response.content else {}

    def _list(self, url: str) -> list[dict]:
        items, page = [], 0
        while True:
            data = self._call("GET", url, params={"itemsPerPage": 500, "page": page})
            items += data["items"]
            page += 1
            if page >= data["pageCount"]:
                return items

    def configured(self) -> set[str]:
        return {p["name"] for p in self._list("/config/paths/list")}

    def paths(self) -> dict[str, dict]:
        return {p["name"]: p for p in self._list("/paths/list")}

    def apply(self, name: str, config: dict, exists: bool) -> None:
        verb = "replace" if exists else "add"
        self._call("POST", f"/config/paths/{verb}/{name}", json=config)

    def remove(self, name: str) -> None:
        self._call("DELETE", f"/config/paths/delete/{name}")

    def viewers(self) -> dict[str, str]:
        """Connected viewer session ids and their protocol."""
        return {
            item["id"]: kind
            for kind in ("webrtc", "hls")
            for item in self._list(f"/{kind}sessions/list")
        }

    def kick(self, protocol: str, session_id: str) -> None:
        self._call("POST", f"/{protocol}sessions/kick/{session_id}")
