// Filling in template notes: abbreviation expansion, drawing on images, rich text.
// initNoteFields(root) sets up the fields inside root (also for fields loaded later, e.g. in the EMR entry).
window.initNoteFields = function (root) {
  // Abbreviation: typing a short form and then a space (or Enter) replaces it with the full text.
  root.querySelectorAll('textarea.nf-abbr').forEach(function (ta) {
    var pairs = {};
    try { JSON.parse(ta.dataset.abbr || '[]').forEach(function (p) { pairs[p[0].toLowerCase()] = p[1]; }); } catch (e) {}
    if (!Object.keys(pairs).length) return;
    ta.addEventListener('input', function (ev) {
      if (ev.inputType !== 'insertText' && ev.inputType !== 'insertLineBreak') return;
      var pos = ta.selectionStart, before = ta.value.slice(0, pos);
      var m = before.match(/(^|\s)(\S+)(\s)$/);  // a word just ended by a space or new line
      if (!m) return;
      var full = pairs[m[2].toLowerCase()];
      if (!full) return;
      var start = pos - m[2].length - 1;
      ta.value = ta.value.slice(0, start) + full + ta.value.slice(pos - 1);
      ta.selectionStart = ta.selectionEnd = start + full.length + 1;
    });
  });

  // Image: the designer's picture on a canvas the user can draw on; saved as a JPEG data URL.
  root.querySelectorAll('.nf-draw').forEach(function (box) {
    var canvas = box.querySelector('canvas'), input = box.querySelector('input[type=hidden]');
    var ctx = canvas.getContext('2d'), drawn = false, down = false;
    var disabled = !!box.closest('fieldset[disabled]');
    function load(src) {
      var img = new Image();
      img.onload = function () {
        var w = Math.min(img.naturalWidth, 900), h = Math.round(img.naturalHeight * w / img.naturalWidth);
        canvas.width = w; canvas.height = h;
        ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, w, h);
        ctx.drawImage(img, 0, 0, w, h);
      };
      img.src = src;
    }
    load(box.dataset.start || box.dataset.base);
    function at(ev) {
      var r = canvas.getBoundingClientRect();
      return [(ev.clientX - r.left) * canvas.width / r.width, (ev.clientY - r.top) * canvas.height / r.height];
    }
    canvas.addEventListener('pointerdown', function (ev) {
      if (disabled) return;
      down = true; canvas.setPointerCapture(ev.pointerId);
      var p = at(ev); ctx.beginPath(); ctx.moveTo(p[0], p[1]);
      ctx.strokeStyle = '#d61f1f'; ctx.lineWidth = Math.max(2, canvas.width / 250); ctx.lineCap = ctx.lineJoin = 'round';
    });
    canvas.addEventListener('pointermove', function (ev) {
      if (!down) return;
      var p = at(ev); ctx.lineTo(p[0], p[1]); ctx.stroke(); drawn = true;
    });
    ['pointerup', 'pointercancel'].forEach(function (t) { canvas.addEventListener(t, function () { down = false; }); });
    box.querySelector('[data-clear]').addEventListener('click', function () {
      drawn = false; input.value = ''; load(box.dataset.base);
    });
    var form = box.closest('form');
    if (form) form.addEventListener('submit', function () {
      if (drawn) input.value = canvas.toDataURL('image/jpeg', 0.85);
    });
  });

  // Rich text: a small toolbar; the HTML goes into the hidden input when the form is sent.
  root.querySelectorAll('.nf-rt').forEach(function (rt) {
    var edit = rt.querySelector('.nf-rt-edit'), input = rt.querySelector('input[type=hidden]');
    if (rt.closest('fieldset[disabled]')) edit.contentEditable = 'false';
    rt.querySelectorAll('[data-cmd]').forEach(function (b) {
      b.addEventListener('mousedown', function (ev) { ev.preventDefault(); document.execCommand(b.dataset.cmd); });
    });
    var form = rt.closest('form');
    if (form) form.addEventListener('submit', function () { input.value = edit.innerHTML; });
  });
};
window.initNoteFields(document);
