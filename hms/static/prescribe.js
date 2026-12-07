// EMR → Medications: prescribe from the drug masters – generic, then recommended dose, then (optionally) brand.
(function () {
  var box = document.querySelector('.rx-picker');
  if (!box) return;
  var form = box.closest('form');
  var q = box.querySelector('.rx-q'), list = box.querySelector('.icd-list');
  var gid = form.querySelector('[name=generic_id]'), did = form.querySelector('[name=dose_id]');
  var picked = box.querySelector('.rx-picked'), dosesBox = box.querySelector('.rx-doses');
  var doseList = box.querySelector('.rx-dose-list'), brandsBox = box.querySelector('.rx-brands');
  var brandSel = brandsBox.querySelector('select'), free = box.querySelector('.rx-free');
  var master = box.querySelector('.rx-master'), drug = free.querySelector('[name=drug]');
  var timer = null, seq = 0, active = -1, doses = [];

  function field(name) { return form.querySelector('[name=' + name + ']'); }
  function setSelect(sel, value) {
    if (!value) return;
    if (![].some.call(sel.options, function (o) { return o.value === value; })) sel.add(new Option(value, value));
    sel.value = value;
  }

  function reset() {
    gid.value = ''; did.value = ''; doses = [];
    picked.hidden = dosesBox.hidden = brandsBox.hidden = true;
    q.parentNode.hidden = false; q.value = '';
  }

  function chooseDose(d, itemId) {
    did.value = d.id;
    doseList.querySelectorAll('.chip').forEach(function (c) { c.classList.toggle('on', c.dataset.id === String(d.id)); });
    field('dose').value = d.dose || '';
    setSelect(field('route'), d.route);
    setSelect(field('frequency'), d.frequency);
    field('duration').value = d.duration || '';
    brandSel.length = 1;
    d.brands.forEach(function (b) {
      var label = b.name + (b.manufacturer ? ' – ' + b.manufacturer : '') + (b.pack ? ' (' + b.pack + ')' : '');
      brandSel.add(new Option(label, b.id));
    });
    brandSel.value = itemId ? String(itemId) : '';
    brandsBox.hidden = !d.brands.length;
  }

  function chooseGeneric(r) {
    list.hidden = true;
    fetch(box.dataset.generic + r.id, { headers: { 'Accept': 'application/json' } })
      .then(function (res) { return res.json(); })
      .then(function (g) {
        gid.value = g.id; did.value = ''; doses = g.doses;
        q.parentNode.hidden = true; picked.hidden = false;
        picked.querySelector('.rx-gname').textContent = g.name;
        picked.querySelector('.rx-gclass').textContent = g.drug_class || '';
        doseList.innerHTML = '';
        g.doses.forEach(function (d) {
          var c = document.createElement('button');
          c.type = 'button'; c.className = 'chip'; c.dataset.id = d.id; c.textContent = d.label;
          c.addEventListener('click', function () { chooseDose(d); });
          doseList.appendChild(c);
        });
        if (!g.doses.length) doseList.innerHTML = '<span class="muted small">No recommended doses for this generic in the master.</span>';
        dosesBox.hidden = false; brandsBox.hidden = true;
        var pre = r.dose_id && g.doses.filter(function (d) { return d.id === r.dose_id; })[0];
        if (pre) chooseDose(pre, r.item_id);
        else if (g.doses.length === 1) chooseDose(g.doses[0]);
      });
  }

  function render(results) {
    list.innerHTML = ''; active = -1;
    results.forEach(function (r) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'icd-opt';
      b.innerHTML = '<strong></strong> <span class="muted small"></span>';
      b.children[0].textContent = r.brand || r.name;
      b.children[1].textContent = r.brand ? r.dose_label : (r.drug_class || '');
      b.addEventListener('mousedown', function (ev) { ev.preventDefault(); });
      b.addEventListener('click', function () { chooseGeneric(r); });
      list.appendChild(b);
    });
    if (!results.length) list.innerHTML = '<div class="icd-head">No generic or brand found. Use “type it” below for a medicine not in the master.</div>';
    list.hidden = false;
  }
  function search() {
    var my = ++seq;
    if (!q.value.trim()) { list.hidden = true; return; }
    fetch(box.dataset.search + '?q=' + encodeURIComponent(q.value), { headers: { 'Accept': 'application/json' } })
      .then(function (r) { return r.json(); })
      .then(function (d) { if (my === seq) render(d.results); })
      .catch(function () {});
  }
  q.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(search, 200); });
  q.addEventListener('blur', function () { setTimeout(function () { list.hidden = true; }, 150); });
  q.addEventListener('keydown', function (ev) {
    var opts = list.querySelectorAll('.icd-opt');
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      if (list.hidden || !opts.length) return;
      ev.preventDefault();
      active = (active + (ev.key === 'ArrowDown' ? 1 : -1) + opts.length) % opts.length;
      opts.forEach(function (o, i) { o.classList.toggle('on', i === active); });
    } else if (ev.key === 'Enter') {
      ev.preventDefault();
      if (!list.hidden && opts.length) opts[active >= 0 ? active : 0].click();
    } else if (ev.key === 'Escape') { list.hidden = true; }
  });
  box.querySelector('.rx-change').addEventListener('click', function () { reset(); q.focus(); });

  box.querySelector('.rx-free-on').addEventListener('click', function () {
    reset(); master.hidden = true; free.hidden = false; drug.required = true; drug.focus();
  });
  box.querySelector('.rx-free-off').addEventListener('click', function () {
    drug.value = ''; drug.required = false; free.hidden = true; master.hidden = false; q.focus();
  });
  form.addEventListener('submit', function (ev) {
    if (!free.hidden) return;
    if (!did.value) {
      ev.preventDefault();
      alert(gid.value ? 'Choose the recommended dose.' : 'Search and choose the generic (or type the medicine).');
    }
  });
})();
