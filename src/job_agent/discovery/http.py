"""HTTP abstraction for discovery adapters.

Adapters accept this protocol so tests can inject synthetic payloads without
network access. The default client uses only the Python standard library.
"""

from __future__ import annotations

from typing import Any, Protocol
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class DiscoveryHttpError(RuntimeError):
    pass


class DiscoveryNotFoundError(DiscoveryHttpError):
    pass


class HttpClient(Protocol):
    def get_json(self, url: str, *, headers: dict[str, str] | None = None, timeout: float = 20.0) -> Any: ...
    def get_text(self, url: str, *, headers: dict[str, str] | None = None, timeout: float = 20.0) -> str: ...
    def post_json(self, url: str, body: Any, *, headers: dict[str, str] | None = None, timeout: float = 20.0) -> Any: ...


class UrllibHttpClient:
    def __init__(self, user_agent: str = "job-agent/0.1 (+local QA)"):
        self.user_agent = user_agent

    def _request(self, url: str, *, method: str = "GET", body: Any = None, headers: dict[str, str] | None = None, timeout: float = 20.0) -> str:
        data = None
        request_headers = {"User-Agent": self.user_agent, "Accept": "application/json,text/html"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        request_headers.update(headers or {})
        request = Request(url, data=data, headers=request_headers, method=method)
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            if exc.code == 404:
                raise DiscoveryNotFoundError(f"404 {url}") from exc
            raise DiscoveryHttpError(f"HTTP {exc.code} {url}") from exc
        except URLError as exc:
            raise DiscoveryHttpError(f"network error {url}: {exc.reason}") from exc

    def get_json(self, url: str, *, headers: dict[str, str] | None = None, timeout: float = 20.0) -> Any:
        raw = self._request(url, headers=headers, timeout=timeout)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DiscoveryHttpError(f"non-JSON response from {url}") from exc

    def get_text(self, url: str, *, headers: dict[str, str] | None = None, timeout: float = 20.0) -> str:
        return self._request(url, headers=headers, timeout=timeout)

    def post_json(self, url: str, body: Any, *, headers: dict[str, str] | None = None, timeout: float = 20.0) -> Any:
        raw = self._request(url, method="POST", body=body, headers=headers, timeout=timeout)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DiscoveryHttpError(f"non-JSON response from {url}") from exc
