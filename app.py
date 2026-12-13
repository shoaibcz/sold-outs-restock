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
body{margin:0;min-height:100vh;color:#101426;font:16px/1.45 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
background:radial-gradient(circle at 12% 18%,#8FD3FF 0,transparent 38%),radial-gradient(circle at 82% 8%,#C9A7FF 0,transparent 40%),
radial-gradient(circle at 70% 92%,#FFB4C8 0,transparent 42%),radial-gradient(circle at 18% 88%,#9CF0D4 0,transparent 40%),#E4E8FA fixed}
header,.bar,.card,.msg{background:linear-gradient(135deg,rgba(255,255,255,.72),rgba(255,255,255,.46));
-webkit-backdrop-filter:blur(28px) saturate(180%);backdrop-filter:blur(28px) saturate(180%);border:1px solid rgba(255,255,255,.75);
box-shadow:inset 0 1px 1px rgba(255,255,255,.95),0 18px 44px rgba(40,40,110,.14)}
@media (prefers-reduced-transparency:reduce){header,.bar,.card{background:#F7F8FC}}
header{max-width:616px;margin:12px auto 0;width:calc(100% - 24px);border-radius:999px;padding:12px 22px;
display:flex;justify-content:space-between;align-items:center;gap:6px 14px;flex-wrap:wrap}
h1{font-size:19px;font-weight:700;letter-spacing:-.02em;margin:0}header p{margin:0;font-size:14px;color:#3A4060}header p strong{color:#101426}
main{padding:12px;max-width:640px;margin:0 auto}
select,input,textarea,button{font:inherit;color:inherit}
button{cursor:pointer;transition:transform .18s ease}button:active{transform:scale(.97)}
@media (prefers-reduced-motion:reduce){button{transition:none}}
.bar{border-radius:26px;padding:10px;margin:0 0 12px;display:flex;flex-direction:column;gap:10px}
form.rep{display:flex;gap:8px;margin:0}
.bar select,.bar input{width:100%;min-height:46px;padding:0 18px;border:1px solid #fff;border-radius:999px;background:rgba(255,255,255,.75)}
.chips{display:flex;gap:6px;overflow-x:auto;padding-bottom:2px}
.chip{flex:none;min-height:44px;padding:0 14px;border-radius:999px;border:1px solid rgba(255,255,255,.9);background:rgba(255,255,255,.6);
box-shadow:inset 0 1px 1px #fff,0 4px 12px rgba(40,40,110,.1);font-weight:500}
.chip[aria-pressed=true]{border-color:rgba(255,255,255,.5);background:linear-gradient(180deg,#4B5BEA,#3441C4);color:#fff;
box-shadow:inset 0 1px 1px rgba(255,255,255,.5),0 8px 18px rgba(52,65,196,.35)}
.card{border-radius:28px;padding:20px;margin:0 0 12px;scroll-margin-top:12px}.card[hidden]{display:none}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
.card h2{font-size:22px;font-weight:700;letter-spacing:-.02em;margin:0;line-height:1.2}.deal{margin:3px 0 0;color:#3A4060}
.badge{flex:none;display:inline-flex;align-items:center;min-height:40px;padding:0 18px;border-radius:999px;font-weight:700;font-size:15px;
white-space:nowrap;border:1px solid rgba(255,255,255,.45);color:#fff}
.b-call{background:linear-gradient(180deg,#0E8A62,#08684A);box-shadow:0 8px 18px rgba(8,104,74,.3)}
.b-cap{background:linear-gradient(180deg,#F5B83D,#D99412);color:#2B1D00}
.b-skip{background:linear-gradient(180deg,#8A90A8,#6B7190)}.b-dnc{background:linear-gradient(180deg,#D93A4E,#B01E36)}
.worth{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin:14px 0 4px}
.money{font-size:40px;letter-spacing:-.02em;line-height:1;font-variant-numeric:tabular-nums}.range{color:#3A4060;font-size:14px}
.why{margin:10px 0 0;padding:12px 16px;background:rgba(255,221,150,.55);border:1px solid rgba(255,255,255,.8);border-radius:18px}
.meta{color:#3A4060;font-size:14px;margin:10px 0 0}
details{margin:12px 0 0;border-top:1px solid rgba(58,64,96,.12);padding-top:4px}
summary{min-height:48px;display:flex;align-items:center;cursor:pointer;font-weight:600;color:#3441C4}
blockquote{margin:4px 0 10px;padding:12px 16px;border-radius:18px;background:rgba(255,255,255,.7);border:1px solid #fff}
blockquote small{display:block;color:#3A4060;margin-top:6px;font-size:13px}
.mark{margin:12px 0 0;padding:12px 16px;border-radius:18px;background:rgba(201,167,255,.35);border:1px solid rgba(255,255,255,.8)}
.markform{display:flex;flex-direction:column;gap:10px;padding:4px 0 6px}
.outcomes{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;border:0;margin:0;padding:0}
.outcomes legend{font-weight:600;font-size:15px;padding:0;margin-bottom:8px}
.outcomes label{display:flex}.outcomes input{position:absolute;opacity:0;width:1px;height:1px}
.outcomes span{flex:1;justify-content:center;text-align:center;display:flex;align-items:center}
.outcomes input:checked+span{border-color:rgba(255,255,255,.5);background:linear-gradient(180deg,#4B5BEA,#3441C4);color:#fff}
.outcomes input:focus-visible+span{outline:3px solid #3441C4;outline-offset:2px}
.markform label.l{font-weight:600;font-size:15px}
.markform textarea,.markform input[type=text]{width:100%;min-height:46px;padding:12px 14px;border:1px solid #fff;border-radius:18px;
background:rgba(255,255,255,.7);box-shadow:inset 0 2px 6px rgba(40,40,110,.08);resize:vertical}
.save{min-height:50px;border:0;border-radius:999px;background:linear-gradient(180deg,#2B3154,#141830);color:#fff;font-weight:600;
box-shadow:inset 0 1px 1px rgba(255,255,255,.35),0 10px 24px rgba(20,24,48,.3)}
.msg{border-radius:22px;padding:12px 18px;margin:0 0 12px}.ok{background:rgba(156,240,212,.75)}.err{background:rgba(255,180,200,.85)}
#none{text-align:center;color:#3A4060}
footer{color:#3A4060;font-size:13px;text-align:center;padding:8px 16px 20px}
"""

OUTCOME_LABEL = {"no_call": "Don't call", "call_first": "Call first", "small_raise_only": "Small raise only",
                 "closed": "Closed", "other": "Other"}
ACTION_ORDER = {"call": 0, "check_capacity": 1, "skip": 2, "do_not_contact": 3}
JS = """
(function(){
 var cards=[].slice.call(document.querySelectorAll('.card[data-a]')),chips=[].slice.call(document.querySelectorAll('.chip[data-f]'));
 var q=document.getElementById('q'),none=document.getElementById('none'),f='all';
 function apply(){
  var t=(q&&q.value||'').trim().toLowerCase(),n=0;
  cards.forEach(function(c){var ok=(f==='all'||c.dataset.a===f)&&c.dataset.s.indexOf(t)>=0;c.hidden=!ok;if(ok)n++});
  chips.forEach(function(c){c.setAttribute('aria-pressed',c.dataset.f===f?'true':'false')});
  if(none)none.hidden=n>0;
 }
 chips.forEach(function(c){c.addEventListener('click',function(){f=c.dataset.f;apply()})});
 if(q)q.addEventListener('input',apply);
 var saved=new URLSearchParams(location.search).get('saved');
 if(saved){var k=cards.map(function(c){return c.id}).indexOf('m-'+saved),next=cards.slice(k+1).filter(function(c){return c.dataset.marked!=='1'})[0];
  if(next)setTimeout(function(){next.scrollIntoView({behavior:'smooth'})},400);}
})();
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
    current = c["mark"].get("mark") if c.get("mark") else None
    options = "".join(f'<label><input type="radio" name="mark" value="{e(x)}" required{" checked" if x == current else ""}>'
                      f'<span class="chip">{e(OUTCOME_LABEL.get(x, x))}</span></label>' for x in MARK_CODES)
    search = e(" ".join(str(c.get(k) or "") for k in ("merchant", "deal", "city")).lower())
    share = "n/a" if c["refund_share"] is None else f'{c["refund_share"] * 100:.1f}%'
    return f"""<article class="card" id="m-{mid}" data-a="{e(c["action"])}" data-s="{search}" data-marked="{1 if c.get("mark") else 0}">
<div class="top"><div><h2>{e(c["merchant"])}</h2><p class="deal">{e(c["deal"])}</p></div>
<span class="badge {BADGE.get(c["action"], "b-skip")}">{e(c["action_label"])}</span></div>
<div class="worth"><span class="money">{e(gbp(c["net_gbp"]))}</span><span class="range">{"a call is worth this" if c["net_gbp"] >= 0 else "a call loses this"}, after your time<br>(somewhere between {e(gbp(c["net_low"]))} and {e(gbp(c["net_high"]))})</span></div>
<p class="why">Before you dial: {e(c["why"])}</p>
<p class="meta">{e({"A": "Big", "B": "Mid-sized", "C": "Smaller", "D": "Small"}.get(c["band"], c["band"]))} merchant &middot; {e(c["city"])} &middot; cap {e(c["cap"])} &middot; sold out {e(c["sold_out_time"])}<br>
Tops itself up automatically: {"yes" if c["auto_replenish"] else "no"} &middot; Refunds, last 6 months: {e(share)} &middot; Rep: {e(c["rep"])} ({e(c["rep_id"])})</p>
{quotes}{mark}
<details><summary>Mark merchant</summary>
<form class="markform" method="post" action="/mark">
<input type="hidden" name="merchant_id" value="{mid}"><input type="hidden" name="rep" value="{e(marker_id)}">
<fieldset class="outcomes"><legend>What should happen next time?</legend>{options}</fieldset>
<label class="l" for="r-{mid}">Why</label><textarea id="r-{mid}" name="reason" rows="3" required maxlength="500" placeholder="What did they say? e.g. full till January"></textarea>
<label class="l" for="b-{mid}">Your rep id</label><input type="text" id="b-{mid}" name="marked_by" required maxlength="16" value="{e(marker_id or c["rep_id"])}">
<button type="submit" class="save">Save mark</button></form></details>
</article>"""


def render_page(cards, reps, rep="", today=None, message=None, error=None):
    today = today or {}
    shown = sorted((c for c in cards if not rep or c["rep_id"] == rep),
                   key=lambda c: (ACTION_ORDER.get(c["action"], 9), -c["net_gbp"]))
    opts = '<option value="">All reps</option>' + "".join(
        f'<option value="{e(rid)}"{" selected" if rid == rep else ""}>{e(name)} ({e(rid)})</option>'
        for rid, name in sorted(reps.items(), key=lambda kv: kv[1] or ""))
    n = counts(shown)
    summary = f'<button type="button" class="chip" data-f="all" aria-pressed="true">All: {len(shown)}</button>' + "".join(
        f'<button type="button" class="chip" data-f="{k}" aria-pressed="false">{e(lbl)}: {n.get(k, 0)}</button>' for k, lbl in
                      (("call", "Call"), ("check_capacity", "Small raise"), ("skip", "Skip"), ("do_not_contact", "Don't contact")))
    msg = (f'<div class="msg ok">{e(message)}</div>' if message else "") + (f'<div class="msg err">{e(error)}</div>' if error else "")
    body = "".join(render_card(c, rep) for c in shown) or '<p class="card">No sold-outs for this rep today.</p>'
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Today's sold-outs</title><style>{CSS}</style></head>
<body><header><h1>Today's sold-outs</h1><p>{e(today.get("date", ""))} &middot; team time <strong>{e(today.get("team_time", ""))}</strong> &middot; <strong>{len(shown)}</strong> task{"" if len(shown) == 1 else "s"}</p></header>
<main>{msg}<div class="bar"><form class="rep" method="get" action="/"><select name="rep" aria-label="Rep" onchange="this.form.submit()">{opts}</select>
<noscript><button type="submit" class="chip">Show</button></noscript></form>
<input type="search" id="q" aria-label="Search merchant, deal or city" placeholder="Search merchant, deal or city">
<div class="chips" role="group" aria-label="Filter">{summary}</div></div>
<p id="none" hidden>Nothing matches. Try another search or filter.</p>{body}</main><footer>{e(FOOTER)}</footer><script id="ui">{JS}</script></body></html>"""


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
