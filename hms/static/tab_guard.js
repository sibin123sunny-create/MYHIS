/* Per-tab sign-in (21 Dec). Every tab of a signed-in browser needs its own tab key, kept only in that tab
   (sessionStorage). A tab opened by pasting an address, a duplicated tab, or a tab with a key from an earlier sign-in
   is sent to the sign-in page; the page stays hidden until the check passes. Tabs the HIS opens itself (print pages,
   links with target="_blank": see common.js, rel="opener") inherit the key of the tab that opened them.
   Duplicates are found with a BroadcastChannel: a tab whose key another open tab already uses, and that was not
   opened by that tab, is a duplicate. The server also refuses forms and script calls without a valid tab key. */
(function () {
  var html = document.documentElement, cfg = document.querySelector('meta[name="hms-tab"]');
  if (!cfg) return;
  var KEY = 'hmsTab', store = null;
  try { store = window.sessionStorage; } catch (e) { store = null; }
  var fresh = cfg.getAttribute('data-new');
  if (fresh && store) store.setItem(KEY, fresh);
  var tok = store ? store.getItem(KEY) : null;
  function show() { html.classList.add('tab-ok'); }
  function fail() {
    if (store) store.removeItem(KEY);
    var next = location.pathname + location.search;
    location.replace(cfg.getAttribute('data-login') + '?tab=1&next=' + encodeURIComponent(next));
  }
  if (!tok) { fail(); return; }
  window.hmsTabToken = tok;
  var me = Math.random().toString(36).slice(2), dup = false, ch = null;
  if ('BroadcastChannel' in window) {
    ch = new BroadcastChannel('hms-tab');
    ch.onmessage = function (e) {
      var d = e.data || {};
      if (d.q === tok && d.me !== me) ch.postMessage({ a: tok, to: d.me });
      else if (d.a === tok && d.to === me) dup = true;
    };
  }
  var ask = !!ch && !fresh && !window.opener;
  if (ask) ch.postMessage({ q: tok, me: me });
  var check = fetch(cfg.getAttribute('data-check'), {
    credentials: 'same-origin',
    headers: { 'Accept': 'application/json', 'X-CSRF-Token': cfg.getAttribute('data-csrf') || '', 'X-Tab-Token': tok }
  }).then(function (r) {
    if (r.status === 403) return { ok: false };
    return r.ok ? r.json() : { ok: true };       // server trouble: don't lock everyone out; the server still checks
  }).catch(function () { return { ok: true }; });
  var wait = new Promise(function (res) { setTimeout(res, ask ? 150 : 0); });
  Promise.all([check, wait]).then(function (v) { if (dup || !v[0].ok) fail(); else show(); });
})();
