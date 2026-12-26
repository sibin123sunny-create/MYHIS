/* Behaviours shared by every page, attached through data- attributes so that templates carry no inline
   scripts or on…= handlers (the Content-Security-Policy allows scripts from 'self' only).

   data-autosubmit            on a field: submit its form when it changes; a value names a field of the
                              form to clear first (data-autosubmit="subcategory_id").
   data-refresh               on a field: submit the form through its value="refresh" button when it changes.
   data-confirm="question"    on a form: ask before it is submitted; on a button or link: ask before the click.
   data-nosubmit              on a form: never submitted (preview forms).
   data-print / data-close    on a button: print / close the window.
   data-remove-closest="sel"  on a button: remove its closest ancestor matching the selector.
   data-autoprint             on <body>: open the print dialog once the page has loaded.
   data-open-dialog="id" / data-close-dialog / dialog[data-autoopen]   modal dialogs.
   data-check-all="name"      on a checkbox: tick / untick every checkbox of that name in its form.
   data-tick="name" data-tick-values="1,2"   on a button: tick these checkboxes of that name in its form.
   data-show-for="#field" data-show-values="A|B"   show the element only while the field's value is one of the
                              values (a radio group: the checked radio); fields inside are disabled while hidden
                              unless data-keep-enabled; data-require marks the fields to require while shown.
   data-nodirty               on a form: never ask "Leave without saving?".

   Also: POST submit buttons are disabled while the request runs (DESIGN.md 7.1), leaving a changed POST form
   asks first (9), "/" focuses the page's search box (8) and success flashes fade after 6 seconds (7.11).

   hmsT('English text') gives the text in the user's language from the dictionary base.html embeds
   (<script type="application/json" id="hmsI18n">, phase 55b); a text not in it stays English. */
