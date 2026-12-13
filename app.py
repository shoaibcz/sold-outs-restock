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
html{background:#F5F8FF}
body{margin:0 auto;max-width:480px;min-height:100vh;background:#F5F8FF;color:#10204A;font:15px/1.4 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:#1D4ED8}a:hover{color:#1E3A8A}
button,input,select,textarea{font:inherit;color:inherit}
button{cursor:pointer}button:hover{filter:brightness(1.12)}
.g{font-family:"Space Grotesk",Inter,system-ui,sans-serif}
.muted{color:#4A5878}
.top{background:#1D4ED8;color:#fff;padding:20px 20px 76px;border-radius:0 0 32px 32px}
.top .bar{display:flex;justify-content:space-between;align-items:center;gap:10px}
.top form{margin:0}
.top select{min-height:44px;max-width:200px;padding:0 12px;border-radius:999px;border:1px solid #fff;background:#fff;color:#10204A;font-size:13px}
.pot{margin-top:22px;font-size:52px;font-weight:700;line-height:1}
.track{margin-top:16px;height:8px;border-radius:99px;background:#5B7FE8}.track div{height:8px;border-radius:99px;background:#fff}
.stack{display:flex;flex-direction:column;gap:14px;padding:0 16px 24px;margin-top:-52px}
.next{display:flex;flex-direction:column;gap:12px;padding:20px;border-radius:24px;background:#fff;box-shadow:0 16px 40px rgba(16,32,74,.18)}
.next[hidden]{display:none}
.next .hd{display:flex;justify-content:space-between;align-items:center;gap:10px}
.next h1{margin:0;font-size:24px;line-height:1.2}
.cta{display:flex;align-items:center;justify-content:center;min-height:56px;border:0;border-radius:16px;background:#1D4ED8;color:#fff;
font-size:18px;font-weight:600;text-decoration:none}a.cta:hover{color:#fff;filter:brightness(1.12)}
.search{min-height:48px;width:100%;padding:0 18px;border-radius:999px;border:1px solid #D6DFF0;background:#fff}
.chips{display:flex;flex-wrap:wrap;gap:8px;white-space:nowrap;flex-shrink:0;padding:2px 0}
.chip{flex-shrink:0;min-height:44px;padding:0 16px;border-radius:999px;border:1px solid #D6DFF0;background:#fff;color:#10204A;font-weight:600}
.chip[aria-pressed=true]{border-color:#1D4ED8;background:#1D4ED8;color:#fff}
.list{border-radius:22px;background:#fff;box-shadow:0 4px 18px rgba(16,32,74,.08);overflow:hidden;flex-shrink:0}
.row{display:flex;align-items:center;gap:12px;width:100%;min-height:72px;padding:12px 14px;border-bottom:1px solid #E8EDF8;
background:#fff;color:#10204A;text-decoration:none}.row:hover{color:#10204A;background:#F8FAFF}.row[hidden]{display:none}
.av{flex:0 0 44px;height:44px;display:flex;align-items:center;justify-content:center;border-radius:14px;font-weight:600;font-size:14px;background:#EEF1F7;color:#47536B}
.av.pos{background:#E3ECFF;color:#1D4ED8}
.row .txt{flex:1;min-width:0}.row .nm{display:block;font-weight:600}.row .st{display:block;margin-top:2px;font-size:13px;color:#4A5878}
.row .up{color:#1D4ED8}.row .amt{font-weight:700;font-size:17px;color:#64748B}.row .amt.pos{color:#1D4ED8}
.empty{padding:24px;text-align:center;color:#4A5878}.empty[hidden]{display:none}
.detail{display:none;flex-direction:column;gap:16px;padding:0 16px 24px;scroll-margin-top:0}
.detail:target{display:flex}
body:has(.detail:target) .home{display:none}
.dnav{position:sticky;top:0;z-index:2;display:flex;justify-content:space-between;align-items:center;gap:12px;
margin:0 -16px;padding:8px 16px;min-height:60px;background:rgba(245,248,255,.92);-webkit-backdrop-filter:blur(12px);backdrop-filter:blur(12px);
border-bottom:1px solid #E1E8F5}
.back{display:inline-flex;align-items:center;gap:6px;min-height:44px;margin-left:-8px;padding:0 8px;border-radius:12px;
color:#1D4ED8;font-weight:600;text-decoration:none}.back:hover{background:#EAF1FF;color:#1D4ED8}
.back svg{width:20px;height:20px;flex:none}
.pill{display:inline-block;min-width:96px;text-align:center;padding:6px 12px;border-radius:999px;font-weight:600;font-size:13px;white-space:nowrap}
.p-call{background:#1D4ED8;color:#fff}.p-cap{background:#DBE7FF;color:#1E3A8A}.p-skip{background:#EEF1F7;color:#47536B}
.p-dnc{background:#10204A;color:#fff}.p-done{background:#E0F2FE;color:#0C4A6E}
.detail h2{margin:4px 0 0;font-size:28px;line-height:1.15}
.big{font-size:64px;line-height:1.1;color:#64748B;font-weight:700;letter-spacing:-.02em}.big.pos{color:#1D4ED8}
.advice{padding:14px 16px;border-radius:16px;background:#EAF1FF;line-height:1.5}
.outcome{display:flex;flex-direction:column;gap:8px;margin:0}
.btn1{min-height:56px;border:0;border-radius:16px;background:#1D4ED8;color:#fff;font-weight:600;font-size:17px}
.two{display:flex;gap:8px}.btn2{flex:1;min-height:48px;border:1px solid #B8C6E4;border-radius:16px;background:#fff;color:#10204A}
.btn3{min-height:44px;border:0;background:transparent;color:#B42318}
.saved{display:flex;justify-content:space-between;align-items:center;gap:12px}.saved form{margin:0}
.undo{min-height:44px;padding:0 20px;border:1px solid #B8C6E4;border-radius:14px;background:#fff;color:#10204A}
.facts{margin:0;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;padding:16px;border-radius:16px;background:#fff;border:1px solid #D6DFF0}
.facts dt{color:#4A5878;font-size:12px}.facts dd{margin:2px 0 0;font-weight:600}
.note{line-height:1.5}.note .q{color:#33415F}.note small{display:block;color:#4A5878;font-size:12px;margin-top:2px}
.mark{padding:12px 14px;border-radius:16px;background:#fff;border:1px solid #D6DFF0}
details{border-top:1px solid #E8EDF8;padding-top:4px}summary{min-height:44px;display:flex;align-items:center;cursor:pointer;font-weight:600;color:#1D4ED8}
.markform{display:flex;flex-direction:column;gap:10px;padding-bottom:6px}
.codes{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;border:0;margin:0;padding:0}
.codes legend{font-weight:600;padding:0;margin-bottom:8px}.codes label{display:flex}
.codes input{position:absolute;opacity:0;width:1px;height:1px}
.codes span{flex:1;display:flex;align-items:center;justify-content:center;text-align:center;min-height:44px;border:1px solid #D6DFF0;border-radius:14px;background:#fff}
.codes input:checked+span{background:#1D4ED8;border-color:#1D4ED8;color:#fff}.codes input:focus-visible+span{outline:3px solid #1D4ED8;outline-offset:2px}
.markform label.l{font-weight:600}
.markform textarea,.markform input[type=text]{width:100%;min-height:44px;padding:10px 14px;border:1px solid #D6DFF0;border-radius:14px;background:#fff;resize:vertical}
.msg{margin:12px 16px 0;padding:12px 16px;border-radius:16px}.ok{background:#E0F2FE}.err{background:#FEE4E2}
footer{color:#4A5878;font-size:12px;text-align:center;padding:4px 16px 20px}
/* ---- glass layer: translucent surfaces, pill buttons, motion, floating nav ---- */
html{background:radial-gradient(520px 360px at 95% -60px,rgba(99,140,255,.6),transparent 70%),radial-gradient(460px 460px at -15% 40%,rgba(125,211,252,.5),transparent 70%),radial-gradient(420px 420px at 105% 85%,rgba(167,139,250,.32),transparent 70%),linear-gradient(#EEF4FF,#E2EBFF);background-attachment:fixed}
body{background:transparent;padding-bottom:calc(104px + env(safe-area-inset-bottom))}
:focus-visible{outline:3px solid rgba(29,78,216,.55);outline-offset:2px}
.top{background:linear-gradient(160deg,#3B6CF0,#1D4ED8 55%,#1E40AF);box-shadow:0 10px 30px rgba(29,78,216,.28)}
.track{background:rgba(255,255,255,.28)}
.track div{transform-origin:left;animation:grow 1s cubic-bezier(.2,.8,.2,1) both;transition:width .5s}
.next,.list,.facts,.mark{background:rgba(255,255,255,.62);-webkit-backdrop-filter:blur(22px) saturate(1.6);backdrop-filter:blur(22px) saturate(1.6);
border:1px solid rgba(255,255,255,.75);box-shadow:0 10px 30px rgba(16,32,74,.12),inset 0 1px 0 rgba(255,255,255,.85)}
.row{background:transparent;border-bottom:1px solid rgba(16,32,74,.07);animation:rowin .3s cubic-bezier(.2,.8,.2,1) both}
.row:hover{background:rgba(255,255,255,.55)}.row:active{background:rgba(29,78,216,.09)}
.row:nth-child(2){animation-delay:.03s}.row:nth-child(3){animation-delay:.06s}.row:nth-child(4){animation-delay:.09s}
.row:nth-child(5){animation-delay:.12s}.row:nth-child(6){animation-delay:.15s}.row:nth-child(n+7){animation-delay:.18s}
.av{border-radius:50%;background:rgba(238,241,247,.8)}.av.pos{background:rgba(219,231,255,.85)}
.advice{background:rgba(219,231,255,.55);-webkit-backdrop-filter:blur(14px);backdrop-filter:blur(14px);border:1px solid rgba(255,255,255,.7);border-radius:22px}
.cta,.btn1,.btn2,.btn3,.undo,.back,.chip,.search,.pill,.top select,.codes span,.msg{border-radius:999px}
.markform textarea,.markform input[type=text]{border-radius:22px;background:rgba(255,255,255,.7)}
.cta,.btn1{background:linear-gradient(180deg,#4F7DF3,#1D4ED8);box-shadow:0 8px 20px rgba(29,78,216,.35),inset 0 1px 0 rgba(255,255,255,.4)}
.btn2,.undo,.chip,.search,.codes span{background:rgba(255,255,255,.6);-webkit-backdrop-filter:blur(12px);backdrop-filter:blur(12px);
border:1px solid rgba(255,255,255,.85);box-shadow:inset 0 1px 0 #fff,0 2px 10px rgba(16,32,74,.08)}
.chip[aria-pressed=true],.codes input:checked+span{background:linear-gradient(180deg,#4F7DF3,#1D4ED8);color:#fff;border-color:transparent;box-shadow:0 6px 16px rgba(29,78,216,.32),inset 0 1px 0 rgba(255,255,255,.35)}
.btn3{background:rgba(180,35,24,.06)}
.dnav{background:rgba(245,248,255,.6);-webkit-backdrop-filter:blur(22px) saturate(1.6);backdrop-filter:blur(22px) saturate(1.6);border-bottom:1px solid rgba(255,255,255,.7)}
button,.cta,.row,.back,.chip,.nav a{transition:transform .16s cubic-bezier(.2,.8,.2,1),filter .16s,background .2s,box-shadow .2s,color .2s}
button:active,.cta:active,.back:active,.chip:active,.nav a:active{transform:scale(.96)}
.detail:target{animation:slidein .34s cubic-bezier(.2,.8,.2,1)}
.home{animation:fadein .3s ease}
.nav{position:fixed;left:50%;bottom:calc(12px + env(safe-area-inset-bottom));transform:translateX(-50%);z-index:20;width:min(448px,calc(100% - 24px));
display:flex;gap:4px;padding:6px;border-radius:999px;background:rgba(255,255,255,.55);-webkit-backdrop-filter:blur(24px) saturate(1.8);backdrop-filter:blur(24px) saturate(1.8);
border:1px solid rgba(255,255,255,.8);box-shadow:0 14px 40px rgba(16,32,74,.22),inset 0 1px 0 rgba(255,255,255,.9)}
.nav a{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;min-height:52px;border-radius:999px;color:#47536B;font-size:11px;font-weight:600;text-decoration:none}
.nav a svg{width:22px;height:22px}
.nav a:hover{color:#1D4ED8;background:rgba(255,255,255,.55)}
body:not(:has(.detail:target)) .nav .n-list,body:has(.detail:target) .nav .n-on{background:rgba(29,78,216,.13);color:#1D4ED8;box-shadow:inset 0 1px 0 rgba(255,255,255,.8)}
.row.done{opacity:.62}.row.done .nm{text-decoration:line-through;text-decoration-color:rgba(16,32,74,.35)}
.row.done .av{background:linear-gradient(180deg,#4F7DF3,#1D4ED8);color:#fff}.av svg{width:22px;height:22px}
.pn{display:flex;gap:8px}.pn>*{flex:1}.pn a.btn2{display:flex;align-items:center;justify-content:center;gap:4px;min-height:48px;text-decoration:none;color:#10204A;font-weight:600}
.pn svg{width:18px;height:18px}
@keyframes grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}
@keyframes rowin{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
@keyframes slidein{from{opacity:0;transform:translateY(16px) scale(.985)}to{opacity:1;transform:none}}
@keyframes fadein{from{opacity:0}to{opacity:1}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
@supports not ((backdrop-filter:blur(1px)) or (-webkit-backdrop-filter:blur(1px))){.next,.list,.facts,.mark,.nav,.dnav{background:rgba(255,255,255,.94)}}
"""

DARK = r"""
SEL{color-scheme:dark;background:radial-gradient(520px 360px at 95% -60px,rgba(59,108,240,.45),transparent 70%),radial-gradient(460px 460px at -15% 40%,rgba(14,116,144,.35),transparent 70%),radial-gradient(420px 420px at 105% 85%,rgba(124,58,237,.28),transparent 70%),linear-gradient(#0A1022,#0D1530);background-attachment:fixed}
SEL body{color:#E6ECFF}
SEL a{color:#8FB0FF}SEL a:hover{color:#B5CBFF}
SEL .muted,SEL .row .st,SEL .facts dt,SEL .note small,SEL footer,SEL .empty{color:#9AA8CC}
SEL .note .q{color:#C8D3F0}
SEL .top{background:linear-gradient(160deg,#1E3A8A,#1E40AF 55%,#172554)}
SEL .top select{background:rgba(255,255,255,.12);color:#fff;border-color:rgba(255,255,255,.35)}
SEL .top select option{color:#10204A}
SEL .tg .moon{display:none}SEL .tg .sun{display:block}
SEL .next,SEL .list,SEL .facts,SEL .mark{background:rgba(22,32,64,.62);border-color:rgba(255,255,255,.1);box-shadow:0 10px 30px rgba(0,0,0,.4),inset 0 1px 0 rgba(255,255,255,.08)}
SEL .row{color:#E6ECFF;border-bottom-color:rgba(255,255,255,.07)}SEL .row:hover{background:rgba(255,255,255,.06);color:#E6ECFF}SEL .row:active{background:rgba(143,176,255,.12)}
SEL .row .amt{color:#9AA8CC}SEL .row .amt.pos,SEL .row .up,SEL .big.pos{color:#8FB0FF}SEL .big{color:#9AA8CC}
SEL .av{background:rgba(255,255,255,.08);color:#C8D3F0}SEL .av.pos{background:rgba(143,176,255,.16);color:#8FB0FF}
SEL .row.done .av{background:linear-gradient(180deg,#4F7DF3,#1D4ED8);color:#fff}
SEL .search,SEL .chip,SEL .btn2,SEL .undo,SEL .codes span{background:rgba(255,255,255,.07);border-color:rgba(255,255,255,.14);color:#E6ECFF;box-shadow:inset 0 1px 0 rgba(255,255,255,.08)}
SEL .search::placeholder{color:#8190B5}
SEL .chip[aria-pressed=true],SEL .codes input:checked+span{background:linear-gradient(180deg,#4F7DF3,#1D4ED8);color:#fff;border-color:transparent}
SEL .pn a.btn2{color:#E6ECFF}
SEL a.cta,SEL a.cta:hover{color:#fff}
SEL .next .hd span:first-child{color:#8FB0FF!important}
SEL .advice{background:rgba(79,125,243,.16);border-color:rgba(255,255,255,.12);color:#E6ECFF}
SEL .btn3{background:rgba(248,113,113,.1);color:#FCA5A5}
SEL .dnav{background:rgba(10,16,34,.6);border-bottom-color:rgba(255,255,255,.08)}
SEL .back{color:#8FB0FF}SEL .back:hover{background:rgba(143,176,255,.12);color:#B5CBFF}
SEL .p-skip{background:rgba(255,255,255,.1);color:#C8D3F0}SEL .p-cap{background:rgba(143,176,255,.2);color:#C7D8FF}
SEL .p-done{background:rgba(56,189,248,.18);color:#BAE6FD}SEL .p-dnc{background:#E6ECFF;color:#0A1022}
SEL .markform textarea,SEL .markform input[type=text]{background:rgba(255,255,255,.07);border-color:rgba(255,255,255,.14);color:#E6ECFF}
SEL details{border-top-color:rgba(255,255,255,.08)}SEL summary{color:#8FB0FF}
SEL .nav{background:rgba(18,26,54,.6);border-color:rgba(255,255,255,.12);box-shadow:0 14px 40px rgba(0,0,0,.5),inset 0 1px 0 rgba(255,255,255,.1)}
SEL .nav a{color:#9AA8CC}SEL .nav a:hover{color:#B5CBFF;background:rgba(255,255,255,.08)}
SEL body:not(:has(.detail:target)) .nav .n-list,SEL body:has(.detail:target) .nav .n-on{background:rgba(143,176,255,.18);color:#B5CBFF}
SEL .ok{background:rgba(56,189,248,.16)}SEL .err{background:rgba(248,113,113,.18)}
"""
CSS += "@media (prefers-color-scheme:dark){" + DARK.replace("SEL", "html:not([data-theme=light])") + "}\n" + DARK.replace("SEL", "html[data-theme=dark]")
CSS += """.ctl{display:flex;align-items:center;gap:8px}.top select{max-width:150px}
.tg{width:44px;height:44px;flex:none;display:flex;align-items:center;justify-content:center;padding:0;border-radius:50%;border:1px solid rgba(255,255,255,.5);background:rgba(255,255,255,.18);color:#fff}
.tg svg{width:20px;height:20px}.tg .sun{display:none}
"""

OUTCOMES = {"raised": ("other", "Raised the cap"), "said_no": ("other", "Said no"),
            "no_answer": ("other", "No answer"), "dont_contact": ("no_call", "Don't contact this merchant")}
OUTCOME_LABEL = {"no_call": "Don't call", "call_first": "Call first", "small_raise_only": "Small raise only",
                 "closed": "Closed", "other": "Other"}
PILL = {"call": "p-call", "check_capacity": "p-cap", "skip": "p-skip", "do_not_contact": "p-dnc"}
SIZE = {"A": "Larger merchant", "B": "Mid-size merchant", "C": "Smaller merchant", "D": "Small merchant"}

JS = r"""
(function(){
 var rows=[].slice.call(document.querySelectorAll('.row')),chips=[].slice.call(document.querySelectorAll('.chip[data-f]'));
 var q=document.getElementById('q'),none=document.getElementById('none'),nx=document.getElementById('next'),f='all';
 var nid=nx?nx.dataset.id:null;
 function apply(){
  var t=(q&&q.value||'').trim().toLowerCase(),showNext=!!nx&&f==='all'&&!t,n=0;
  if(nx)nx.hidden=!showNext;
  rows.forEach(function(r){var ok=(f==='all'||r.dataset.a===f)&&r.dataset.s.indexOf(t)>=0;r.hidden=!ok;if(ok)n++});
  chips.forEach(function(c){c.setAttribute('aria-pressed',c.dataset.f===f?'true':'false')});
  if(none)none.hidden=n>0;
 }
 chips.forEach(function(c){c.addEventListener('click',function(){f=c.dataset.f;apply()})});
 if(q)q.addEventListener('input',apply);
 window.addEventListener('hashchange',function(){window.scrollTo(0,0)});
 var pot=document.querySelector('.pot');
 if(pot&&!(window.matchMedia&&matchMedia('(prefers-reduced-motion:reduce)').matches)){
  var m=pot.textContent.match(/^(\D*)([\d,]+(?:\.\d+)?)$/);
  if(m){var end=parseFloat(m[2].replace(/,/g,'')),dec=(m[2].split('.')[1]||'').length,t0=null;
   (function step(t){if(!t0)t0=t;var k=Math.min((t-t0)/700,1),v=end*(1-Math.pow(1-k,3));
    pot.textContent=m[1]+v.toLocaleString('en-GB',{minimumFractionDigits:dec,maximumFractionDigits:dec});
    if(k<1)requestAnimationFrame(step);else pot.textContent=m[1]+m[2]})(performance.now());}}
 [].forEach.call(document.querySelectorAll('[data-act=search]'),function(a){a.addEventListener('click',function(ev){ev.preventDefault();
  if(location.hash)location.hash='';setTimeout(function(){window.scrollTo({top:0,behavior:'smooth'});if(q)q.focus()},60)})});
 var tg=document.getElementById('tg');
 if(tg)tg.addEventListener('click',function(){var d=document.documentElement,
  cur=d.dataset.theme||(matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light'),nx=cur==='dark'?'light':'dark';
  d.dataset.theme=nx;try{localStorage.setItem('theme',nx)}catch(e){}});
 apply();
})();
"""


def _initials(name):
    words = [w for w in str(name).split() if w.lower() not in ("the", "&", "and")] or [str(name)]
    return "".join(w[0] for w in words[:2]).upper()


def _done(c):
    return bool(c.get("mark"))


def render_row(c, up_next=False):
    mid, pos = e(c["merchant_id"]), c["net_gbp"] > 0
    status = c["mark"].get("reason") if _done(c) and c["mark"].get("mark") == "other" else c["action_label"]
    s = e(" ".join(str(c.get(k) or "") for k in ("merchant", "deal", "city")).lower())
    done = _done(c)
    tick = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>'
    return (f'<a class="row{" done" if done else ""}" href="#m-{mid}" data-id="{mid}" data-a="{e(c["action"])}" data-s="{s}">'
            f'<span class="av{" pos" if pos else ""}" aria-hidden="true">{tick if done else e(_initials(c["merchant"]))}</span>'
            f'<span class="txt"><span class="nm">{e(c["merchant"])}</span><span class="st">{"<strong class=up>Up next</strong> &middot; " if up_next else ""}{e(status)} &middot; {e(c["city"])}</span></span>'
            f'<span class="amt g{" pos" if pos else ""}">{e(gbp(c["net_gbp"]))}</span></a>')


def render_card(c, marker_id="", prev_id=None, next_id=None):
    mid, pos = e(c["merchant_id"]), c["net_gbp"] > 0
    rep_id = e(marker_id or c["rep_id"])
    m = c.get("mark")
    status = (m.get("reason") if m.get("mark") == "other" else OUTCOME_LABEL.get(m.get("mark"), m.get("mark"))) if m else c["action_label"]
    share = "n/a" if c["refund_share"] is None else f'{c["refund_share"] * 100:.1f}%'
    facts = "".join(f'<div><dt>{e(k)}</dt><dd>{e(v)}</dd></div>' for k, v in (
        ("Cap", c["cap"]), ("Sold out at", c["sold_out_time"]), ("Size", SIZE.get(c["band"], c["band"])),
        ("Tops up by itself", "yes" if c["auto_replenish"] else "no"), ("Refunds, 6 months", share),
        ("Rep", f'{c["rep"]} ({c["rep_id"]})')))
    flags = sorted(c["flags"], key=lambda f: f.get("date") or "", reverse=True)

    def quote(f):
        return (f'<strong>{e(FLAG_LABEL.get(f["flag"], f["flag"]))}</strong>: <span class="q">&ldquo;{e(f["quote"])}&rdquo;</span>'
                f'<small>{e(f["source"])}{", " + e(f["date"]) if f["date"] else ""}{" (" + e(f["id"]) + ")" if f["id"] else ""}'
                f'{" &middot; " + e(f["why"]) if f["why"] else ""}</small>')
    if flags:
        note = quote(flags[0])
    elif c.get("notes_read", True):
        note = '<span class="q">Nothing in the notes that changes the advice.</span>'
    else:
        note = '<span class="q">Notes not read yet for this merchant, so the advice above uses size and history only.</span>'
    more = ("<details><summary>More notes (" + str(len(flags) - 1) + ")</summary>" +
            "".join(f'<p class="note">{quote(f)}</p>' for f in flags[1:]) + "</details>") if len(flags) > 1 else ""
    markline = ""
    if m:
        when = m.get("marked_at") or m.get("updated_at") or m.get("created_at") or ""
        markline = (f'<div class="mark">Marked <strong>{e(m.get("mark"))}</strong> by {e(m.get("marked_by"))}'
                    f'{" on " + e(str(when)[:10]) if when else ""}: {e(m.get("reason"))}</div>')
    hidden = f'<input type="hidden" name="merchant_id" value="{mid}"><input type="hidden" name="rep" value="{e(marker_id)}">'
    if m:
        after = (f'<div class="saved"><strong>Saved: {e(status)}</strong><form method="post" action="/unmark">{hidden}'
                 f'<button type="submit" class="undo">Undo</button></form></div>')
    elif c["action"] != "do_not_contact":
        after = (f'<form class="outcome" method="post" action="/mark">{hidden}<input type="hidden" name="marked_by" value="{rep_id}">'
                 f'<div class="muted">After the call, tap what happened</div>'
                 f'<button type="submit" class="btn1" name="outcome" value="raised">Raised the cap</button>'
                 f'<div class="two"><button type="submit" class="btn2" name="outcome" value="said_no">Said no</button>'
                 f'<button type="submit" class="btn2" name="outcome" value="no_answer">No answer</button></div>'
                 f'<button type="submit" class="btn3" name="outcome" value="dont_contact">Don\'t contact this merchant</button></form>')
    else:
        after = ""
    current = m.get("mark") if m else None
    codes = "".join(f'<label><input type="radio" name="mark" value="{e(x)}" required{" checked" if x == current else ""}>'
                    f'<span>{e(OUTCOME_LABEL.get(x, x))}</span></label>' for x in MARK_CODES)
    markform = (f'<details><summary>Leave a note for next time</summary><form class="markform" method="post" action="/mark">{hidden}'
                f'<fieldset class="codes"><legend>What should happen next time?</legend>{codes}</fieldset>'
                f'<label class="l" for="r-{mid}">Why</label><textarea id="r-{mid}" name="reason" rows="3" required maxlength="500" '
                f'placeholder="What did they say? e.g. full till January"></textarea>'
                f'<label class="l" for="b-{mid}">Your rep id</label><input type="text" id="b-{mid}" name="marked_by" required maxlength="16" value="{rep_id}">'
                f'<button type="submit" class="btn1">Save note</button></form></details>')
    chev = lambda d: f'<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="{d}"/></svg>'
    pn = ""
    if prev_id or next_id:
        pn = ('<div class="pn">' + (f'<a class="btn2" href="#m-{e(prev_id)}">{chev("M15 18l-6-6 6-6")}Previous</a>' if prev_id else "<span></span>")
              + (f'<a class="btn2" href="#m-{e(next_id)}">Next{chev("M9 18l6-6-6-6")}</a>' if next_id else "<span></span>") + '</div>')
    return f"""<section class="detail" id="m-{mid}" aria-label="{e(c["merchant"])}">
<div class="dnav"><a class="back" href="#"><svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M15 18l-6-6 6-6"/></svg>All sold-outs</a>
<span class="pill {"p-done" if m else PILL.get(c["action"], "p-skip")}">{e(status)}</span></div>
<div><h2 class="g">{e(c["merchant"])}</h2><div class="muted">{e(c["deal"])} &middot; {e(c["city"])}</div></div>
<div><div class="big g{" pos" if pos else ""}">{e(gbp(c["net_gbp"]))}</div>
<div class="muted">per call, after your time. Likely {e(gbp(c["net_low"]))} to {e(gbp(c["net_high"]))}.</div></div>
<div class="advice">{e(c["why"])}</div>
{after}
{pn}
<dl class="facts">{facts}</dl>
<div class="note"><strong>Latest note</strong><br>{note}</div>{more}
{markline}{markform}
</section>"""


def render_page(cards, reps, rep="", today=None, message=None, error=None):
    today = today or {}
    shown = sorted((c for c in cards if not rep or c["rep_id"] == rep), key=lambda c: -c["net_gbp"])
    opts = '<option value="">All reps</option>' + "".join(
        f'<option value="{e(rid)}"{" selected" if rid == rep else ""}>{e(name)} ({e(rid)})</option>'
        for rid, name in sorted(reps.items(), key=lambda kv: kv[1] or ""))
    n = counts(shown)
    calls = [c for c in shown if c["action"] == "call"]
    todo = [c for c in calls if not _done(c)]
    made = len(calls) - len(todo)
    pot = sum(c["net_gbp"] for c in todo)
    pct = round(made / len(calls) * 100) if calls else 0
    best = todo[0] if todo else None
    nxt = ""
    if best:
        nxt = (f'<section class="next" id="next" data-id="{e(best["merchant_id"])}" aria-label="Next call">'
               f'<div class="hd"><span style="color:#1D4ED8;font-weight:600">Call this one next</span>'
               f'<span class="g" style="font-weight:700;font-size:22px">{e(gbp(best["net_gbp"]))}</span></div>'
               f'<div><h1 class="g">{e(best["merchant"])}</h1><div class="muted" style="margin-top:4px">{e(best["deal"])} &middot; {e(best["city"])}</div></div>'
               f'<div style="line-height:1.45">{e(best["why"])}</div>'
               f'<a class="cta" href="#m-{e(best["merchant_id"])}">Start this call</a></section>')
    chips = f'<button type="button" class="chip" data-f="all" aria-pressed="true">All: {len(shown)}</button>' + "".join(
        f'<button type="button" class="chip" data-f="{k}" aria-pressed="false">{e(lbl)}: {n.get(k, 0)}</button>' for k, lbl in
        (("call", "Call"), ("check_capacity", "Small raise"), ("skip", "Skip"), ("do_not_contact", "Don't contact")))
    msg = (f'<div class="msg ok" role="status">{e(message)}</div>' if message else "") + \
          (f'<div class="msg err" role="alert">{e(error)}</div>' if error else "")
    rows = "".join(render_row(c, best is not None and c is best) for c in shown)
    ids = [c["merchant_id"] for c in shown]
    details = "".join(render_card(c, rep, ids[i - 1] if i else None, ids[i + 1] if i + 1 < len(ids) else None)
                      for i, c in enumerate(shown))
    progress = f"{made} of {len(calls)} calls done"
    toggle = ('<button type="button" class="tg" id="tg" aria-label="Switch light and dark" title="Light / dark">'
              '<svg class="moon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>'
              '<svg class="sun" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg></button>')
    ic_list = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/></svg>'
    ic_call = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 1.9.7 2.8a2 2 0 0 1-.5 2.1L8.1 9.9a16 16 0 0 0 6 6l1.3-1.2a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.8.7a2 2 0 0 1 1.7 2z"/></svg>'
    ic_find = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg>'
    navbar = (f'<nav class="nav" aria-label="Main"><a class="n-list" href="#">{ic_list}List</a>'
              + (f'<a class="n-next" href="#m-{e(best["merchant_id"])}">{ic_call}Next call</a>' if best else "")
              + f'<a class="n-find" href="#" data-act="search">{ic_find}Search</a></nav>')
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Today's sold-outs</title><script id="theme">try{{var t=localStorage.getItem("theme");if(t)document.documentElement.dataset.theme=t}}catch(e){{}}</script><style>{CSS}</style></head>
<body><div class="home"><header class="top">
<div class="bar"><div style="font-weight:600">Today's sold-outs</div>
<div class="ctl"><form method="get" action="/"><select name="rep" aria-label="Choose a rep" onchange="this.form.submit()">{opts}</select>
<noscript><button type="submit">Show</button></noscript></form>{toggle}</div></div>
<div class="pot g">{e(gbp(pot))}</div>
<div style="margin-top:6px">still to win from {len(todo)} call{"" if len(todo) == 1 else "s"}</div>
<div class="track" role="img" aria-label="{e(progress)}"><div style="width:{pct}%"></div></div>
<div style="margin-top:8px;font-size:13px">{e(progress)} &middot; {e(today.get("date", ""))}, team time {e(today.get("team_time", ""))}</div>
</header>
<div class="stack">{nxt}{msg}
<input type="search" id="q" class="search" aria-label="Search merchant, deal or city" placeholder="Search merchant, deal or city">
<div class="chips" role="group" aria-label="Filter">{chips}</div>
<div class="list">{rows}<div id="none" class="empty" role="status"{" hidden" if shown else ""}>Nothing matches. Try another filter or rep.</div></div>
</div></div>
{details}
{navbar}
<footer>{e(FOOTER)}</footer><script id="ui">{JS}</script></body></html>"""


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
        mark, reason = f.get("mark"), f.get("reason")
        if f.get("outcome"):  # the one-tap buttons after a call
            if f["outcome"] not in OUTCOMES:
                return self.page(rep, error="Mark not saved: unknown outcome")
            mark, reason = OUTCOMES[f["outcome"]]
        try:
            if not mid:
                raise ValueError("merchant id missing")
            self.client.put_mark(mid, mark, reason, f.get("marked_by"))
        except (ValueError, ApiError) as ex:
            return self.page(rep, error=f"Mark not saved: {ex}")
        return 303, {"Location": "/?" + urlencode({"rep": rep, "saved": mid}) + f"#m-{mid}"}


    def unmark(self, form):
        f = {k: (v[0] if v else "") for k, v in form.items()}
        rep, mid = f.get("rep", ""), f.get("merchant_id", "").strip()
        try:
            if not mid:
                raise ValueError("merchant id missing")
            self.client.delete_mark(mid, "undo in rep tool")
        except (ValueError, ApiError) as ex:
            return self.page(rep, error=f"Undo failed: {ex}")
        return 303, {"Location": "/?" + urlencode({"rep": rep}) + f"#m-{mid}"}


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
            path = urlsplit(self.path).path
            if path not in ("/mark", "/unmark"):
                return self._send(404, "Not found", "text/plain")
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                return self._send(403, "Cross-site form post refused", "text/plain")
            n = min(int(self.headers.get("Content-Length") or 0), 10_000)
            form = parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
            status, out = app.mark(form) if path == "/mark" else app.unmark(form)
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
