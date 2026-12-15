// EMR → Orders: pick services (category chips + search) into a basket, then place the order.
(function () {
  var panel = document.querySelector('.order-panel');
  if (!panel) return;
  var q = panel.querySelector('.svc-q'), results = panel.querySelector('.svc-results');
  var form = panel.querySelector('.order-basket'), body = form.querySelector('tbody');
  var tpl = form.querySelector('template.basket-row'), totalEl = form.querySelector('.basket-total');
  var cat = '', timer = null, seq = 0;

  function money(n) { return (Math.round(n * 100) / 100).toFixed(2); }
  function inBasket(id) { return body.querySelector('tr[data-id="' + id + '"]'); }

  function total() {
    var t = 0;
    body.querySelectorAll('tr').forEach(function (tr) {
      var qty = Math.max(1, parseInt(tr.querySelector('[name=svc_qty]').value, 10) || 1);
      var amt = qty * parseFloat(tr.dataset.price);
      tr.querySelector('.b-amount').textContent = money(amt);
      t += amt;
    });
    totalEl.textContent = money(t);
    form.hidden = !body.children.length;
  }

  function add(s) {
    if (inBasket(s.id)) return;
    var tr = tpl.content.firstElementChild.cloneNode(true);
    tr.dataset.id = s.id; tr.dataset.price = s.price;
    tr.querySelector('[name=svc_id]').value = s.id;
    tr.querySelector('.b-name').textContent = s.name;
    tr.querySelector('.b-meta').textContent = [s.code, s.category + (s.subcategory ? ' › ' + s.subcategory : ''),
                                               s.department].filter(Boolean).join(' · ');
    tr.querySelector('.b-instr').textContent = s.instructions || '';
    body.appendChild(tr);
    total();
  }

  function render(list) {
    results.innerHTML = '';
    if (!list.length) {
      results.innerHTML = '<p class="muted small">No matching service.</p>';
      return;
    }
    list.forEach(function (s) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'svc-opt' + (inBasket(s.id) ? ' picked' : '');
      b.innerHTML = '<span class="svc-name"></span><span class="muted small svc-meta"></span><span class="svc-price"></span>';
      b.querySelector('.svc-name').textContent = s.name;
      b.querySelector('.svc-meta').textContent = s.code + ' · ' + s.category + (s.subcategory ? ' › ' + s.subcategory : '') +
        (s.instructions ? ' · ' + s.instructions : '');
      b.querySelector('.svc-price').textContent = money(s.price);
      b.addEventListener('click', function () { add(s); b.classList.add('picked'); });
      results.appendChild(b);
    });
  }

  function search() {
    var my = ++seq;
    var url = panel.dataset.url + '?q=' + encodeURIComponent(q.value) + (cat ? '&category_id=' + cat : '') + (panel.dataset.eid ? '&eid=' + panel.dataset.eid : '');
    hmsJSON(url)
      .then(function (d) { if (my === seq) render(d.results); })
      .catch(function (err) { if (my === seq) hmsShowError(results, err); });
  }

  panel.querySelectorAll('.order-cats .chip').forEach(function (chip) {
    chip.addEventListener('click', function () {
      panel.querySelectorAll('.order-cats .chip').forEach(function (c) { c.classList.toggle('on', c === chip); });
      cat = chip.dataset.cat;
      search();
    });
  });
  q.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(search, 200); });
  q.addEventListener('keydown', function (ev) {  // Enter adds the first result, never submits
    if (ev.key !== 'Enter') return;
    ev.preventDefault();
    var first = results.querySelector('.svc-opt:not(.picked)');
    if (first) first.click();
  });
  body.addEventListener('input', total);
  body.addEventListener('click', function (ev) {
    var rm = ev.target.closest('[data-remove]');
    if (!rm) return;
    rm.closest('tr').remove();
    search();  // refresh the picked marks
    total();
  });
  // services picked but not ordered are lost when the page is left: ask first
  var placing = false;
  form.addEventListener('submit', function () { placing = true; });
  window.addEventListener('beforeunload', function (ev) {
    if (placing || !body.querySelector('tr')) return;
    ev.preventDefault();
    ev.returnValue = hmsT('The services in "To be ordered" are not ordered yet.');
    return ev.returnValue;
  });
  search();
})();
