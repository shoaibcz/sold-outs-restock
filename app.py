"""Today's sold-outs for reps, on a phone. Stdlib only.

    python app.py              # live sandbox API (SANDBOX_KEY env var or ../.env)
    python app.py --offline    # fixtures in tests/fixtures, no key or network
Then open http://localhost:8000 (on a phone: http://<this machine's IP>:8000 with --host 0.0.0.0).

The page is a small single-page app in web/ (index.html, app.css, app.js). This file is the server:
it builds today's cards (money maths in soldouts/money.py, quotes from results/flags.json) and serves
them as JSON, and it writes call results to the sandbox. Keys never reach the page.
"""
import argparse
import json
import re
import sys
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from soldouts.api import ApiError, OfflineClient, SandboxClient, load_key
from soldouts.today import build_cards

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
FIXTURES = ROOT / "tests" / "fixtures"
FLAGS_FILE = ROOT / "results" / "flags.json"
STATE_DIR = ROOT / "results"
FOOTER = "Numbers: soldouts/money.py. Quotes: LLM, verified word-for-word against source."

GROUP = {"call": "Call", "check_capacity": "Small raise", "skip": "Skip", "do_not_contact": "Don't contact"}
FLAG_LABEL = {"capacity_limit": "Can't take many more", "happy_to_raise": "Happy to raise",
              "self_serves": "Raises it themselves", "prefers_no_call": "Prefers no call",
              "service_problems": "Service problems", "rep_said_leave": "Rep said leave"}
MARK_LABEL = {"no_call": "Don't contact", "call_first": "Call first", "small_raise_only": "Small raise only",
              "closed": "Closed", "other": "Other"}
NOTE_KINDS = ("Can take more", "Quality problem", "Don't contact", "Something else")
OUTCOMES = {"said_no": "Said no", "no_answer": "No answer"}
STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/app.js": ("app.js", "application/javascript; charset=utf-8")}


class Refused(Exception):
    """A request we won't act on; the message is safe to show a rep."""


class Flags:
    """results/flags.json, re-read when it changes. Missing or broken file -> no flags."""

    def __init__(self, path):
        self.path, self._mtime, self._data = Path(path), None, {}

    def get(self):
        try:
            m = self.path.stat().st_mtime
        except OSError:
            return {}
        if m != self._mtime:
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._data = {}
            self._mtime = m
        return self._data


class JsonFile:
    """A small JSON file for things the sandbox has no place for (rep notes, Yes/No on quotes)."""

    def __init__(self, path):
        self.path, self.lock = Path(path), threading.Lock()

    def read(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def update(self, fn):
        with self.lock:
            data = self.read()
            fn(data)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)


def load_cards(client, flags):
    today = client.today()
    ids = sorted({r["merchant_id"] for r in today.get("data", []) if r.get("merchant_id")})
    schedules = {m: client.schedules(m) for m in ids}
    months = {m: client.merchant_months(m) for m in ids}
    return today, build_cards(today, schedules, months, flags, client.marks())


def mark_status(m):
    """What a rep sees for a saved mark: the outcome words, or the code for marks made elsewhere."""
    if not m:
        return None
    reason = (m.get("reason") or "").strip()
    if m.get("mark") == "no_call":
        return "Don't contact"
    if reason.startswith("Raised the cap"):
        return "Agreed"
    if reason in OUTCOMES.values():
        return reason
    return MARK_LABEL.get(m.get("mark"), m.get("mark"))


def agreed_cap(m):
    hit = re.match(r"Raised the cap to (\d+)", (m or {}).get("reason") or "")
    return int(hit.group(1)) if hit else None


def flag_json(f, answers, mid):
    return {"label": FLAG_LABEL.get(f.get("flag"), str(f.get("flag") or "").replace("_", " ").capitalize()),
            "quote": f.get("quote") or "", "source": f.get("source") or "", "date": f.get("date") or "",
            "why": f.get("why") or "", "answer": answers.get(f"{mid}|{f.get('quote')}")}


def card_json(c, answers, notes):
    m, mid = c.get("mark"), c["merchant_id"]
    flags = sorted(c["flags"], key=lambda f: f.get("date") or "", reverse=True)
    return {
        "id": mid, "name": c["merchant"], "deal": c["deal"], "city": c["city"], "category": c["category"],
        "rep_id": c["rep_id"], "rep": c["rep"], "group": GROUP.get(c["action"], c["action_label"]), "action": c["action"],
        "value": c["net_gbp"], "low": c["net_low"], "high": c["net_high"], "cap": c["cap"], "time": c["sold_out_time"],
        "advice": c["why"], "auto_replenish": c["auto_replenish"], "refund_share": c["refund_share"],
        "size": c["band"], "notes_read": c["notes_read"],
        "flags": [flag_json(f, answers, mid) for f in flags],
        "notes": notes.get(mid, []),
        "logged": bool(m), "status": mark_status(m), "agreed_cap": agreed_cap(m),
        "mark": ({"mark": m.get("mark"), "reason": m.get("reason"), "by": m.get("marked_by"),
                  "at": m.get("marked_at") or m.get("updated_at") or m.get("created_at")} if m else None),
    }


