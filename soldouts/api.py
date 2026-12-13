"""Thin clients for the data behind today's list. No decisions in here: see soldouts/today.py.

SandboxClient talks to the sandbox API (key from the SANDBOX_KEY env var, never from the repo),
pages through lists, keeps under the 10 req/s limit and caches reads for a few minutes so a page
load doesn't make dozens of calls. OfflineClient serves the same shapes from JSON fixtures.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_URL = "https://desk-production-6adc.up.railway.app/api/sandbox/v1"
MARK_CODES = ("no_call", "call_first", "small_raise_only", "closed", "other")


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(f"{status}: {message}")
        self.status = status


def mark_payload(mark, reason, marked_by):
    """Validated body for PUT /merchants/{id}/mark."""
    mark = (mark or "").strip()
    reason = " ".join((reason or "").split())
    marked_by = (marked_by or "").strip().upper()
    if mark not in MARK_CODES:
        raise ValueError(f"mark must be one of {', '.join(MARK_CODES)}")
    if not reason:
        raise ValueError("say why in the reason")
    if not marked_by:
        raise ValueError("rep id is required")
    return {"mark": mark, "reason": reason[:500], "marked_by": marked_by[:16]}


def load_key(env_file=None):
    key = os.environ.get("SANDBOX_KEY")
    if key:
        return key.strip()
    for path in [env_file] if env_file else [Path.cwd().parent / ".env", Path.cwd() / ".env"]:
        if path and Path(path).exists():
            for line in Path(path).read_text(encoding="utf-8").splitlines():
                if line.startswith("SANDBOX_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


class SandboxClient:
    def __init__(self, key, base_url=BASE_URL, ttl=300, opener=None, max_per_sec=8):
        if not key:
            raise ValueError("SANDBOX_KEY is not set")
        self._key = key
        self.base_url = base_url.rstrip("/")
        self.ttl = ttl
        self._open = opener or urllib.request.urlopen
        self._cache = {}
        self._lock = threading.Lock()
        self._gap = 1.0 / max_per_sec
        self._last = 0.0

    # --- transport -------------------------------------------------------
    def _request(self, method, path, params=None, body=None):
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self._key}", "Accept": "application/json",
            **({"Content-Type": "application/json"} if data is not None else {})})
        for attempt in range(4):
            with self._lock:
                wait = self._last + self._gap - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                self._last = time.monotonic()
            try:
                with self._open(req, timeout=20) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 3:
                    time.sleep(1.0)
                    continue
                try:
                    msg = json.loads(e.read() or b"{}").get("error") or e.reason
                except ValueError:
                    msg = e.reason
                raise ApiError(e.code, msg) from None

    def _get(self, path, params=None, fresh=False):
        key = (path, tuple(sorted((params or {}).items())))
        hit = self._cache.get(key)
        if hit and not fresh and time.monotonic() - hit[0] < self.ttl:
            return hit[1]
        val = self._request("GET", path, params)
        self._cache[key] = (time.monotonic(), val)
        return val

    def _get_all(self, path, params=None):
        params, rows, cursor = dict(params or {}), [], None
        params["limit"] = 1000
        while True:
            page = self._get(path, {**params, **({"cursor": cursor} if cursor else {})})
            rows.extend(page.get("data", []))
            cursor = page.get("next_cursor")
            if not cursor:
                return rows

    def clear_cache(self, path_prefix=""):
        for k in [k for k in self._cache if k[0].startswith(path_prefix)]:
            del self._cache[k]

    # --- reads -----------------------------------------------------------
    def today(self):
        """{"date", "team_time", "data": [...]} with every page joined."""
        first = self._get("/soldouts/today", {"limit": 1000})
        rows, cursor = list(first.get("data", [])), first.get("next_cursor")
        while cursor:
            page = self._get("/soldouts/today", {"limit": 1000, "cursor": cursor})
            rows.extend(page.get("data", []))
            cursor = page.get("next_cursor")
        return {**first, "data": rows}

    def schedules(self, merchant_id):
        return self._get_all("/automation/schedules", {"merchant_id": merchant_id})

    def merchant_months(self, merchant_id):
        return self._get_all("/merchant-months", {"merchant_id": merchant_id})

    def marks(self):
        """{merchant_id: mark row} for every mark made with this key."""
        page = self._get("/marks", fresh=True)  # one call; always current so other devices' marks show
        rows = page.get("data", []) if isinstance(page, dict) else page
        return {r.get("merchant_id"): r for r in rows if r.get("merchant_id")}

    # --- writes ----------------------------------------------------------
    def put_mark(self, merchant_id, mark, reason, marked_by):
        body = mark_payload(mark, reason, marked_by)
        out = self._request("PUT", f"/merchants/{urllib.parse.quote(merchant_id)}/mark", body=body)
        self.clear_cache("/marks")
        self.clear_cache(f"/merchants/{merchant_id}")
        return out

    def delete_mark(self, merchant_id, reason="test write"):
        out = self._request("DELETE", f"/merchants/{urllib.parse.quote(merchant_id)}/mark", body={"reason": reason})
        self.clear_cache("/marks")
        return out


class OfflineClient:
    """Same interface, served from tests/fixtures. Marks are kept in memory."""

    def __init__(self, fixtures_dir):
        d = Path(fixtures_dir)
        self._today = json.loads((d / "today.json").read_text(encoding="utf-8"))
        self._schedules = json.loads((d / "schedules.json").read_text(encoding="utf-8"))
        self._months = json.loads((d / "merchant_months.json").read_text(encoding="utf-8"))
        self._marks = {}

    def today(self):
        return self._today

    def schedules(self, merchant_id):
        return self._schedules.get(merchant_id, [])

    def merchant_months(self, merchant_id):
        return self._months.get(merchant_id, [])

    def marks(self):
        return dict(self._marks)

    def put_mark(self, merchant_id, mark, reason, marked_by):
        body = mark_payload(mark, reason, marked_by)
        row = {"merchant_id": merchant_id, **body, "marked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        self._marks[merchant_id] = row
        return row

    def delete_mark(self, merchant_id, reason="test write"):
        self._marks.pop(merchant_id, None)
        return {}
