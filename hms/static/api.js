/* Calls to the application's JSON endpoints (API.md 5 and 7).
   hmsJSON(url) resolves with the data, or rejects with an Error whose message is meant for the user:
   the server's {"ok": false, "error": "..."} text, or a generic line when the network or server failed. */
(function () {
  /* Every script call carries this login's token (the page's csrf-token meta): the server refuses calls without it. */
  function hmsHeaders(extra) {
    var m = document.querySelector('meta[name="csrf-token"]'), h = { 'Accept': 'application/json', 'X-CSRF-Token': m ? m.content : '' };
    if (window.hmsTabToken) h['X-Tab-Token'] = window.hmsTabToken;
    var f = document.querySelector('meta[name="hms-facility"]'); if (f) h['X-Facility'] = f.content;
    for (var k in (extra || {})) h[k] = extra[k];
    return h;
  }
  function hmsJSON(url) {
    return fetch(url, { headers: hmsHeaders(), credentials: 'same-origin' })
      .catch(function () { throw new Error(hmsT('Could not reach the server. Check the connection and try again.')); })
      .then(function (r) {
        return r.json().catch(function () { return null; }).then(function (data) {
          if (r.ok && data !== null) return data;
          var msg = data && data.error ? data.error : hmsT('Something went wrong. Reload the page and try again.') + ' (' + r.status + ')';
          var err = new Error(msg); err.status = r.status; throw err;
        });
      });
  }
  /* Show an error line inside a result list or box (text only, never HTML). */
  function hmsShowError(el, err, tag) {
    if (!el) return;
    var line = document.createElement(tag || 'div');
    line.className = 'api-error';
    line.textContent = (err && err.message) || String(err);
    el.innerHTML = '';
    el.appendChild(line);
    el.hidden = false;
  }
  window.hmsJSON = hmsJSON;
  window.hmsHeaders = hmsHeaders;
  window.hmsShowError = hmsShowError;
})();
