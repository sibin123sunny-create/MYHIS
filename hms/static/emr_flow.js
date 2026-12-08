// EMR entry steps: "Save & next" on the orders step places what is in the basket first;
// "Save & complete EMR" on the medicines step adds a medicine still in the form first.
(function () {
  var next = document.querySelector('[data-flow-next]');
  if (next) next.addEventListener('click', function (ev) {
    var basket = document.querySelector('form.order-basket');
    if (!basket || !basket.querySelector('tbody tr')) return;  // nothing to order: just go on
    ev.preventDefault();
    var h = document.createElement('input');
    h.type = 'hidden'; h.name = 'then'; h.value = 'medications';
    basket.appendChild(h);
    basket.requestSubmit();
  });

  var done = document.querySelector('[data-flow-complete]');
  if (done) done.addEventListener('click', function (ev) {
    var rx = document.querySelector('form.add-box[action*="/medications"]');
    if (!rx) return;
    var picked = (rx.querySelector('[name=generic_id]') || {}).value || (rx.querySelector('[name=drug]') || {}).value;
    if (!picked || !picked.trim()) return;  // no medicine in the form: complete straight away
    ev.preventDefault();
    var h = rx.querySelector('input[name=complete]');
    if (!h) { h = document.createElement('input'); h.type = 'hidden'; h.name = 'complete'; h.value = '1'; rx.appendChild(h); }
    rx.requestSubmit(rx.querySelector('.form-actions button'));
  });
})();
