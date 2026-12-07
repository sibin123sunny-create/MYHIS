// EMR entry: chief complaints picked from chips at the top, ICD-10 diagnoses from a search list.
(function () {
  var form = document.querySelector('form.emr-entry');
  if (!form) return;

  form.addEventListener('click', function (ev) {
    var rm = ev.target.closest('[data-remove]');
    if (!rm) return;
    var tr = rm.closest('tr'), body = tr.parentNode;
    if (body.closest('.cc-rows')) {
      var chip = form.querySelector('.chip[data-id="' + tr.dataset.id + '"]');
      if (chip) chip.classList.remove('on');
    }
    tr.remove();
    dxState();
  });

  // --- chief complaints ---------------------------------------------------------------
  var ccBody = form.querySelector('.cc-rows tbody'), ccTpl = form.querySelector('template.cc-row');
  function addComplaint(id, name) {
    var tr = ccTpl.content.firstElementChild.cloneNode(true);
    tr.dataset.id = id;
    tr.querySelector('input[name=cc_id]').value = id;
    tr.querySelector('span').textContent = name;
    ccBody.appendChild(tr);
    tr.querySelector('input[name=cc_dur]').focus();
  }
  form.querySelectorAll('.chip').forEach(function (chip) {
    chip.addEventListener('click', function () {
      var row = ccBody.querySelector('tr[data-id="' + chip.dataset.id + '"]');
      if (row) { row.remove(); chip.classList.remove('on'); }
      else { addComplaint(chip.dataset.id, chip.dataset.name); chip.classList.add('on'); }
    });
  });
  var filter = form.querySelector('.cc-filter');
  filter.addEventListener('input', function () {
    var q = filter.value.trim().toLowerCase();
    form.querySelectorAll('.chip').forEach(function (c) {
      c.hidden = q && c.dataset.name.toLowerCase().indexOf(q) < 0;
    });
  });
  filter.addEventListener('keydown', function (ev) {  // Enter picks the only / first match
    if (ev.key !== 'Enter') return;
    ev.preventDefault();
    var first = form.querySelector('.chip:not([hidden]):not(.on)');
    if (first && filter.value.trim()) { first.click(); filter.value = ''; filter.dispatchEvent(new Event('input')); }
  });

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
      var h = document.createElement('div'); h.className = 'icd-head'; h.textContent = 'Your frequent diagnoses';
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
      m.textContent = q.value.trim() ? 'No matching code.' : 'Type a code or words to search.';
      list.appendChild(m);
    }
    list.hidden = false;
  }
  function search() {
    var my = ++seq;
    fetch(picker.dataset.url + '?q=' + encodeURIComponent(q.value), { headers: { 'Accept': 'application/json' } })
      .then(function (r) { return r.json(); })
      .then(function (data) { if (my === seq && document.activeElement === q) render(data); })
      .catch(function () {});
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
