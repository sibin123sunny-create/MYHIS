/* Line editor for purchase / stock documents.
 *
 * <table class="inv-lines" data-api="/inventory/api/items" data-store="#store_id" data-vendor="#vendor_id">
 *   <tbody> rows: <tr> with an <input class="item-pick"> + <input type="hidden" name="item_id">,
 *           other inputs; inputs with data-fill="rate" are filled from the picked item. </tbody>
 *   <template> a blank row </template>
 * </table>
 * <button type="button" class="add-line" data-table="#id">
 *
 * Rows with inputs named qty / rate / discount_pct and a tax_group_id select (options carry
 * data-rate) get their amount in .amt; the table's totals go to [data-total=gross|discount|tax|net].
 */
(function () {
  function debounce(fn, ms) { var t; return function () { var a = arguments, s = this; clearTimeout(t); t = setTimeout(function () { fn.apply(s, a); }, ms); }; }
  function val(row, name) { var el = row.querySelector('[name="' + name + '"]'); return el ? parseFloat(el.value) || 0 : 0; }
  function fmt(n) { return (Math.round(n * 100) / 100).toFixed(2); }

  function setup(table) {
    var api = table.dataset.api, list = document.createElement('datalist'), found = {};
    list.id = 'dl-' + Math.random().toString(36).slice(2);
    document.body.appendChild(list);
    var tbody = table.tBodies[0], tpl = table.querySelector('template');

    function sel(q) { return q ? document.querySelector(q) : null; }
    function params() {
      var p = [], s = sel(table.dataset.store), v = sel(table.dataset.vendor);
      if (s && s.value) p.push('store_id=' + encodeURIComponent(s.value));
      if (v && v.value) p.push('vendor_id=' + encodeURIComponent(v.value));
      return p.length ? '&' + p.join('&') : '';
    }
    function label(it) {
      return it.brand_name + (it.code ? ' [' + it.code + ']' : '') + (it.stock !== null && it.stock !== undefined ? ' · stock ' + (+it.stock) : '') + ' #' + it.id;
    }
    var search = debounce(function (input) {
      var q = input.value.trim();
      if (q.length < 2 || /#\d+$/.test(q)) return;
      input.setCustomValidity('');
      hmsJSON(api + '?q=' + encodeURIComponent(q) + params())
        .then(function (data) {
          list.innerHTML = '';
          (data.results || []).forEach(function (it) {
            var o = document.createElement('option'), l = label(it);
            o.value = l; found[l] = it; list.appendChild(o);
          });
        }, function (err) {  // a datalist can't show text: report it on the field itself
          input.setCustomValidity(err.message); input.reportValidity();
        });
    }, 200);

    function pick(input) {
      var row = input.closest('tr'), hid = row.querySelector('input[name="item_id"]'), it = found[input.value];
      if (!it) {
        // still the item picked (or loaded with the form): keep it; anything else typed clears it
        if (input.value !== input.dataset.picked && input.defaultValue !== input.value) hid.value = '';
        return;
      }
      hid.value = it.id;
      input.value = input.dataset.picked = it.brand_name + (it.code ? ' [' + it.code + ']' : '');
      row.querySelectorAll('[data-fill]').forEach(function (el) {
        var v = it[el.dataset.fill];
        if (v === null || v === undefined) return;
        if (el.tagName === 'SPAN' || el.tagName === 'TD') el.textContent = v; else el.value = v;
      });
      var exp = row.querySelector('.needs-expiry');
      if (exp) exp.classList.toggle('muted', !it.track_expiry);
      calc();
      var next = row.querySelector('[name="qty"]');
      if (next) next.focus();
    }

    function calc() {
      var tot = { gross: 0, discount: 0, tax: 0, net: 0 };
      Array.prototype.forEach.call(tbody.rows, function (row) {
        var amt = row.querySelector('.amt');
        if (!amt) return;
        var gross = val(row, 'qty') * val(row, 'rate'), disc = gross * val(row, 'discount_pct') / 100;
        var t = row.querySelector('select[name="tax_group_id"]'), rate = 0;
        if (t && t.selectedOptions[0]) rate = parseFloat(t.selectedOptions[0].dataset.rate) || 0;
        var tax = (gross - disc) * rate / 100, net = gross - disc + tax;
        amt.textContent = fmt(net);
        tot.gross += gross; tot.discount += disc; tot.tax += tax; tot.net += net;
      });
      Object.keys(tot).forEach(function (k) {
        document.querySelectorAll('[data-total="' + k + '"]').forEach(function (el) { el.textContent = fmt(tot[k]); });
      });
    }

    function wire(row) {
      var input = row.querySelector('.item-pick');
      if (input) {
        input.setAttribute('list', list.id);
        input.setAttribute('autocomplete', 'off');
        input.addEventListener('input', function () { if (found[input.value]) pick(input); else search(input); });
        input.addEventListener('change', function () { pick(input); });
      }
      row.addEventListener('input', calc);
      row.addEventListener('change', calc);
      var rm = row.querySelector('.rm');
      if (rm) rm.addEventListener('click', function () {
        if (tbody.rows.length > 1) row.remove(); else row.querySelectorAll('input').forEach(function (i) { if (i.type !== 'checkbox') i.value = ''; });
        calc();
      });
    }
    Array.prototype.forEach.call(tbody.rows, wire);
    document.querySelectorAll('.add-line[data-table="#' + table.id + '"]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var row = tpl.content.firstElementChild.cloneNode(true);
        tbody.appendChild(row); wire(row);
        var i = row.querySelector('.item-pick'); if (i) i.focus();
      });
    });
    calc();
  }
  document.querySelectorAll('table.inv-lines').forEach(setup);
})();
