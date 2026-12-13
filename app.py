"""Today's sold-outs for reps, on a phone. Stdlib only.

    python app.py              # live sandbox API (SANDBOX_KEY env var or ../.env)
    python app.py --offline    # fixtures in tests/fixtures, no key or network
Then open http://localhost:8000 (on a phone: http://<this machine's IP>:8000 with --host 0.0.0.0).
"""
import argparse
import json
import sys
import threading
import traceback
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from soldouts.api import MARK_CODES, ApiError, OfflineClient, SandboxClient, load_key
from soldouts.today import build_cards, counts

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests" / "fixtures"
FLAGS_FILE = ROOT / "results" / "flags.json"
FOOTER = "Numbers: soldouts/money.py. Quotes: LLM, verified word-for-word against source."
BADGE = {"call": "b-call", "check_capacity": "b-cap", "skip": "b-skip", "do_not_contact": "b-dnc"}
FLAG_LABEL = {"capacity_limit": "Can't take many more", "happy_to_raise": "Happy to raise",
              "self_serves": "Raises it themselves", "prefers_no_call": "Prefers no call",
              "service_problems": "Service problems"}


def e(x):
    return escape("" if x is None else str(x), quote=True)


def gbp(x):
    return ("-£" if x < 0 else "£") + f"{abs(x):.2f}"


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


def load_cards(client, flags):
    today = client.today()
    ids = sorted({r["merchant_id"] for r in today.get("data", []) if r.get("merchant_id")})
    schedules = {m: client.schedules(m) for m in ids}
    months = {m: client.merchant_months(m) for m in ids}
    return today, build_cards(today, schedules, months, flags, client.marks())


# --- HTML ---------------------------------------------------------------------------------------
CSS = """
*{box-sizing:border-box}
body{margin:0;min-height:100vh;font:17px/1.45 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:#14121f;
background:linear-gradient(135deg,#c7d2fe 0%,#e9d5ff 45%,#fbcfe8 75%,#a7f3d0 100%) fixed}
header,main>*,.panel{background:rgba(255,255,255,.82);backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);
border:1px solid rgba(255,255,255,.9);box-shadow:0 8px 30px rgba(60,40,120,.10)}
header{max-width:640px;margin:12px auto 0;width:calc(100% - 24px);border-radius:22px;padding:14px 18px;
display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
h1{font-size:20px;font-weight:800;letter-spacing:-.02em;margin:0}header p{margin:0;font-size:14px;color:#4b4760}
header p strong{color:#14121f}
main{padding:12px;max-width:640px;margin:0 auto}main>*{border-radius:22px}
select,input,textarea,button{font:inherit}
form.rep{display:flex;gap:8px;padding:8px;margin:0 0 12px}
select,input[type=text],textarea{width:100%;min-height:48px;padding:10px 16px;border:1px solid #e4e1ef;border-radius:999px;background:#f7f6fb;color:inherit}
.markform select,.markform input[type=text]{border-radius:14px}
button{min-height:48px;padding:0 22px;border:0;border-radius:999px;background:#5b3fd6;color:#fff;font-weight:700;
box-shadow:0 4px 14px rgba(91,63,214,.35);cursor:pointer}
button:active{transform:translateY(1px)}
.summary{display:flex;flex-wrap:wrap;gap:8px;padding:10px;margin:0 0 12px}
.summary span{padding:8px 14px;border-radius:999px;background:#fff;font-size:15px;border:1px solid #ece9f5;box-shadow:0 1px 3px rgba(0,0,0,.05)}
.summary span:first-child{background:#5b3fd6;color:#fff;border-color:#5b3fd6;font-weight:700}
.card{padding:18px;margin:0 0 12px}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
.card h2{font-size:22px;font-weight:800;letter-spacing:-.02em;margin:0}.deal{margin:2px 0 0;color:#4b4760}
.badge{flex:none;display:inline-block;padding:8px 16px;border-radius:999px;font-weight:700;font-size:15px;white-space:nowrap}
.b-call{background:#2f6f4f;color:#fff;box-shadow:0 4px 12px rgba(47,111,79,.35)}.b-cap{background:#fde68a;color:#3b2a00}
.b-skip{background:#eceaf3;color:#3f3b52}.b-dnc{background:#b91c1c;color:#fff}
.why{margin:12px 0 8px}
.money{font-size:34px;font-weight:300;letter-spacing:-.03em;font-variant-numeric:tabular-nums}.range{color:#5d5873;font-size:15px}
.meta{color:#5d5873;font-size:14px;margin:10px 0 0}
details{margin:12px 0 0;border-top:1px solid #ece9f5;padding-top:6px}
summary{min-height:48px;display:flex;align-items:center;cursor:pointer;font-weight:700;color:#5b3fd6}
blockquote{margin:6px 0 10px;padding:12px 14px;border-radius:14px;background:#fdf3c4;border:1px solid #f5e39a}
blockquote small{display:block;color:#5d5873;margin-top:6px;font-size:13px}
.mark{margin:12px 0 0;padding:12px 14px;border-radius:14px;background:#ede9fe}
.markform label{display:block;margin:10px 0 4px;font-size:14px;font-weight:700}.markform button{width:100%;margin-top:14px}
.msg{padding:12px 16px;margin:0 0 12px}.ok{background:#dcfce7}.err{background:#fee2e2}
footer{color:#4b4760;font-size:13px;text-align:center;padding:16px}
"""


