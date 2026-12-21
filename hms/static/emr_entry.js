// EMR entry: chief complaints picked from a searchable checkbox dropdown, ICD-10 diagnoses from a search list.
(function () {
  var form = document.querySelector('form.emr-entry');
  if (!form) return;

  form.addEventListener('click', function (ev) {
    var rm = ev.target.closest('[data-remove]');
    if (!rm) return;
    var tr = rm.closest('tr'), body = tr.parentNode;
    if (body.closest('.cc-rows')) {
      var box = form.querySelector('.cc-opt input[data-id="' + tr.dataset.id + '"]');
      if (box) box.checked = false;
    }
    tr.remove();
    dxState();
    ccSummary();
  });

  // --- chief complaints ---------------------------------------------------------------
  var ccBody = form.querySelector('.cc-rows tbody'), ccTpl = form.querySelector('template.cc-row');
  function addComplaint(id, name, keepFocus) {
    var tr = ccTpl.content.firstElementChild.cloneNode(true);
    tr.dataset.id = id;
    tr.querySelector('input[name=cc_id]').value = id;
    tr.querySelector('span').textContent = name;
    ccBody.appendChild(tr);
    if (!keepFocus) tr.querySelector('input[name=cc_dur]').focus();
  }
  // a dropdown with a search box and a checkbox per complaint (ticked ones listed first)
  var cc = form.querySelector('.cc-picker'), ccToggle = cc.querySelector('.cc-toggle'),
      ccPanel = cc.querySelector('.cc-panel'), ccList = cc.querySelector('.cc-list'),
      filter = cc.querySelector('.cc-filter'), ccNone = cc.querySelector('.cc-none'),
      ccSum = cc.querySelector('.cc-summary');
  function ccBoxes() { return [].slice.call(ccList.querySelectorAll('.cc-opt input')); }
  function ccSummary() {
    var names = [].map.call(ccBody.querySelectorAll('tr td.grow'), function (n) { return n.textContent.trim(); });
    ccSum.textContent = names.length ? names.join(', ') : ccSum.dataset.empty;
    ccSum.classList.toggle('empty', !names.length);
  }
  function ccOpen() {
    var boxes = ccBoxes(), first = ccNone;  // ticked first, then the rest in master order
    boxes.filter(function (b) { return b.checked; }).concat(boxes.filter(function (b) { return !b.checked; }))
      .forEach(function (b) { ccList.insertBefore(b.parentNode, ccNone); });
    ccPanel.hidden = false;
    ccToggle.setAttribute('aria-expanded', 'true');
    filter.value = ''; ccFilter();
    filter.focus();
  }
  function ccClose() { ccPanel.hidden = true; ccToggle.setAttribute('aria-expanded', 'false'); }
  function ccFilter() {
    var q = filter.value.trim().toLowerCase(), shown = 0;
    ccBoxes().forEach(function (b) {
      var hide = !!q && b.dataset.name.toLowerCase().indexOf(q) < 0;
      b.parentNode.hidden = hide;
      if (!hide) shown++;
    });
    ccNone.hidden = shown > 0 || !ccBoxes().length;
  }
  ccToggle.addEventListener('click', function () { if (ccPanel.hidden) ccOpen(); else ccClose(); });
  ccList.addEventListener('change', function (ev) {
    var b = ev.target;
    if (!b.matches('.cc-opt input')) return;
    var row = ccBody.querySelector('tr[data-id="' + b.dataset.id + '"]');
    if (b.checked && !row) addComplaint(b.dataset.id, b.dataset.name, true);
    if (!b.checked && row) row.remove();
    ccSummary();
  });
  filter.addEventListener('input', ccFilter);
  filter.addEventListener('keydown', function (ev) {  // Enter ticks the first match; Esc closes
    if (ev.key === 'Escape') { ev.preventDefault(); ccClose(); ccToggle.focus(); return; }
    if (ev.key !== 'Enter') return;
    ev.preventDefault();
    var first = ccBoxes().filter(function (b) { return !b.parentNode.hidden && !b.checked; })[0];
    if (first && filter.value.trim()) {
      first.checked = true; first.dispatchEvent(new Event('change', { bubbles: true }));
      filter.value = ''; ccFilter();
    }
  });
  document.addEventListener('mousedown', function (ev) { if (!ccPanel.hidden && !cc.contains(ev.target)) ccClose(); });
  cc.addEventListener('keydown', function (ev) { if (ev.key === 'Escape' && !ccPanel.hidden) { ccClose(); ccToggle.focus(); } });
  ccSummary();

  // --- notes: free text, or a note template filled in here and saved with the consultation ----
  var cnSel = form.querySelector('.cn-template'), cnFields = form.querySelector('.cn-fields'),
      cnFree = form.querySelector('.cn-free'), cnSeq = 0;
  if (cnSel) cnSel.addEventListener('change', function () {
    var id = cnSel.value, my = ++cnSeq;
    cnFields.innerHTML = '';
    cnFields.hidden = !id;
    if (cnFree) cnFree.hidden = !!id && !cnFree.querySelector('textarea').value.trim();  // keep any free text in view
    if (!id) return;
    cnFields.innerHTML = '<p class="muted small">Loading…</p>';
    fetch(cnSel.dataset.url + '?template_id=' + encodeURIComponent(id), { credentials: 'same-origin', headers: hmsHeaders() })
      .then(function (r) {
        if (r.ok) return r.text();
        return r.json().catch(function () { return {}; }).then(function (d) {
          throw new Error(d.error || hmsT('Could not load the template.'));
        });
      })
      .then(function (html) {
        if (my !== cnSeq) return;
        cnFields.innerHTML = html;
        if (window.initNoteFields) window.initNoteFields(cnFields);
      })
      .catch(function (err) { if (my === cnSeq) hmsShowError(cnFields, err, 'p'); });
  });

  if (cnSel && cnSel.hasAttribute('data-autoload') && cnSel.value) cnSel.dispatchEvent(new Event('change'));  // IP: the round note

  // --- ICD-10 diagnoses ---------------------------------------------------------------
  var picker = form.querySelector('.icd-picker'), q = picker.querySelector('.icd-q'), list = picker.querySelector('.icd-list');
  var dxTable = form.querySelector('.dx-rows'), dxBody = dxTable.querySelector('tbody'), dxTpl = form.querySelector('template.dx-row');
  var timer = null, seq = 0, active = -1;

  function dxState() {
    var n = dxBody.children.length;
    dxTable.querySelector('thead').hidden = !n;
    form.querySelector('.dx-empty').hidden = !!n;
    var types = dxBody.querySelectorAll('select.dx-type');
    if (types.length && ![].some.call(types, function (s) { return s.value === 'Primary'; })) types[0].value = 'Primary';
  }
  function addDiagnosis(r) {
    if (dxBody.querySelector('tr[data-id="' + r.id + '"]')) return;
    var tr = dxTpl.content.firstElementChild.cloneNode(true);
    tr.dataset.id = r.id;
    tr.querySelector('input[name=dx_id]').value = r.id;
    tr.querySelector('span').textContent = r.code;
    tr.children[1].textContent = r.description;
    tr.querySelector('select.dx-type').value = dxBody.children.length ? 'Secondary' : 'Primary';
    dxBody.appendChild(tr);
    dxState();
  }
  dxBody.addEventListener('change', function (ev) {  // one primary diagnosis
    if (!ev.target.matches('select.dx-type') || ev.target.value !== 'Primary') return;
    dxBody.querySelectorAll('select.dx-type').forEach(function (s) { if (s !== ev.target) s.value = 'Secondary'; });
  });

  function close() { list.hidden = true; active = -1; }
  function render(data) {
    list.innerHTML = '';
    active = -1;
    if (data.frequent && data.results.length) {
      var h = document.createElement('div'); h.className = 'icd-head'; h.textContent = hmsT('Your frequent diagnoses');
      list.appendChild(h);
    }
    data.results.forEach(function (r) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'icd-opt';
      b.innerHTML = '<span class="mono"></span> <span></span>';
      b.children[0].textContent = r.code; b.children[1].textContent = r.description;
      if (dxBody.querySelector('tr[data-id="' + r.id + '"]')) b.classList.add('picked');
      b.addEventListener('mousedown', function (ev) { ev.preventDefault(); });
      b.addEventListener('click', function () { addDiagnosis(r); q.value = ''; close(); q.focus(); });
      list.appendChild(b);
    });
    if (!data.results.length) {
      var m = document.createElement('div'); m.className = 'icd-head';
      m.textContent = q.value.trim() ? hmsT('No matching code.') : hmsT('Type a code or words to search.');
      list.appendChild(m);
    }
    list.hidden = false;
  }
  function search() {
    var my = ++seq;
    hmsJSON(picker.dataset.url + '?q=' + encodeURIComponent(q.value))
      .then(function (data) { if (my === seq && document.activeElement === q) render(data); })
      .catch(function (err) { if (my === seq) hmsShowError(list, err); });
  }
  q.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(search, 200); });
  q.addEventListener('focus', search);
  q.addEventListener('blur', function () { setTimeout(close, 150); });
  q.addEventListener('keydown', function (ev) {
    var opts = list.querySelectorAll('.icd-opt');
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      if (list.hidden || !opts.length) return;
      ev.preventDefault();
      active = (active + (ev.key === 'ArrowDown' ? 1 : -1) + opts.length) % opts.length;
      opts.forEach(function (o, i) { o.classList.toggle('on', i === active); });
      opts[active].scrollIntoView({ block: 'nearest' });
    } else if (ev.key === 'Enter') {
      ev.preventDefault();  // never submit the form from the search box
      if (!list.hidden && opts.length) (opts[active >= 0 ? active : 0]).click();
    } else if (ev.key === 'Escape') { close(); }
  });
})();
