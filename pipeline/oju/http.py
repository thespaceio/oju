"""HTTP fetching with timeouts, size limits and an honest record of what failed."""
from __future__ import annotations

import gzip
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone

USER_AGENT = "Oju/1.0 (+https://github.com/thespaceio/oju; public situational map of Nigeria)"
MAX_BYTES = 12 * 1024 * 1024


class FetchError(Exception):
    pass


def fetch(url: str, *, headers: dict | None = None, timeout: float = 30.0, data: bytes | None = None,
          retries: int = 1, max_bytes: int = MAX_BYTES) -> bytes:
    if not url.startswith("https://"):
        raise FetchError("only https URLs are fetched")
    hdrs = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate", "Accept": "*/*"}
    hdrs.update(headers or {})
    last: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers=hdrs, data=data)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read(max_bytes + 1)
                if len(body) > max_bytes:
                    raise FetchError(f"response larger than {max_bytes} bytes")
                enc = (resp.headers.get("Content-Encoding") or "").lower()
                if enc == "gzip" or body[:2] == b"\x1f\x8b":
                    body = gzip.decompress(body)
                elif enc == "deflate":
                    body = zlib.decompress(body)
                return body
        except urllib.error.HTTPError as e:
            last = FetchError(f"HTTP {e.code}")
            if e.code in (400, 401, 403, 404):
                break
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = FetchError(str(getattr(e, "reason", e)))
        if attempt < retries:
            time.sleep(2 * (attempt + 1))
    raise last or FetchError("unknown error")


@dataclass
class SourceStatus:
    id: str
    name: str
    url: str
    status: str = "skipped"  # ok | error | skipped
    count: int = 0
    note: str = ""
    fetched_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))

    def ok(self, count: int, note: str = "") -> "SourceStatus":
        self.status, self.count, self.note = "ok", count, note
        return self

    def error(self, note: str) -> "SourceStatus":
        self.status, self.note = "error", note[:200]
        return self

    def skip(self, note: str) -> "SourceStatus":
        self.status, self.note = "skipped", note
        return self

    def to_dict(self) -> dict:
        return dict(self.__dict__)