def render_card(c, marker_id=""):
    mid = e(c["merchant_id"])
    quotes = ""
    if c["flags"]:
        items = "".join(
            f'<blockquote><strong>{e(FLAG_LABEL.get(f["flag"], f["flag"]))}</strong>: &ldquo;{e(f["quote"])}&rdquo;'
            f'<small>{e(f["source"])}{", " + e(f["date"]) if f["date"] else ""}{" (" + e(f["id"]) + ")" if f["id"] else ""}'
            f'{" &middot; " + e(f["why"]) if f["why"] else ""}</small></blockquote>' for f in c["flags"])
        quotes = f'<details><summary>What the notes say ({len(c["flags"])})</summary>{items}</details>'
    mark = ""
    if c.get("mark"):
        m = c["mark"]
        when = m.get("marked_at") or m.get("updated_at") or m.get("created_at") or ""
        mark = (f'<div class="mark">Marked <strong>{e(m.get("mark"))}</strong> by {e(m.get("marked_by"))}'
                f'{" on " + e(str(when)[:10]) if when else ""}: {e(m.get("reason"))}</div>')
    options = "".join(f'<option value="{e(x)}"{" selected" if c.get("mark") and c["mark"].get("mark") == x else ""}>'
                      f'{e(x)}</option>' for x in MARK_CODES)
    share = "n/a" if c["refund_share"] is None else f'{c["refund_share"] * 100:.1f}%'
    return f"""<article class="card" id="m-{mid}">
<div class="top"><div><h2>{e(c["merchant"])}</h2><p class="deal">{e(c["deal"])}</p></div>
<span class="badge {BADGE.get(c["action"], "b-skip")}">{e(c["action_label"])}</span></div>
<p class="why">{e(c["why"])}</p>
<div><span class="money">{e(gbp(c["net_gbp"]))}</span> <span class="range">a call is worth this, after your time (somewhere between {e(gbp(c["net_low"]))} and {e(gbp(c["net_high"]))})</span></div>
<p class="meta">{e({"A": "Big", "B": "Mid-sized", "C": "Smaller", "D": "Small"}.get(c["band"], c["band"]))} merchant &middot; {e(c["city"])} &middot; cap {e(c["cap"])} &middot; sold out {e(c["sold_out_time"])}<br>
Tops itself up automatically: {"yes" if c["auto_replenish"] else "no"} &middot; Refunds, last 6 months: {e(share)} &middot; Rep: {e(c["rep"])} ({e(c["rep_id"])})</p>
{quotes}{mark}
<details><summary>Mark merchant</summary>
<form class="markform" method="post" action="/mark">
<input type="hidden" name="merchant_id" value="{mid}"><input type="hidden" name="rep" value="{e(marker_id)}">
<label for="k-{mid}">Mark</label><select id="k-{mid}" name="mark">{options}</select>
<label for="r-{mid}">Reason</label><input type="text" id="r-{mid}" name="reason" required maxlength="500" placeholder="Why, in a sentence">
<label for="b-{mid}">Your rep id</label><input type="text" id="b-{mid}" name="marked_by" required maxlength="16" value="{e(marker_id or c["rep_id"])}">
<button type="submit">Save mark</button></form></details>
</article>"""


