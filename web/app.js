/* Rep tool, Gold design. One page, hash routes (#/home #/list #/m/<id> #/done #/results #/me).
   Everything a rep sees comes from /api/cards (money maths and quotes are made on the server).
   All text from the data goes through esc() before it reaches innerHTML. */
(function () {
  'use strict';
  var app = document.getElementById('app');
  var fx = document.createElement('div');
  fx.setAttribute('aria-hidden', 'true');
  fx.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:30;overflow:hidden';
  document.body.appendChild(fx);
  var calm = window.matchMedia && matchMedia('(prefers-reduced-motion:reduce)').matches;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function lsGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode: fine */ } }

  var P = {
    sparkle: '<path d="M11 4l1.8 5.2L18 11l-5.2 1.8L11 18l-1.8-5.2L4 11l5.2-1.8z"/><path d="M19 3v4M17 5h4"/>',
    bell: '<path d="M6 16v-5a6 6 0 0112 0v5l2 2H4z"/><path d="M10 21h4"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5"/>',
    call: '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 005 5L15 13l5 2v4a2 2 0 01-2 2A16 16 0 013 6a2 2 0 012-2"/>',
    note: '<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5M9 13h7M9 17h5"/>',
    chart: '<path d="M4 4v16h16"/><path d="M9 16v-5M13 16V8M17 16v-3"/>',
    back: '<path d="M14 6l-6 6 6 6"/>',
    more: '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
    filter: '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>',
    arrow: '<path d="M7 17L17 7M9 7h8v8"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    no: '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
    ban: '<circle cx="12" cy="12" r="9"/><path d="M6 6l12 12"/>',
    home: '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h5v-6h4v6h5V10"/>',
    people: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0113 0"/><path d="M16 5a3.5 3.5 0 010 6.5M18 14.5a6 6 0 013.5 5.5"/>',
    check: '<rect x="4" y="4" width="16" height="16" rx="4"/><path d="M8 12l3 3 5-6"/>',
    user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0116 0"/>',
    trophy: '<path d="M8 4h8v5a4 4 0 01-8 0zM8 6H5a3 3 0 003 4M16 6h3a3 3 0 01-3 4M12 13v4M8 20h8"/>',
    up: '<path d="M12 19V5M6 11l6-6 6 6"/>',
    coin: '<path d="M16 7a4 4 0 00-7 2c0 3 1 4 1 6 0 2-1 3-3 4h10M7 12h7"/>'
  };
  function ic(n, s) {
    s = s || 22;
    return '<svg width="' + s + '" height="' + s + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + P[n] + '</svg>';
  }

  var S = { data: null, loaded: 0, mode: 'loading', filter: 'All', query: '', rep: lsGet('rep') || '',
            cameFrom: '', sort: 'value', hideDone: false, sheet: '', kind: 'Can take more', draft: '', cap: 0, noteFor: null, calling: null, toast: null, sheetErr: '', busy: false };
  var prev = { view: null, sheet: '' };
  var toastTimer = null;

  // ---- data helpers
  function money(x) { return (x < 0 ? '-£' : '£') + Math.abs(x).toFixed(2); }
  function initials(n) {
    var w = String(n || '').split(/\s+/).filter(function (x) { return x && !/^(the|and|&)$/i.test(x); });
    return (w.slice(0, 2).map(function (x) { return x.charAt(0); }).join('') || '?').toUpperCase();
  }
  function mine(c) { return !S.rep || c.rep_id === S.rep; }
  function cards() { return S.data ? S.data.cards.filter(mine) : []; }
  function byValue(a, b) { return b.value - a.value; }
  function todo() { return cards().filter(function (c) { return c.group === 'Call' && !c.logged; }).sort(byValue); }
  function done() { return cards().filter(function (c) { return c.logged; }); }
  function maxVal() { var m = 0; cards().forEach(function (c) { if (c.value > m) m = c.value; }); return m; }
  function pct(c) { var m = maxVal(); return m > 0 && c.value > 0 ? Math.round(c.value / m * 100) : 0; }
  function find(id) { return (S.data ? S.data.cards : []).filter(function (c) { return c.id === id; })[0]; }
  function repName() {
    if (!S.rep || !S.data) return '';
    var r = S.data.reps.filter(function (x) { return x.id === S.rep; })[0];
    return r ? r.name : '';
  }
  function greeting() { var h = new Date().getHours(); return h < 12 ? 'Good Morning' : h < 18 ? 'Good Afternoon' : 'Good Evening'; }
  function updated() {
    var m = Math.floor((Date.now() - S.loaded) / 60000);
    return m < 1 ? 'Updated just now' : 'Updated ' + m + ' min ago';
  }
  function when(iso) {
    var d = new Date(iso);
    return isNaN(d) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }

  // ---- routing
  function route() {
    var p = location.hash.replace(/^#\/?/, '').split('/');
    if (p[0] === 'm' && p[1]) return { v: 'detail', id: decodeURIComponent(p[1]) };
    return { v: ['home', 'list', 'done', 'results', 'me'].indexOf(p[0]) >= 0 ? p[0] : 'home' };
  }
  function go(h) {
    var t = '#/' + h;
    if (location.hash === t) render(); else location.hash = t;
  }
  function openMerchant(id) {
    if (route().v !== 'detail') S.cameFrom = location.hash || '#/home';
    var t = '#/m/' + encodeURIComponent(id);
    if (location.hash === t) render(); else location.hash = t;
  }

  // ---- shared pieces
  function goBack() {
    var t = S.cameFrom || '#/list';
    S.cameFrom = '';
    if (location.hash === t) render(); else location.hash = t;
  }
  function topbar(title, backTo, bare) {
    return '<div class="bar">' + (backTo ? '<button class="circ" aria-label="Back" data-act="' + (backTo === 'back' ? 'back' : 'go') + '" data-to="' + backTo + '">' + ic('back') + '</button>' : '<span class="circ" style="visibility:hidden" aria-hidden="true"></span>') +
      '<h1>' + esc(title) + '</h1>' + (bare ? '<span class="circ" style="visibility:hidden" aria-hidden="true"></span>' : '<button class="circ" aria-label="More options" data-act="menu">' + ic('more') + '</button>') + '</div>';
  }
  function anim(view) { return calm || prev.view === view ? '' : (view === 'detail' ? ' push' : ' fade'); }

  // ---- screens
  function home() {
    var nx = todo()[0], list = todo(), n = done().length;
    var waiting = list.reduce(function (t, c) { return t + c.value; }, 0);
    var first = S.rep ? repName().split(' ')[0] : 'Team';
    var card;
    if (nx) {
      card = '<section class="card nextcard" aria-label="Next call"><div class="row1"><span class="pill">' + ic('sparkle', 14) + ' Next call</span><span class="upd">' + esc(updated()) + '</span></div>' +
        '<span class="ghost" aria-hidden="true">' + ic('sparkle', 62) + '</span>' +
        '<h2>Call ' + esc(nx.name) + ' today</h2><p>' + esc(nx.deal) + ' · a call here is worth ' + esc(money(nx.value)) + ' and it sold out at ' + esc(nx.time) + '.</p>' +
        '<div class="btns"><button class="btn gold" data-act="callnow" data-id="' + esc(nx.id) + '">' + ic('call', 19) + ' Start call</button>' +
        '<button class="btn out" data-act="open" data-id="' + esc(nx.id) + '">View deal</button></div></section>';
    } else {
      card = '<section class="card nextcard" aria-label="Next call"><div class="row1"><span class="pill">' + ic('trophy', 14) + ' All done</span><span class="upd">' + esc(updated()) + '</span></div>' +
        '<h2>No calls left today</h2><p>Every merchant worth a call has a result. Check Merchants for the rest.</p></section>';
    }
    return '<div class="screen home' + anim('home') + '">' +
      '<div class="who"><span class="avatar" aria-hidden="true">' + esc(S.rep ? initials(repName()) : 'All') + '</span>' +
      '<span class="txt"><span class="hello">' + ic('sun', 14) + ' ' + greeting() + '</span><span class="first">' + esc(first) + '</span></span>' +
      '<button class="circ" aria-label="Next call details" data-act="insights">' + ic('sparkle') + '</button>' +
      '<button class="circ" aria-label="Done today" data-act="go" data-to="done">' + ic('bell') + (n ? '<span class="dot" aria-hidden="true"></span>' : '') + '</button></div>' +
      '<h1 class="headline">Ready to win some<br><span>calls today?</span></h1>' + card +
      '<div class="sect"><h2>Today\'s Overview</h2><button data-act="go" data-to="list">See all</button></div>' +
      '<div class="grid2"><div class="stat"><div class="top"><span class="ico">' + ic('call', 20) + '</span></div><div class="n">' + n + '</div><div class="l">Calls made</div>' +
      '<div class="foot"><span class="t"><span class="up">' + ic('up', 12) + '</span>' + list.length + ' still to call</span><span class="go">' + ic('arrow', 12) + '</span></div></div>' +
      '<div class="stat"><div class="top"><span class="ico">' + ic('coin', 20) + '</span></div><div class="n">' + esc(money(waiting)) + '</div><div class="l">Value waiting</div>' +
      '<div class="foot"><span class="t"><span class="up">' + ic('up', 12) + '</span>' + (nx ? 'Top ' + esc(money(nx.value)) : 'All done') + '</span><span class="go">' + ic('arrow', 12) + '</span></div></div></div>' +
      '<h2 style="margin:4px 0 0;font-size:19px;font-weight:500">Quick Actions</h2>' +
      '<div class="grid2"><button class="quick" data-act="quicknote">' + ic('note', 19) + ' Add note</button><button class="quick" data-act="go" data-to="results">' + ic('chart', 19) + ' Results</button></div>' +
      '<p class="footnote">' + esc(S.data.footer) + '</p></div>';
  }

  function chipsHtml() {
    var all = cards(), names = ['All', 'Call', 'Small raise', 'Skip'];
    if (all.some(function (c) { return c.group === "Don't contact"; })) names.push("Don't contact");
    return names.map(function (n) {
      var on = S.filter === n, k = all.filter(function (c) { return n === 'All' || c.group === n; }).length;
      return '<button class="chip" data-act="filter" data-f="' + esc(n) + '" aria-pressed="' + on + '">' + esc(n) + '<b>' + k + '</b></button>';
    }).join('');
  }
  var SORTS = { value: 'Value', time: 'Sold out time', name: 'Name' };
  function pressChips() {
    [].forEach.call(document.querySelectorAll('#chips .chip'), function (b) { b.setAttribute('aria-pressed', String(b.dataset.f === S.filter)); });
  }
  function visible() {
    var q = S.query.trim().toLowerCase();
    var l = cards().filter(function (c) {
      return (S.filter === 'All' || c.group === S.filter) && (c.name + ' ' + c.city + ' ' + c.deal).toLowerCase().indexOf(q) >= 0;
    }).filter(function (c) { return !(S.hideDone && c.logged); }).sort(S.sort === 'name' ? function (a, b) { return a.name.localeCompare(b.name); } : S.sort === 'time' ? function (a, b) { return a.time < b.time ? -1 : a.time > b.time ? 1 : 0; } : byValue);
    return l;
  }
  function mlistCount() { return visible().length; }
  function mlist() {
    var l = visible();
    if (!l.length) return '<div class="empty" role="status">Nothing matches. Try another filter or rep.</div>';
    return l.map(function (c) {
      var p = pct(c);
      return '<article class="m" data-act="open" data-id="' + esc(c.id) + '" tabindex="0" role="link" aria-label="' + esc(c.name) + '">' +
        '<div class="head"><span class="av" aria-hidden="true">' + esc(initials(c.name)) + '</span><span class="tx"><span class="nm">' + esc(c.name) + '</span><span class="sub">' + esc(c.deal) + '</span></span>' +
        '<button class="circ line" aria-label="Open ' + esc(c.name) + '" data-act="open" data-id="' + esc(c.id) + '">' + ic('arrow', 18) + '</button></div>' +
        '<div class="val"><span><span class="l">Per call</span><span class="n">' + esc(money(c.value)) + '</span></span><span class="pill">' + esc(c.status || c.group) + '</span></div>' +
        '<div class="prio"><span>Priority</span><span class="tr"><i style="width:' + p + '%"></i></span><span class="p">' + p + '%</span></div>' +
        '<div class="foot">' + ic('clock', 15) + '<span class="t">Sold out at ' + esc(c.time) + '</span>' +
        '<button class="circ line" aria-label="Add note for ' + esc(c.name) + '" data-act="notefor" data-id="' + esc(c.id) + '">' + ic('note', 18) + '</button>' +
        '<button class="circ gold" aria-label="Start call with ' + esc(c.name) + '" data-act="callnow" data-id="' + esc(c.id) + '">' + ic('call', 18) + '</button></div></article>';
    }).join('');
  }
  function list() {
    var all = cards(), waiting = todo().reduce(function (t, c) { return t + c.value; }, 0);
    return '<div class="screen' + anim('list') + '">' + topbar('Merchants', '') +
      '<div class="search"><label><span aria-hidden="true">' + ic('search', 20) + '</span><input type="search" id="q" aria-label="Search merchants" placeholder="Search merchants or deals" value="' + esc(S.query) + '"></label>' +
      '<button class="circ dark" aria-label="Sort and filter" data-act="filtersheet">' + ic('filter') + '</button></div>' +
      '<div class="tiles"><div class="tile"><div class="l">Sold out</div><div class="n">' + all.length + '</div></div>' +
      '<div class="tile gold"><div class="l">Waiting</div><div class="n">' + esc(money(waiting)) + '</div></div>' +
      '<div class="tile"><div class="l">Done</div><div class="n">' + done().length + '</div></div></div>' +
      '<div class="sect"><h2>Filter by Advice</h2><span>Sort: ' + esc(SORTS[S.sort]) + '</span></div>' +
      '<div class="chips" id="chips">' + chipsHtml() + '</div><div id="mlist">' + mlist() + '</div></div>';
  }

  function detail(c) {
    var p = pct(c), fl = c.flags[0], more = c.flags.slice(1);
    var sec = '';
    if (fl) {
      sec = '<section class="card flag" aria-label="What the notes say"><span class="pill">' + esc(fl.label) + '</span><p>“' + esc(fl.quote) + '”</p>' +
        '<div class="src">' + esc(fl.source) + (fl.date ? ' · ' + esc(fl.date) : '') + (fl.why ? ' · ' + esc(fl.why) : '') + '</div>' +
        '<div class="ask"><span>' + (fl.answer ? 'Thanks, you said ' + esc(fl.answer) : 'Is this right?') + '</span>' +
        '<button class="yn" data-act="ans" data-id="' + esc(c.id) + '" data-i="0" data-a="yes" aria-pressed="' + (fl.answer === 'yes') + '">Yes</button>' +
        '<button class="yn" data-act="ans" data-id="' + esc(c.id) + '" data-i="0" data-a="no" aria-pressed="' + (fl.answer === 'no') + '">No</button></div>' +
        (more.length ? '<details class="more"><summary>More from the notes (' + more.length + ')</summary>' + more.map(function (f) {
          return '<p>“' + esc(f.quote) + '” <span class="muted">' + esc(f.source) + (f.date ? ', ' + esc(f.date) : '') + '</span></p>';
        }).join('') + '</details>' : '') + '</section>';
    } else if (!c.notes_read) {
      sec = '<section class="card"><p class="muted">Notes not read yet for this merchant, so the advice above uses size and history only.</p></section>';
    }
    var tl = [{ t: 'Cap set at ' + c.cap, g: 'Team', s: 'Before today' }, { t: 'Deal sold out', g: 'System', s: 'Today · ' + c.time }];
    if (fl) tl.push({ t: '“' + fl.quote + '”', g: fl.source || 'Notes', s: fl.date });
    (c.notes || []).forEach(function (n) { tl.push({ t: n.kind + ': ' + n.text, g: 'Note', s: 'By ' + n.by + ' · ' + when(n.at) }); });
    if (c.mark) tl.push({ t: c.status + (c.mark.reason && c.mark.reason !== c.status ? ' (' + c.mark.reason + ')' : ''), g: 'Call', s: 'Logged by ' + c.mark.by + (c.mark.at ? ' · ' + when(c.mark.at) : '') });
    var calling = S.calling === c.id;
    var act = function (cls, a, i, l) { return '<button class="act ' + cls + '" data-act="' + a + '" data-id="' + esc(c.id) + '">' + ic(i) + '<span>' + l + '</span></button>'; };
    return '<div class="push has-dock" style="min-height:100dvh"><div class="screen" style="min-height:0;padding-bottom:24px">' + topbar('Merchant Details', 'back') +
      '<section class="card profile"><div class="top"><span class="big" aria-hidden="true">' + esc(initials(c.name)) + '</span><span><span class="nm">' + esc(c.name) + '</span>' +
      '<span class="muted" style="font-size:13px">' + esc(c.deal) + ' · ' + esc(c.city) + '</span><span class="pills"><span class="pill">' + esc(c.status || c.group) + '</span><span class="pill line">Sold out</span></span></span></div>' +
      '<div class="two"><div><div class="l">Per call</div><div class="n">' + esc(money(c.value)) + '</div></div><div><div class="l">Cap today</div><div class="n">' + esc(c.cap) + '</div></div></div>' +
      '<div class="prow"><span>Call priority</span><b>' + p + '%</b></div><div class="bar7"><i style="width:' + p + '%"></i></div>' +
      '<p class="advice">' + esc(c.advice) + ' Likely worth ' + esc(money(c.low)) + ' to ' + esc(money(c.high)) + '.</p></section>' +
      '<div class="acts">' + act('hi', 'call', 'call', calling ? 'Calling…' : 'Call') + act('', 'notefor', 'note', 'Note') + act('', 'sayno', 'no', 'Said no') + act('', 'ban', 'ban', 'Don’t call') + '</div>' +
      (calling ? '<p class="callnote">The data pack has no phone numbers, so this can’t dial for you. Call from your phone, then tap what happened.</p>' : '') +
      sec + '<div class="sect"><h2>Deal Progress</h2><span>' + (c.logged ? 'Called' : 'Ready to call') + '</span></div>' +
      '<ol class="tl">' + tl.map(function (r) { return '<li><i></i><u></u><div class="r"><span>' + esc(r.t) + '</span><span>' + esc(r.g) + '</span></div><div class="s">' + esc(r.s) + '</div></li>'; }).join('') + '</ol>' +
      '<p class="footnote">' + esc(S.data.footer) + '</p></div>' +
      '<div class="dock"><button class="btn gold" data-act="agree" data-id="' + esc(c.id) + '">' + ic('trophy', 20) + ' ' + (c.status === 'Agreed' ? 'Agreed' + (c.agreed_cap ? ' · cap ' + c.agreed_cap : '') : 'Mark agreed') + '</button>' +
      (c.logged ? '<button class="btn out" data-act="undo" data-id="' + esc(c.id) + '">Undo</button>' : '<button class="btn out" data-act="noanswer" data-id="' + esc(c.id) + '">' + ic('call', 20) + ' No answer</button>') + '</div></div>';
  }

  function doneV() {
    var l = done();
    return '<div class="screen' + anim('done') + '">' + topbar('Done Today', '') +
      (l.length ? l.map(function (c) {
        return '<button class="doneitem" data-act="open" data-id="' + esc(c.id) + '"><span class="w">' + esc(c.name) + '</span><span class="pill">' + esc(c.status) + '</span></button>';
      }).join('') : '<div class="empty">No calls logged yet.</div>') + '</div>';
  }
  function results() {
    var agreed = done().filter(function (c) { return c.status === 'Agreed'; }).length;
    return '<div class="screen' + anim('results') + '">' + topbar('Results', '') +
      '<div class="grid2"><div class="stat"><div class="n" style="margin-top:0">' + done().length + '</div><div class="l">Calls made</div></div>' +
      '<div class="stat"><div class="n" style="margin-top:0">' + agreed + '</div><div class="l">Agreed</div></div></div>' +
      '<div class="card"><h2 style="font-size:17px;font-weight:500">Measured result</h2><p class="muted" style="margin-top:8px;line-height:1.5">' +
      'Whether calls really add money is measured, not guessed: merchants that get a call are compared with merchants held back, on 30-day gross profit. ' +
      'That readout is due Mon 14 Jun 2027. Until then the £ figures are estimates.</p></div></div>';
  }
  function meV() {
    var reps = [{ id: '', name: 'All reps' }].concat(S.data.reps);
    return '<div class="screen' + anim('me') + '">' + topbar('Who is calling?', '', true) + reps.map(function (r) {
      return '<button class="rep" data-act="pickrep" data-id="' + esc(r.id) + '" aria-pressed="' + (S.rep === r.id) + '">' + esc(r.name) + '</button>';
    }).join('') + '</div>';
  }
  function loadingV() {
    return '<div class="screen" aria-label="Loading"><div class="sk" style="height:52px;width:60%"></div><div class="sk" style="height:74px"></div><div class="sk" style="height:210px"></div><div class="sk" style="height:170px"></div><div class="sk" style="height:120px"></div></div>';
  }
  function errorV() {
    return '<div class="screen centre fade"><h1>Couldn’t load today’s list</h1><p class="muted" style="line-height:1.5">Your saved notes are safe. Try again in a moment.</p>' +
      '<button class="btn gold big" data-act="retry">Try again</button></div>';
  }
  function offlineV() {
    return '<div class="screen fade"><h1 style="margin:6px 0;text-align:center;font-size:19px;font-weight:500">Today</h1>' +
      '<div class="offline" role="status"><span><b>No signal</b><small>Showing the last saved list</small></span><button data-act="retry">Retry</button></div>' +
      S.data.cards.filter(mine).sort(byValue).map(function (c) {
        return '<div class="doneitem" style="cursor:default"><span class="w">' + esc(c.name) + '</span><span>' + esc(money(c.value)) + '</span></div>';
      }).join('') + '</div>';
  }

  function navHtml(v) {
    var t = function (to, i, l, s) { return '<button aria-label="' + l + '" data-act="go" data-to="' + to + '"' + (v === to ? ' aria-current="page"' : '') + '>' + ic(i) + '</button>'; };
    return '<nav class="nav" aria-label="Main">' + t('home', 'home', 'Home', 'Home') + t('list', 'people', 'Merchants', 'Merchants') + t('done', 'check', 'Done today', 'Done') + t('results', 'chart', 'Results', 'Results') + t('me', 'user', 'Choose rep', 'Rep') + '</nav>';
  }

  // ---- sheets and toast
  function sheetHtml() {
    var cls = S.sheet === prev.sheet || calm ? '' : ' up', c;
    if (S.sheet === 'note') {
      c = find(S.noteFor);
      return '<div class="scrim" data-act="scrim"><div class="sheet' + cls + '" role="dialog" aria-label="Note"><h2>Note for ' + esc(c ? c.name : '') + '</h2>' +
        '<div class="kinds">' + S.data.kinds.map(function (k) { return '<button class="kind" data-act="kind" data-k="' + esc(k) + '" aria-pressed="' + (S.kind === k) + '">' + esc(k) + '</button>'; }).join('') + '</div>' +
        '<input type="text" id="draft" aria-label="Note" placeholder="What did you learn?" maxlength="500" value="' + esc(S.draft) + '">' +
        (S.sheetErr ? '<p class="formerr" role="alert">' + esc(S.sheetErr) + '</p>' : '') +
        '<div class="btns"><button class="btn gold big" data-act="savenote"' + (S.busy ? ' disabled' : '') + '>Save note</button><button class="btn out big" data-act="close">Cancel</button></div></div></div>';
    }
    if (S.sheet === 'filter') {
      return '<div class="scrim" data-act="scrim"><div class="sheet' + cls + '" role="dialog" aria-label="Sort and filter"><h2>Sort and filter</h2>' +
        '<div class="kinds">' + Object.keys(SORTS).map(function (k) { return '<button class="kind" data-act="sort" data-k="' + k + '" aria-pressed="' + (S.sort === k) + '">' + esc(SORTS[k]) + '</button>'; }).join('') + '</div>' +
        '<div class="kinds"><button class="kind" data-act="hidedone" aria-pressed="' + S.hideDone + '">Hide merchants already called</button></div>' +
        '<div class="btns"><button class="btn gold big" data-act="close">Show ' + mlistCount() + ' merchants</button><button class="btn out big" data-act="clear">Reset</button></div></div></div>';
    }
    if (S.sheet === 'menu') {
      return '<div class="scrim" data-act="scrim"><div class="sheet' + cls + '" role="dialog" aria-label="Options"><h2>Options</h2>' +
        '<button class="rep" data-act="go" data-to="me">Choose who is calling' + (repName() ? ' (' + esc(repName()) + ')' : '') + '</button>' +
        '<button class="rep" data-act="refresh">Refresh the list</button>' +
        '<button class="rep" data-act="close">Close</button></div></div>';
    }
    if (S.sheet === 'cap') {
      c = find(route().id);
      return '<div class="scrim" data-act="scrim"><div class="sheet' + cls + '" role="dialog" aria-label="New cap"><h2>New cap for ' + esc(c ? c.name : '') + '</h2>' +
        '<div class="stepper"><button class="circ" aria-label="Lower cap" data-act="capdown">−</button><b>' + S.cap + '</b><button class="circ" aria-label="Raise cap" data-act="capup">+</button></div>' +
        (S.sheetErr ? '<p class="formerr" role="alert">' + esc(S.sheetErr) + '</p>' : '') +
        '<div class="btns"><button class="btn gold big" data-act="savecap"' + (S.busy ? ' disabled' : '') + '>Save new cap</button><button class="btn out big" data-act="close">Cancel</button></div></div></div>';
    }
    if (S.sheet === 'saved') {
      c = find(route().id);
      var nx = todo().filter(function (x) { return !c || x.id !== c.id; })[0];
      return '<div class="scrim" data-act="scrim"><div class="sheet saved' + cls + '" role="dialog" aria-label="Saved"><span class="badge">' + ic('trophy', 34) + '</span><h2>Saved</h2>' +
        '<p>' + esc(c ? c.name : '') + ' · new cap ' + S.cap + '</p>' +
        (nx ? '<button class="btn gold big" style="width:100%" data-act="open" data-id="' + esc(nx.id) + '">Next: ' + esc(nx.name) + '</button>' : '') +
        '<button class="btn big" style="width:100%;margin-top:8px;background:transparent" data-act="go" data-to="home">Back to home</button></div></div>';
    }
    return '';
  }
  function toastHtml() {
    if (!S.toast) return '';
    return '<div class="toast' + (S.toast.err ? ' err' : '') + '" role="status">' + esc(S.toast.msg) +
      (S.toast.undo ? '<button data-act="undo" data-id="' + esc(S.toast.undo) + '">Undo</button>' : '') + '</div>';
  }
  function say(msg, undo, err) {
    S.toast = { msg: msg, undo: undo || null, err: !!err };
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { S.toast = null; render(); }, 6000);
    render();
  }

  // ---- render
  function render() {
    var r = route(), view = r.v, y = window.scrollY, html;
    if (S.mode === 'loading') html = loadingV();
    else if (S.mode === 'error') html = errorV();
    else if (S.mode === 'offline') html = offlineV();
    else {
      var c = view === 'detail' ? find(r.id) : null;
      if (view === 'detail' && !c) { go('home'); return; }
      html = view === 'home' ? home() : view === 'list' ? list() : view === 'detail' ? detail(c) : view === 'done' ? doneV() : view === 'results' ? results() : meV();
      if (view !== 'detail') html += navHtml(view);
      html += sheetHtml() + toastHtml();
    }
    app.innerHTML = html;
    window.scrollTo(0, prev.view === view ? y : 0);
    prev.view = view; prev.sheet = S.sheet;
  }

  // ---- talking to the server
  function post(path, body) {
    return fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) throw new Error(j.error || 'Not saved'); return j; });
    });
  }
  function load(quiet) {
    if (!quiet) { S.mode = 'loading'; render(); }
    return fetch('/api/cards', { cache: 'no-store' }).then(function (r) {
      return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || 'Could not load'); return j; });
    }).then(function (d) {
      S.data = d; S.loaded = Date.now(); S.mode = '';
      lsSet('cards-cache', JSON.stringify(d));
      render();
    }).catch(function (e) {
      if (quiet && S.data) { say('Couldn’t refresh: ' + e.message, null, true); return; }
      var cached = null; try { cached = JSON.parse(lsGet('cards-cache') || 'null'); } catch (x) { cached = null; }
      if (cached) { S.data = cached; S.mode = 'offline'; } else { S.mode = 'error'; }
      render();
    });
  }
  function act(body, okMsg, undoId, then) {
    if (S.busy) return;
    S.busy = true;
    return post(body.path, body.data).then(function () {
      S.busy = false; S.sheetErr = '';
      return load(true).then(function () { if (then) then(); else say(okMsg, undoId); });
    }).catch(function (e) {
      S.busy = false;
      if (S.sheet) { S.sheetErr = e.message; render(); } else say(e.message, null, true);
    });
  }
  function log(id, outcome, label) {
    act({ path: '/api/mark', data: { merchant_id: id, rep: S.rep, outcome: outcome } }, 'Logged: ' + label, id);
  }

  // ---- events
  app.addEventListener('click', function (e) {
    var t = e.target.closest('[data-act]');
    if (!t) return;
    if (t.dataset.act === 'scrim' && e.target !== t) return;
    var a = t.dataset.act, id = t.dataset.id, c = id ? find(id) : null;
    if (a !== 'scrim') e.stopPropagation();
    switch (a) {
      case 'back': S.sheet = ''; S.calling = null; goBack(); break;
      case 'go': S.sheet = ''; S.calling = null; go(t.dataset.to); break;
      case 'open': S.sheet = ''; S.calling = null; openMerchant(id); break;
      case 'insights': var nx = todo()[0]; if (nx) openMerchant(nx.id); else go('list'); break;
      case 'callnow': S.calling = id; openMerchant(id); break;
      case 'call': S.calling = S.calling === id ? null : id; render(); break;
      case 'filter': S.filter = t.dataset.f; pressChips(); document.getElementById('mlist').innerHTML = mlist(); break;
      case 'filtersheet': S.sheet = 'filter'; render(); break;
      case 'menu': S.sheet = 'menu'; render(); break;
      case 'refresh': S.sheet = ''; load(); break;
      case 'sort': S.sort = t.dataset.k; render(); break;
      case 'hidedone': S.hideDone = !S.hideDone; render(); break;
      case 'clear': S.filter = 'All'; S.query = ''; S.sort = 'value'; S.hideDone = false; render(); break;
      case 'quicknote': var n1 = todo()[0]; if (n1) { S.noteFor = n1.id; S.sheet = 'note'; S.draft = ''; S.sheetErr = ''; render(); } else say('No call to add a note to right now.'); break;
      case 'notefor': S.noteFor = id; S.sheet = 'note'; S.draft = ''; S.sheetErr = ''; render(); break;
      case 'kind': S.draft = (document.getElementById('draft') || {}).value || S.draft; S.kind = t.dataset.k; render(); break;
      case 'savenote':
        S.draft = (document.getElementById('draft') || {}).value || '';
        if (!S.draft.trim()) { S.sheetErr = 'Write what you learned.'; render(); break; }
        act({ path: '/api/note', data: { merchant_id: S.noteFor, rep: S.rep, kind: S.kind, text: S.draft } }, '', null, function () { S.sheet = ''; S.draft = ''; say('Note saved'); });
        break;
      case 'close': case 'scrim': S.sheet = ''; S.sheetErr = ''; render(); break;
      case 'sayno': log(id, 'said_no', 'Said no'); break;
      case 'noanswer': log(id, 'no_answer', 'No answer'); break;
      case 'ban': log(id, 'dont_contact', 'Don’t contact'); break;
      case 'undo': act({ path: '/api/unmark', data: { merchant_id: id } }, 'Undone'); break;
      case 'agree': S.cap = Number(c.agreed_cap || (Number(c.cap) + 20)); S.sheet = 'cap'; S.sheetErr = ''; render(); break;
      case 'capdown': var cur = find(route().id); S.cap = Math.max(Number(cur.cap), S.cap - 5); render(); break;
      case 'capup': S.cap += 5; render(); break;
      case 'savecap':
        var cc = find(route().id);
        act({ path: '/api/mark', data: { merchant_id: cc.id, rep: S.rep, outcome: 'raised', cap: S.cap } }, '', null, function () { S.sheet = 'saved'; render(); });
        break;
      case 'ans':
        var f = c && c.flags[Number(t.dataset.i)];
        if (f) { f.answer = t.dataset.a; render(); post('/api/answer', { merchant_id: id, quote: f.quote, answer: t.dataset.a }).catch(function (x) { say(x.message, null, true); }); }
        break;
      case 'pickrep': S.rep = id; lsSet('rep', id); go('home'); break;
      case 'retry': load(); break;
    }
  });
  app.addEventListener('input', function (e) {
    if (e.target.id === 'q') { S.query = e.target.value; document.getElementById('mlist').innerHTML = mlist(); }
    else if (e.target.id === 'draft') { S.draft = e.target.value; }
  });
  app.addEventListener('keydown', function (e) {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.matches && e.target.matches('article.m')) { e.preventDefault(); e.target.click(); }
  });
  document.addEventListener('click', function (e) {
    if (calm) return;
    var s = document.createElement('span');
    s.className = 'tap';
    s.style.left = (e.clientX - 18) + 'px'; s.style.top = (e.clientY - 18) + 'px';
    fx.appendChild(s);
    setTimeout(function () { if (s.parentNode) s.parentNode.removeChild(s); }, 460);
  }, true);
  var x0 = 0;
  app.addEventListener('touchstart', function (e) { x0 = e.touches[0].clientX; }, { passive: true });
  app.addEventListener('touchend', function (e) {
    if (route().v === 'detail' && !S.sheet && e.changedTouches[0].clientX - x0 > 80) goBack();
  }, { passive: true });
  window.addEventListener('hashchange', render);
  window.addEventListener('online', function () { if (S.mode === 'offline') load(); });

  load();
})();
