/* Conditional sub-questions on Blood Bank donor questionnaires (main answer -> show/hide child rows). */
(function () {
  var form = document.querySelector("[data-bb-q-form]");
  if (!form) return;
  function syncSubs() {
    var subs = form.querySelectorAll("[data-parent-id]");
    subs.forEach(function (box) {
      var pid = box.getAttribute("data-parent-id");
      var trig = (box.getAttribute("data-trigger") || "").toLowerCase();
      var chosen = "";
      var radios = form.querySelectorAll('input[name="q_' + pid + '"]');
      if (radios.length && radios[0].type === "radio") {
        radios.forEach(function (r) { if (r.checked) chosen = r.value; });
      } else {
        var el = form.querySelector('[name="q_' + pid + '"]');
        if (el) chosen = el.value || "";
      }
      var show = chosen.trim().toLowerCase() === trig;
      box.hidden = !show;
      box.querySelectorAll("input, select, textarea").forEach(function (ctrl) {
        if (!show) ctrl.disabled = true;
        else ctrl.disabled = false;
      });
    });
  }
  form.addEventListener("change", syncSubs);
  form.addEventListener("input", syncSubs);
  syncSubs();
})();