window.hmsT = (function () {
  var dict = null;
  return function (text) {
    if (dict === null) {
      var el = document.getElementById('hmsI18n');
      try { dict = el ? JSON.parse(el.textContent) : {}; } catch (e) { dict = {}; }
    }
    return Object.prototype.hasOwnProperty.call(dict, text) ? dict[text] : text;
  };
})();
(function () {
  'use strict';
  var doc = document;

  function closestAttr(el, attr) { return el && el.closest ? el.closest('[' + attr + ']') : null; }

  /* ---- auto-submitting filters ---- */
  doc.addEventListener('change', function (ev) {
    var f = ev.target;
    if (!f.form || !f.hasAttribute('data-autosubmit')) return;
    var clear = f.getAttribute('data-autosubmit');
    if (clear && f.form.elements[clear]) f.form.elements[clear].value = '';
    f.form.submit();  // as before: no validation, no submit event (filters)
  });
  // data-refresh: redraw the form with the server (its "refresh" button), keeping what was typed
  doc.addEventListener('change', function (ev) {
    var f = ev.target;
    if (!f.form || !f.hasAttribute('data-refresh')) return;
    var btn = f.form.querySelector('[value=refresh]');
    if (f.form.requestSubmit) f.form.requestSubmit(btn || undefined); else f.form.submit();
  });

  /* ---- confirmations, print, close, remove ---- */
  doc.addEventListener('click', function (ev) {
    var t = ev.target;
    var c = closestAttr(t, 'data-confirm');
    if (c && c.tagName !== 'FORM' && !window.confirm(c.getAttribute('data-confirm'))) {
      ev.preventDefault(); ev.stopImmediatePropagation(); return;
    }
    if (closestAttr(t, 'data-print')) { ev.preventDefault(); window.print(); return; }
    if (closestAttr(t, 'data-close')) { ev.preventDefault(); window.close(); return; }
    var r = closestAttr(t, 'data-remove-closest');
    if (r) {
      var gone = r.closest(r.getAttribute('data-remove-closest'));
      if (gone) { var parent = gone.parentNode; gone.remove(); parent.dispatchEvent(new CustomEvent('hms:removed', { bubbles: true })); }
      return;
    }
    var o = closestAttr(t, 'data-open-dialog');
    if (o) { var d = doc.getElementById(o.getAttribute('data-open-dialog')); if (d) d.showModal(); return; }
    var cl = closestAttr(t, 'data-close-dialog');
    if (cl) { var dl = cl.closest('dialog'); if (dl) dl.close(); }
  }, true);

  doc.addEventListener('submit', function (ev) {
    var form = ev.target;
    if (form.hasAttribute('data-nosubmit')) { ev.preventDefault(); return; }
    if (form.hasAttribute('data-confirm') && !window.confirm(form.getAttribute('data-confirm'))) {
      ev.preventDefault(); ev.stopImmediatePropagation(); return;
    }
    // Later handlers (page checks) may still cancel: decide once the event has finished.
    form.hmsLastSubmit = ev;
    setTimeout(function () {
      if (ev.defaultPrevented) return;
      form.hmsSubmitted = true;
      busy(form, ev.submitter);
    }, 0);
  }, true);

  /* ---- busy buttons (no double submissions) ---- */
  function busy(form, submitter) {
    if ((form.getAttribute('method') || 'get').toLowerCase() !== 'post') return;
    if (form.target && form.target !== '_self') return;           // prints / downloads in a new tab
    if (submitter && submitter.formTarget && submitter.formTarget !== '_self') return;
    var btns = submitter ? [submitter] : [].slice.call(form.querySelectorAll('button:not([type=button]), input[type=submit]'));
    btns.forEach(function (b) {
      if (b.disabled) return;
      b.disabled = true; b.classList.add('busy'); b.setAttribute('aria-busy', 'true');
      if (b.tagName === 'BUTTON' && !b.querySelector('*')) { b.dataset.label = b.textContent; b.textContent = progressive(b.textContent); }
    });
    // a file download leaves the page where it is: give the buttons back after a while
    setTimeout(function () { release(form); }, 8000);
  }
  function progressive(label) {
    var t = label.trim();
    function starts(words) { return words.some(function (w) { return w && t.indexOf(w) === 0; }); }
    if (/^(Save|Saving)\b/i.test(t) || starts([hmsT('Save')])) return hmsT('Saving…');
    if (/^(Delete|Remove)\b/i.test(t) || starts([hmsT('Delete'), hmsT('Remove')])) return hmsT('Removing…');
    if (/^Sign in\b/i.test(t) || starts([hmsT('Sign in')])) return hmsT('Signing in…');
    return t + '…';
  }
  function release(form) {
    form.querySelectorAll('.busy').forEach(function (b) {
      b.disabled = false; b.classList.remove('busy'); b.removeAttribute('aria-busy');
      if (b.dataset.label !== undefined) { b.textContent = b.dataset.label; delete b.dataset.label; }
    });
    form.hmsSubmitted = false; form.hmsLastSubmit = null;
  }
  // back / forward cache brings the page back with the buttons still disabled
  window.addEventListener('pageshow', function () { doc.querySelectorAll('form').forEach(release); });

  /* ---- unsaved changes ---- */
  function watched(form) {
    return form && (form.getAttribute('method') || '').toLowerCase() === 'post' && !form.hasAttribute('data-nodirty')
      && !(form.target && form.target !== '_self');
  }
  doc.addEventListener('input', function (ev) {
    var f = ev.target.form;
    if (watched(f) && ev.target.type !== 'search' && !ev.target.hasAttribute('data-autosubmit')) f.hmsDirty = true;
  });
  window.addEventListener('beforeunload', function (ev) {
    // the page is left by submitting a form: that form's changes are being saved
    var dirty = [].some.call(doc.forms, function (f) {
      var sending = f.hmsSubmitted || (f.hmsLastSubmit && !f.hmsLastSubmit.defaultPrevented);
      return f.hmsDirty && !sending;
    });
    if (dirty) { ev.preventDefault(); ev.returnValue = hmsT('Leave without saving?'); return ev.returnValue; }
  });
  // pages that submit from script call form.submit(), which fires no submit event
  var nativeSubmit = HTMLFormElement.prototype.submit;
  HTMLFormElement.prototype.submit = function () { this.hmsSubmitted = true; return nativeSubmit.call(this); };

  /* ---- "/" focuses the search box ---- */
  doc.addEventListener('keydown', function (ev) {
    if (ev.key !== '/' || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    var a = doc.activeElement;
    if (a && (a.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName))) return;
    var box = doc.querySelector('[data-search], main input[type=search], main input[name=q]');
    if (!box || box.offsetParent === null) return;
    ev.preventDefault(); box.focus(); if (box.select) box.select();
  });

  /* ---- check all ---- */
  doc.addEventListener('change', function (ev) {
    var b = ev.target;
    if (!b.hasAttribute('data-check-all')) return;
    var scope = b.form || b.closest('table') || doc;
    scope.querySelectorAll('input[type=checkbox][name="' + b.getAttribute('data-check-all') + '"]').forEach(function (c) {
      if (!c.disabled) c.checked = b.checked;
    });
  });

  /* ---- a button that ticks several boxes: data-tick="name" data-tick-values="1,2,3" ---- */
  doc.addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-tick]');
    if (!b) return;
    var want = b.getAttribute('data-tick-values').split(',');
    (b.closest('form') || doc).querySelectorAll('input[type=checkbox][name="' + b.getAttribute('data-tick') + '"]').forEach(function (c) {
      if (!c.disabled && want.indexOf(c.value) >= 0) c.checked = true;
    });
  });

  /* ---- show / hide dependent fields ---- */
  function syncShows() {
    doc.querySelectorAll('[data-show-for]').forEach(function (el) {
      var sel = el.getAttribute('data-show-for'), src = doc.querySelectorAll(sel), v = '';
      if (!src.length) return;
      if (src[0].type === 'radio') { src.forEach(function (r) { if (r.checked) v = r.value; }); }
      else v = src[0].value;
      var show = el.getAttribute('data-show-values').split('|').indexOf(v) >= 0;
      el.hidden = !show;
      if (!el.hasAttribute('data-keep-enabled')) {
        el.querySelectorAll('input, select, textarea').forEach(function (i) { i.disabled = !show; });
      }
      el.querySelectorAll('[data-require]').forEach(function (i) { i.required = show; });
    });
  }
  doc.addEventListener('change', function (ev) {
    if (ev.target.matches && ev.target.matches('input, select')) syncShows();
  });

  /* ---- on load ---- */
  function ready() {
    syncShows();
    var auto = doc.querySelector('dialog[data-autoopen]');
    if (auto && auto.showModal) auto.showModal();
    // success flashes fade after 6 seconds; errors stay
    var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    doc.querySelectorAll('.flash.success').forEach(function (f) {
      setTimeout(function () {
        if (reduce) { f.remove(); return; }
        f.classList.add('fade'); setTimeout(function () { f.remove(); }, 400);
      }, 6000);
    });
  }
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', ready); else ready();
  window.addEventListener('load', function () {
    if (doc.body && doc.body.hasAttribute('data-autoprint')) setTimeout(function () { window.print(); }, 300);
  });
  window.hmsSyncShows = syncShows;

  /* Idle timeout (NCA ECC): typing or clicking keeps the session alive (a ping at most once a minute); after the
     hospital's idle minutes without input the page reloads as an automatic refresh, which the server answers by
     signing out, so an unattended screen stops showing patient data. */
  function idleWatch() {
    var b = doc.body, mins = b ? parseInt(b.getAttribute('data-idle'), 10) : 0;
    if (!mins) return;
    var last = Date.now(), pinged = Date.now();
    function active() {
      last = Date.now();
      if (last - pinged > 60000) {
        pinged = last;
        fetch(b.getAttribute('data-keepalive'), { credentials: 'same-origin' }).catch(function () {});
      }
    }
    ['keydown', 'mousedown', 'touchstart', 'wheel', 'input'].forEach(function (ev) {
      doc.addEventListener(ev, active, { passive: true, capture: true });
    });
    setInterval(function () {
      if (Date.now() - last > mins * 60000 + 5000) {
        var u = new URL(window.location.href);
        u.searchParams.set('auto', '1');
        window.location.replace(u.toString());
      }
    }, 30000);
  }
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', idleWatch); else idleWatch();
})();

