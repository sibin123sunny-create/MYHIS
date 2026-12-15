// Patient registration form behaviour: tabs, age, photo, repeating lists, same-as-patient,
// and a client-side mandatory check (the server validates again).
(() => {
  const form = document.getElementById('regForm');
  if (!form) return;

  // ---------- tabs ----------
  const activate = (group, id) => {
    group.querySelectorAll('.tab').forEach(b => {
      const on = b.dataset.tab === id;
      b.classList.toggle('on', on);
      const panel = document.getElementById(b.dataset.tab);
      if (panel) panel.classList.toggle('on', on);
    });
  };
  document.querySelectorAll('.tabs').forEach(group => {
    const first = group.querySelector('.tab');
    group.querySelectorAll('.tab').forEach(b => b.addEventListener('click', () => activate(group, b.dataset.tab)));
    if (first) activate(group, first.dataset.tab);
  });
  const reveal = el => { // open every tab that contains el
    let panel = el.closest('.tab-panel');
    while (panel) {
      const btn = document.querySelector(`.tab[data-tab="${panel.id}"]`);
      if (btn) activate(btn.closest('.tabs'), panel.id);
      panel = panel.parentElement.closest('.tab-panel');
    }
  };
  const firstErr = form.querySelector('.has-err');
  if (firstErr) reveal(firstErr);

  // ---------- age from date of birth ----------
  const dob = document.getElementById('f_date_of_birth'), ageBox = document.getElementById('ageBox');
  const showAge = () => {
    if (!dob || !ageBox) return;
    if (!dob.value) { ageBox.value = ''; return; }
    const b = new Date(dob.value + 'T00:00'), t = new Date();
    let y = t.getFullYear() - b.getFullYear(), m = t.getMonth() - b.getMonth(), d = t.getDate() - b.getDate();
    if (d < 0) m--;
    if (m < 0) { y--; m += 12; }
    if (y < 0) { ageBox.value = ''; return; }
    if (y >= 2) ageBox.value = `${y} Y`;
    else { const days = Math.floor((t - b) / 864e5); ageBox.value = y * 12 + m > 0 ? `${y * 12 + m} M` : `${days} D`; }
  };
  if (dob) { dob.addEventListener('change', showAge); showAge(); }

  // ---------- photo ----------
  const photoInput = document.getElementById('photoInput'), camera = document.getElementById('cameraInput');
  const preview = document.getElementById('photoPreview'), empty = document.getElementById('photoEmpty');
  const showPhoto = file => {
    if (!file) return;
    preview.src = URL.createObjectURL(file); preview.hidden = false; if (empty) empty.hidden = true;
  };
  if (photoInput) photoInput.addEventListener('change', () => showPhoto(photoInput.files[0]));
  if (camera) camera.addEventListener('change', () => {
    const file = camera.files[0];
    if (!file) return;
    const dt = new DataTransfer(); dt.items.add(file); photoInput.files = dt.files; showPhoto(file);
  });

  // ---------- repeating lists (documents, insurance) ----------
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const editors = [...document.querySelectorAll('.list-editor')].map(root => {
    const hidden = root.querySelector('input[type=hidden]');
    const cols = JSON.parse(root.dataset.cols);
    const inputs = [...root.querySelectorAll('[data-sub]')];
    const thead = root.querySelector('thead'), tbody = root.querySelector('tbody');
    let rows = JSON.parse(hidden.value || '[]');
    let editing = null; // original row object being edited (keeps hidden-field values)

    const render = () => {
      hidden.value = JSON.stringify(rows);
      thead.innerHTML = rows.length ? `<tr>${cols.map(c => `<th>${esc(c.label)}</th>`).join('')}<th></th></tr>` : '';
      tbody.innerHTML = rows.length ? '' : `<tr><td class="muted center empty">No entries yet</td></tr>`;
      rows.forEach((r, i) => {
        const tr = document.createElement('tr');
        tr.innerHTML = cols.map(c => `<td>${esc(r[c.key])}</td>`).join('') +
          `<td class="right nowrap"><button type="button" class="link" data-edit="${i}">Edit</button> · <button type="button" class="link danger-link" data-del="${i}">Remove</button></td>`;
        tbody.appendChild(tr);
      });
    };
    const reset = () => inputs.forEach(i => { i.value = i.dataset.default || ''; i.classList.remove('invalid'); });
    const dirty = () => inputs.some(i => i.value.trim() && i.value !== (i.dataset.default || ''));
    const add = () => {
      let ok = true;
      inputs.forEach(i => {
        const bad = i.hasAttribute('data-required') && !i.value.trim();
        i.classList.toggle('invalid', bad); if (bad) ok = false;
      });
      const val = k => (inputs.find(i => i.dataset.sub === k) || {}).value;
      const from = val('doc_valid_from') || val('ins_valid_from'), to = val('doc_valid_to') || val('ins_valid_to');
      if (from && to && to < from) { alert(hmsT("'Valid to' is before 'Valid from'.")); ok = false; }
      if (!ok) { reveal(root); return false; }
      const row = { ...(editing || {}) };
      inputs.forEach(i => row[i.dataset.sub] = i.value.trim());
      rows.push(row); editing = null; reset(); render();
      root.querySelector('.add-row').textContent = root.querySelector('.add-row').dataset.label;
      return true;
    };
    const btn = root.querySelector('.add-row');
    btn.dataset.label = btn.textContent;
    btn.addEventListener('click', add);
    tbody.addEventListener('click', e => {
      const t = e.target;
      if (t.dataset.del !== undefined) { rows.splice(+t.dataset.del, 1); render(); }
      if (t.dataset.edit !== undefined) {
        if (dirty() && !add()) return;
        const i = +t.dataset.edit; editing = rows[i]; rows.splice(i, 1);
        inputs.forEach(inp => inp.value = editing[inp.dataset.sub] ?? '');
        btn.textContent = '✓ Update'; render();
      }
    });
    render();
    return { dirty, add };
  });

  // ---------- next of kin: same address as patient ----------
  const same = document.getElementById('sameAsPatient');
  if (same) same.addEventListener('change', () => {
    if (!same.checked) return;
    form.querySelectorAll('[name^="kin_home_"]').forEach(el => {
      const part = el.name.slice('kin_home_'.length);
      const src = form.elements[part === 'mobile' ? 'phone' : part === 'email' ? 'email' : 'home_' + part];
      if (src) el.value = src.value;
    });
  });

  // ---------- submit: mandatory check ----------
  form.addEventListener('submit', e => {
    for (const ed of editors) if (ed.dirty() && !ed.add()) { e.preventDefault(); return; }
    let first = null;
    form.querySelectorAll('[name][data-required]').forEach(el => {
      const bad = !el.value.trim();
      el.classList.toggle('invalid', bad);
      if (bad && !first) first = el;
    });
    form.querySelectorAll('.list-editor').forEach(root => {
      const empty = root.dataset.mandatory === '1' &&
        JSON.parse(root.querySelector('input[type=hidden]').value).length === 0;
      root.classList.toggle('has-err', empty);
      if (empty && !first) first = root;
    });
    if (first) {
      e.preventDefault(); reveal(first);
      (first.matches('input,select,textarea') ? first : first.querySelector('input,select')).focus();
      first.scrollIntoView({ block: 'center' });
    }
  });
})();
