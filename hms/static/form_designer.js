/* Template heading designer (Master → Templates → heading): rows and elements drawn on a canvas, saved as
   JSON in the form's layout field. Server values come from <script type="application/json" id="designer-data">. */
(function () {
'use strict';
const DATA = JSON.parse(document.getElementById('designer-data').textContent);
const ELEMENTS = DATA.elements;
const MAX_COLS = DATA.max_cols;
const CAN_SAVE = DATA.can_save;
let layout = DATA.layout;
let sel = null;  // {b, c} — c is null when a whole block (header / row) is selected

const canvas = document.getElementById('canvas'), props = document.getElementById('props'), details = document.getElementById('details');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const newId = () => 'e' + Math.random().toString(36).slice(2, 8) + Date.now().toString(36).slice(-4);

function newElement(type) {
  const el = {id: newId(), type, label: ''};
  if (['checkbox', 'radio', 'combo'].includes(type)) el.options = type === 'checkbox' ? ['Option 1'] : ['Option 1', 'Option 2'];
  if (type === 'abbreviation') el.abbr = [];
  if (type === 'label') el.text = 'Label text';
  else el.label = ELEMENTS[type];
  return el;
}

function mock(el) {
  const dis = 'disabled tabindex="-1"';
  const cap = el.type === 'label' ? '' : `<div class="nf-cap">${esc(el.label) || '<span class="muted">(no caption)</span>'}${el.required ? '<b class="star">*</b>' : ''}</div>`;
  let ctl = '';
  switch (el.type) {
    case 'input': ctl = `<input ${dis} placeholder="${esc(el.placeholder)}">`; break;
    case 'abbreviation': ctl = `<textarea rows="2" ${dis} placeholder="${esc(el.placeholder)}"></textarea>` +
      (el.abbr && el.abbr.length ? `<div class="muted small">${el.abbr.map(a => '<b>' + esc(a[0]) + '</b> ' + esc(a[1])).join(' · ')}</div>` : ''); break;
    case 'checkbox': case 'radio':
      ctl = '<div class="nf-opts">' + (el.options || []).map(o => `<label class="check"><input type="${el.type}" ${dis}> ${esc(o)}</label>`).join('') + '</div>'; break;
    case 'combo': ctl = `<select ${dis}><option>${esc((el.options || [])[0] || '')}</option></select>`; break;
    case 'label': ctl = `<div class="nf-text">${el.label ? '<b>' + esc(el.label) + '</b> ' : ''}${esc(el.text)}</div>`; break;
    case 'date': ctl = `<input type="date" ${dis}>`; break;
    case 'datetime': ctl = `<input type="datetime-local" ${dis}>`; break;
    case 'time': ctl = `<input type="time" ${dis}>`; break;
    case 'image': ctl = el.image ? `<img class="nf-img" src="${esc(el.image)}" alt="">` : '<div class="dz-noimg">Upload an image in the properties →</div>'; break;
    case 'richtext': ctl = '<div class="nf-rt"><div class="nf-rt-bar"><b>B</b> <i>I</i> <u>U</u> • List</div><div class="nf-rich nf-rt-edit"></div></div>'; break;
  }
  return cap + ctl;
}

function render() {
  canvas.innerHTML = '';
  if (!layout.length) canvas.innerHTML = '<div class="dz-empty">Click <b>Header</b> or <b>Row</b>, or any form element on the left, to start the design.</div>';
  layout.forEach((b, bi) => {
    const blk = document.createElement('div');
    blk.className = 'dz-block dz-' + b.t + (sel && sel.b === bi && sel.c === null ? ' sel' : '');
    blk.dataset.b = bi;
    const ctl = `<span class="dz-ctl"><button type="button" data-act="up" title="Move up">▲</button><button type="button" data-act="down" title="Move down">▼</button><button type="button" data-act="del" title="Remove">✕</button></span>`;
    if (b.t === 'header') {
      blk.innerHTML = `<span class="dz-tag">Header</span>${ctl}<h4 class="nf-header">${esc(b.text) || '<span class="muted">(header text)</span>'}</h4>`;
    } else {
      blk.innerHTML = `<span class="dz-tag">Row · ${b.cols.length}/${MAX_COLS}</span>${ctl}<div class="nf-row cols-${Math.max(b.cols.length, 1)}"></div>`;
      const row = blk.querySelector('.nf-row');
      if (!b.cols.length) row.innerHTML = '<div class="dz-drop">Drop form elements here</div>';
      b.cols.forEach((el, ci) => {
        const d = document.createElement('div');
        d.className = 'nf-el dz-el nf-' + el.type + (sel && sel.b === bi && sel.c === ci ? ' sel' : '');
        d.dataset.c = ci;
        d.innerHTML = `<span class="dz-ctl"><button type="button" data-act="left" title="Move left">◀</button><button type="button" data-act="right" title="Move right">▶</button><button type="button" data-act="del" title="Remove">✕</button></span>` + mock(el);
        row.appendChild(d);
      });
      blk.addEventListener('dragover', ev => { ev.preventDefault(); blk.classList.add('over'); });
      blk.addEventListener('dragleave', () => blk.classList.remove('over'));
      blk.addEventListener('drop', ev => { ev.preventDefault(); ev.stopPropagation(); blk.classList.remove('over'); add(ev.dataTransfer.getData('text/plain'), bi); });
    }
    canvas.appendChild(blk);
  });
  renderProps();
}

function add(kind, intoBlock) {
  if (!kind) return;
  let at = sel ? sel.b + 1 : layout.length;
  if (kind === 'header' || kind === 'row') {
    layout.splice(at, 0, kind === 'header' ? {t: 'header', text: 'Header'} : {t: 'row', cols: []});
    sel = {b: at, c: null};
  } else {
    let bi = intoBlock ?? (sel ? sel.b : null);
    if (bi === null || !layout[bi] || layout[bi].t !== 'row' || layout[bi].cols.length >= MAX_COLS) {
      bi = intoBlock !== undefined && layout[intoBlock] && layout[intoBlock].t === 'row' ? intoBlock + 1 : at;
      layout.splice(bi, 0, {t: 'row', cols: []});
    }
    layout[bi].cols.push(newElement(kind));
    sel = {b: bi, c: layout[bi].cols.length - 1};
  }
  render();
}

function current() {
  if (!sel || !layout[sel.b]) return null;
  return sel.c === null ? layout[sel.b] : layout[sel.b].cols[sel.c];
}

function field(label, html) { return `<label>${label}${html}</label>`; }

function renderProps() {
  const x = current();
  props.hidden = !x; details.hidden = !!x;
  document.getElementById('tool-details').classList.toggle('on', !x);
  if (!x) return;
  let h = '';
  if (x.t === 'header') {
    h = '<h2>Header</h2>' + field('Text', `<input data-p="text" value="${esc(x.text)}" maxlength="200">`);
  } else if (x.t === 'row') {
    h = `<h2>Row</h2><p class="muted small">${x.cols.length} of ${MAX_COLS} elements. Click a form element on the left to add it to this row.</p>`;
  } else {
    h = `<h2>${ELEMENTS[x.type]}</h2>`;
    h += field(x.type === 'label' ? 'Caption (bold, optional)' : 'Caption', `<input data-p="label" value="${esc(x.label)}" maxlength="200">`);
    if (x.type === 'label') h += field('Text', `<textarea data-p="text" rows="3" maxlength="1000">${esc(x.text)}</textarea>`);
    if (x.type === 'input' || x.type === 'abbreviation') h += field('Placeholder', `<input data-p="placeholder" value="${esc(x.placeholder)}" maxlength="100">`);
    if (x.options) h += field('Options <span class="muted small">(one per line)</span>', `<textarea data-p="options" rows="5">${esc(x.options.join('\n'))}</textarea>`);
    if (x.type === 'abbreviation') h += field('Abbreviations <span class="muted small">(one per line: short = full text)</span>',
      `<textarea data-p="abbr" rows="5" placeholder="c/o = complains of">${esc((x.abbr || []).map(a => a[0] + ' = ' + a[1]).join('\n'))}</textarea>`);
    if (x.type === 'image') h += field('Image <span class="muted small">(PNG / JPEG, e.g. a body diagram to mark on)</span>', '<input type="file" accept="image/png,image/jpeg,image/webp" data-p="image">');
    if (x.type !== 'label' && x.type !== 'image') h += `<label class="check"><input type="checkbox" data-p="required" ${x.required ? 'checked' : ''}> Mandatory</label>`;
  }
  h += '<button type="button" class="btn small ghost" id="deselect">Done</button>';
  props.innerHTML = h;
  props.querySelectorAll('[data-p]').forEach(inp => inp.addEventListener(inp.type === 'file' ? 'change' : 'input', () => setProp(x, inp)));
  document.getElementById('deselect').onclick = () => { sel = null; render(); };
}

function setProp(x, inp) {
  const p = inp.dataset.p;
  if (p === 'required') x.required = inp.checked;
  else if (p === 'options') x.options = inp.value.split('\n').map(s => s.trim()).filter(Boolean);
  else if (p === 'abbr') x.abbr = inp.value.split('\n').map(l => l.split('=')).filter(a => a.length >= 2)
    .map(a => [a[0].trim(), a.slice(1).join('=').trim()]).filter(a => a[0] && a[1] && !/\s/.test(a[0]));
  else if (p === 'image') { loadImage(inp.files[0], x); return; }
  else x[p] = inp.value;
  // redraw the canvas only (the properties panel keeps focus)
  const keep = sel; const focus = document.activeElement; render(); sel = keep;
  if (focus && focus.dataset.p) { const again = props.querySelector(`[data-p="${focus.dataset.p}"]`); if (again && again.type !== 'file') { again.focus(); try { again.setSelectionRange(focus.selectionStart, focus.selectionEnd); } catch (e) {} } }
}

function loadImage(file, x) {
  if (!file) return;
  const r = new FileReader();
  r.onload = () => {
    const img = new Image();
    img.onload = () => {
      const w = Math.min(img.naturalWidth, 900), h = Math.round(img.naturalHeight * w / img.naturalWidth);
      const c = document.createElement('canvas'); c.width = w; c.height = h;
      const ctx = c.getContext('2d'); ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, w, h); ctx.drawImage(img, 0, 0, w, h);
      x.image = c.toDataURL('image/jpeg', 0.85);
      if (x.image.length > 1400000) { alert(hmsT('The image is too large; use a smaller picture.')); x.image = ''; }
      render();
    };
    img.onerror = () => alert(hmsT('This file could not be read as an image.'));
    img.src = r.result;
  };
  r.readAsDataURL(file);
}

canvas.addEventListener('click', ev => {
  const blk = ev.target.closest('.dz-block');
  if (!blk) { sel = null; render(); return; }
  const bi = +blk.dataset.b, elNode = ev.target.closest('.dz-el'), ci = elNode ? +elNode.dataset.c : null;
  const act = ev.target.closest('[data-act]');
  if (act) {
    const a = act.dataset.act;
    if (ci !== null) {
      const cols = layout[bi].cols;
      if (a === 'del') { cols.splice(ci, 1); sel = {b: bi, c: null}; }
      else { const j = a === 'left' ? ci - 1 : ci + 1; if (j >= 0 && j < cols.length) { [cols[ci], cols[j]] = [cols[j], cols[ci]]; sel = {b: bi, c: j}; } }
    } else {
      if (a === 'del') { if (layout[bi].t === 'row' && layout[bi].cols.length && !confirm(hmsT('Remove this row and its elements?'))) return; layout.splice(bi, 1); sel = null; }
      else { const j = a === 'up' ? bi - 1 : bi + 1; if (j >= 0 && j < layout.length) { [layout[bi], layout[j]] = [layout[j], layout[bi]]; sel = {b: j, c: null}; } }
    }
  } else {
    sel = {b: bi, c: ci};
  }
  render();
});
canvas.addEventListener('dragover', ev => ev.preventDefault());
canvas.addEventListener('drop', ev => { ev.preventDefault(); sel = null; add(ev.dataTransfer.getData('text/plain')); });

document.querySelectorAll('.dz-item').forEach(b => {
  b.addEventListener('click', () => add(b.dataset.add));
  b.addEventListener('dragstart', ev => ev.dataTransfer.setData('text/plain', b.dataset.add));
});
document.getElementById('tool-details').onclick = () => { sel = null; render(); };
document.getElementById('tool-preview').onclick = ev => { canvas.classList.toggle('preview'); ev.currentTarget.classList.toggle('on'); };
document.addEventListener('keydown', ev => { if (ev.key === 'Escape' && sel) { sel = null; render(); } });
document.getElementById('designer').addEventListener('submit', () => { document.getElementById('layout-json').value = JSON.stringify(layout); });
if (!CAN_SAVE) document.querySelectorAll('.dz-palette button').forEach(b => b.disabled = true);
render();
})();