/* Per-tab sign-in (static/tab_guard.js): every POST form carries this tab's key, and tabs the HIS opens itself
   (print pages, links with target="_blank") keep an opener so they inherit the key. */
(function () {
  function tabField(form) {
    if (!window.hmsTabToken || (form.getAttribute('method') || '').toLowerCase() !== 'post') return;
    var f = form.querySelector('input[name="_tab"]');
    if (!f) { f = document.createElement('input'); f.type = 'hidden'; f.name = '_tab'; form.appendChild(f); }
    f.value = window.hmsTabToken;
    var m = document.querySelector('meta[name="hms-facility"]'), p = form.querySelector('input[name="_facility"]');
    if (m && !p) { p = document.createElement('input'); p.type = 'hidden'; p.name = '_facility'; p.value = m.content; form.appendChild(p); }
  }
  function prepare() {
    document.querySelectorAll('form').forEach(tabField);
    document.querySelectorAll('a[target="_blank"]').forEach(function (a) {
      var rel = (a.getAttribute('rel') || '').split(/\s+/).filter(function (r) { return r && r !== 'noopener' && r !== 'noreferrer'; });
      if (rel.indexOf('opener') < 0) rel.push('opener');
      a.setAttribute('rel', rel.join(' '));
    });
  }
  document.addEventListener('submit', function (e) { if (e.target && e.target.tagName === 'FORM') tabField(e.target); }, true);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', prepare); else prepare();
})();