def render_page(cards, reps, rep="", today=None, message=None, error=None):
    today = today or {}
    shown = [c for c in cards if not rep or c["rep_id"] == rep]
    opts = '<option value="">All reps</option>' + "".join(
        f'<option value="{e(rid)}"{" selected" if rid == rep else ""}>{e(name)} ({e(rid)})</option>'
        for rid, name in sorted(reps.items(), key=lambda kv: kv[1] or ""))
    n = counts(shown)
    summary = f"<span>All: {len(shown)}</span>" + "".join(f"<span>{e(lbl)}: {n.get(k, 0)}</span>" for k, lbl in
                      (("call", "Call"), ("check_capacity", "Small raise"), ("skip", "Skip"), ("do_not_contact", "Don't contact")))
    msg = (f'<div class="msg ok">{e(message)}</div>' if message else "") + (f'<div class="msg err">{e(error)}</div>' if error else "")
    body = "".join(render_card(c, rep) for c in shown) or '<p class="card">No sold-outs for this rep today.</p>'
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Today's sold-outs</title><style>{CSS}</style></head>
<body><header><h1>Today's sold-outs</h1><p>{e(today.get("date", ""))} &middot; team time <strong>{e(today.get("team_time", ""))}</strong> &middot; <strong>{len(shown)}</strong> task{"" if len(shown) == 1 else "s"}</p></header>
<main>{msg}<form class="rep" method="get" action="/"><select name="rep" aria-label="Rep" onchange="this.form.submit()">{opts}</select><button type="submit">Show</button></form>
<div class="summary">{summary}</div>{body}</main><footer>{e(FOOTER)}</footer></body></html>"""


# --- server -------------------------------------------------------------------------------------
class App:
    def __init__(self, client, flags_path=FLAGS_FILE):
        self.client, self.flags = client, Flags(flags_path)
        self.lock = threading.Lock()

    def page(self, rep="", message=None, error=None):
        try:
            with self.lock:
                today, cards = load_cards(self.client, self.flags.get())
        except Exception as ex:  # show the problem on the page rather than a blank 500
            traceback.print_exc()
            return 502, render_page([], {}, rep, {}, None, f"Couldn't load today's list: {ex}")
        reps = {c["rep_id"]: c["rep"] for c in cards if c["rep_id"]}
        return 200, render_page(cards, reps, rep, today, message, error)

    def mark(self, form):
        f = {k: (v[0] if v else "") for k, v in form.items()}
        rep, mid = f.get("rep", ""), f.get("merchant_id", "").strip()
        try:
            if not mid:
                raise ValueError("merchant id missing")
            self.client.put_mark(mid, f.get("mark"), f.get("reason"), f.get("marked_by"))
        except (ValueError, ApiError) as ex:
            return self.page(rep, error=f"Mark not saved: {ex}")
        return 303, {"Location": "/?" + urlencode({"rep": rep, "saved": mid}) + f"#m-{mid}"}


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, body, ctype="text/html; charset=utf-8", headers=None):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urlsplit(self.path)
            if u.path == "/healthz":
                return self._send(200, "ok", "text/plain")
            if u.path != "/":
                return self._send(404, "Not found", "text/plain")
            q = parse_qs(u.query)
            rep = (q.get("rep") or [""])[0]
            saved = (q.get("saved") or [""])[0]
            status, html = app.page(rep, message=f"Mark saved for {saved}." if saved else None)
            self._send(status, html)

        def do_POST(self):
            if urlsplit(self.path).path != "/mark":
                return self._send(404, "Not found", "text/plain")
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                return self._send(403, "Cross-site form post refused", "text/plain")
            n = min(int(self.headers.get("Content-Length") or 0), 10_000)
            form = parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
            status, out = app.mark(form)
            if status == 303:
                return self._send(303, "", "text/plain", out)
            self._send(status if status != 200 else 400, out)

    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="use tests/fixtures instead of the API")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)
    if a.offline:
        client, flags = OfflineClient(FIXTURES), FIXTURES / "flags.json"
    else:
        key = load_key(ROOT.parent / ".env") or load_key()
        if not key:
            sys.exit("SANDBOX_KEY not set (env var or ../.env). Use --offline to run on fixtures.")
        client, flags = SandboxClient(key), FLAGS_FILE
    server = ThreadingHTTPServer((a.host, a.port), make_handler(App(client, flags)))
    print(f"Serving on http://localhost:{a.port} ({'offline fixtures' if a.offline else 'sandbox API'})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