class App:
    def __init__(self, client, flags_path=FLAGS_FILE, state_dir=STATE_DIR):
        self.client, self.flags = client, Flags(flags_path)
        self.lock = threading.Lock()
        self.answers = JsonFile(Path(state_dir) / "flag_answers.json")
        self.notes = JsonFile(Path(state_dir) / "rep_notes.json")

    # --- reads ---------------------------------------------------------------
    def _cards(self):
        with self.lock:
            return load_cards(self.client, self.flags.get())

    def cards(self):
        today, cards = self._cards()
        answers, notes = self.answers.read(), self.notes.read()
        reps = {}
        for c in cards:
            if c["rep_id"]:
                reps[c["rep_id"]] = c["rep"]
        return {"date": today.get("date", ""), "team_time": today.get("team_time", ""), "footer": FOOTER,
                "reps": [{"id": k, "name": v} for k, v in sorted(reps.items(), key=lambda kv: kv[1] or "")],
                "cards": [card_json(c, answers, notes) for c in cards], "kinds": list(NOTE_KINDS)}

    def _card(self, mid):
        for c in self._cards()[1]:
            if c["merchant_id"] == mid:
                return c
        raise Refused("That merchant is not on today's list.")

    # --- writes --------------------------------------------------------------
    def mark(self, body):
        mid, rep, outcome = _s(body.get("merchant_id")), _s(body.get("rep")), _s(body.get("outcome"))
        card = self._card(mid)
        by = rep or card["rep_id"]
        if outcome == "raised":
            cap = body.get("cap")
            if not isinstance(cap, int) or isinstance(cap, bool) or cap < int(card["cap"] or 0) or cap > 100000:
                raise Refused("The new cap can't be lower than the current cap.")
            code, reason = "other", f"Raised the cap to {cap}"
        elif outcome in OUTCOMES:
            code, reason = "other", OUTCOMES[outcome]
        elif outcome == "dont_contact":
            code, reason = "no_call", "Don't contact this merchant"
        else:
            raise Refused("Unknown outcome.")
        self._put(mid, code, reason, by)
        return {"ok": True}

    def unmark(self, body):
        mid = _s(body.get("merchant_id"))
        if not mid:
            raise Refused("Merchant id missing.")
        try:
            self.client.delete_mark(mid, "undo in rep tool")
        except ApiError as ex:
            raise Refused(f"Undo failed: {ex}")
        return {"ok": True}

    def note(self, body):
        mid, kind, text = _s(body.get("merchant_id")), _s(body.get("kind")), _s(body.get("text"))
        if kind not in NOTE_KINDS:
            raise Refused("Pick what kind of note it is.")
        if not text:
            raise Refused("Write what you learned.")
        card = self._card(mid)
        by = _s(body.get("rep")) or card["rep_id"]
        text = text[:500]
        if kind == "Don't contact":  # the one note that must reach everyone: it goes on the shared ledger
            self._put(mid, "no_call", text, by)
        entry = {"kind": kind, "text": text, "by": by, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        self.notes.update(lambda d: d.setdefault(mid, []).append(entry))
        return {"ok": True}

    def answer(self, body):
        mid, quote, ans = _s(body.get("merchant_id")), _s(body.get("quote")), _s(body.get("answer"))
        if ans not in ("yes", "no"):
            raise Refused("Answer yes or no.")
        card = self._card(mid)
        if not any(f.get("quote") == quote for f in card["flags"]):
            raise Refused("That quote is not on this merchant.")
        self.answers.update(lambda d: d.__setitem__(f"{mid}|{quote}", ans))
        return {"ok": True}

    def _put(self, mid, code, reason, by):
        try:
            self.client.put_mark(mid, code, reason, by)
        except (ValueError, ApiError) as ex:
            raise Refused(f"Not saved: {ex}")


def _s(x):
    return x.strip() if isinstance(x, str) else ""


def make_handler(app):
    routes = {"/api/mark": app.mark, "/api/unmark": app.unmark, "/api/note": app.note, "/api/answer": app.answer}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, body, ctype="text/plain; charset=utf-8"):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, status, obj):
            self._send(status, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/healthz":
                return self._send(200, "ok")
            if path == "/api/cards":
                try:
                    return self._json(200, app.cards())
                except Exception as ex:  # the page shows its own error screen; keep the cause in the log
                    traceback.print_exc()
                    return self._json(502, {"error": f"Couldn't load today's list: {ex}"})
            if path in STATIC:
                name, ctype = STATIC[path]
                try:
                    return self._send(200, (WEB / name).read_bytes(), ctype)
                except OSError:
                    return self._send(500, "web files missing")
            self._send(404, "Not found")

        def do_POST(self):
            path = urlsplit(self.path).path
            if path not in routes:
                return self._send(404, "Not found")
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                return self._json(403, {"error": "Cross-site request refused."})
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self._json(415, {"error": "Send JSON."})
            n = min(int(self.headers.get("Content-Length") or 0), 10_000)
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8", "replace") or "{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"error": "Bad request."})
            try:
                self._json(200, routes[path](body))
            except Refused as ex:
                self._json(400, {"error": str(ex)})
            except Exception as ex:
                traceback.print_exc()
                self._json(502, {"error": f"Something went wrong: {ex}"})

        def log_message(self, fmt, *args):
            pass

    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="use tests/fixtures instead of the API")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)
    if a.offline:
        client, flags = OfflineClient(FIXTURES), FIXTURES / "flags.json"
        state = tempfile.mkdtemp(prefix="soldouts-")  # offline runs never touch results/
    else:
        key = load_key(ROOT.parent / ".env") or load_key()
        if not key:
            sys.exit("SANDBOX_KEY not set (env var or ../.env). Use --offline to run on fixtures.")
        client, flags, state = SandboxClient(key), FLAGS_FILE, STATE_DIR
    server = ThreadingHTTPServer((a.host, a.port), make_handler(App(client, flags, state)))
    print(f"Serving on http://localhost:{a.port} ({'offline fixtures' if a.offline else 'sandbox API'})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
