/* Page behaviours that used to be inline <script> blocks. Loaded on every page (after the content); each part
   starts only when its page's element is present. Values from the server come from data- attributes or a
   <script type="application/json" id="…"> block (data, not code). */
(function () {
  'use strict';
  var doc = document;
  var $ = function (id) { return doc.getElementById(id); };
  function page(selector, fn) { var el = doc.querySelector(selector); if (el) fn(el); }
  function json(id, fallback) {
    var el = $(id);
    if (!el) return fallback;
    try { return JSON.parse(el.textContent); } catch (e) { return fallback; }
  }

  /* ================= Front office ================= */

  /* Appointments → book / reschedule */
  page('#bookForm', function (form) {
    var doctor = $('doctor_id'), day = $('appt_date'), time = $('appt_time'), slotsBox = $('slots');
    var keepTime = form.dataset.keepTime || '', keepDoctor = form.dataset.keepDoctor || '', keepDate = form.dataset.keepDate || '';
    var fmt = function (t) { var p = t.split(':').map(Number), h = p[0], m = p[1], ap = h < 12 ? 'AM' : 'PM'; h = h % 12 || 12; return h + ':' + String(m).padStart(2, '0') + ' ' + ap; };

    function loadSlots() {
      if (!doctor.value || !day.value) return;
      slotsBox.innerHTML = '<span class="muted small">Loading…</span>';
      hmsJSON(form.dataset.slotsUrl + '?doctor_id=' + doctor.value + '&date=' + day.value).then(function (list) {
        if (keepTime && doctor.value === keepDoctor && day.value === keepDate && list.indexOf(keepTime) < 0) { list.push(keepTime); list.sort(); }
        if (list.indexOf(time.value) < 0) time.value = '';
        slotsBox.innerHTML = list.length ? '' : '<span class="muted small">No free slots on this day.</span>';
        list.forEach(function (t) {
          var b = doc.createElement('button');
          b.type = 'button'; b.className = 'slot' + (t === time.value ? ' on' : ''); b.textContent = fmt(t);
          b.addEventListener('click', function () {
            time.value = t; slotsBox.querySelectorAll('.slot').forEach(function (x) { x.classList.remove('on'); }); b.classList.add('on');
          });
          slotsBox.appendChild(b);
        });
      }, function (err) { hmsShowError(slotsBox, err, 'span'); });
    }
    var clinicF = $('clinic_filter');
    if (clinicF) clinicF.addEventListener('change', function () {
      var c = clinicF.value;
      doctor.querySelectorAll('option[data-clinic]').forEach(function (o) { o.hidden = !!c && o.dataset.clinic !== c; });
      doctor.querySelectorAll('optgroup').forEach(function (g) { g.hidden = ![].some.call(g.children, function (o) { return !o.hidden; }); });
      if (doctor.selectedOptions[0] && doctor.selectedOptions[0].hidden) { doctor.value = ''; loadSlots(); }
    });
    doctor.addEventListener('change', loadSlots);
    day.addEventListener('change', loadSlots);
    loadSlots();

    var modeNew = function () { var r = doc.querySelector('[name=patient_mode]:checked'); return r && r.value === 'new'; };
    var syncMode = function () {
      if (!$('guestBox')) return;
      $('guestBox').hidden = !modeNew(); $('registeredBox').hidden = modeNew();
    };
    doc.querySelectorAll('[name=patient_mode]').forEach(function (r) { r.addEventListener('change', syncMode); });
    syncMode();

    form.addEventListener('submit', function (e) {
      if ($('guestBox') && modeNew()) {
        var n = doc.querySelector('[name=guest_name]'), ph = $('guestPhone');
        if (!n.value.trim() || !ph.value.trim()) { e.preventDefault(); alert(hmsT('Enter the patient\'s name and mobile number.')); return; }
      } else if ($('guestBox') && !$('patient_id').value) { e.preventDefault(); alert(hmsT('Select a patient.')); return; }
      if (!time.value) { e.preventDefault(); alert(hmsT('Pick a time slot.')); }
    });

    // Choosing a registered patient found by mobile number switches back to "Registered patient".
    var pick = function (id, label) {
      $('patient_id').value = id; $('patientLabel').textContent = label;
      $('patientPicked').hidden = false; $('patientSearchBox').hidden = true;
      doc.querySelector('[name=patient_mode][value=registered]').checked = true; syncMode();
    };
    var searchUrl = form.dataset.searchUrl;
    var matchList = $('phoneMatchList');
    if (matchList) matchList.addEventListener('click', function (e) {
      if (!e.target.classList.contains('use-match')) return;
      e.preventDefault(); var li = e.target.closest('li'); pick(li.dataset.id, li.dataset.label);
    });
    var guestPhone = $('guestPhone'), ptimer;
    if (guestPhone) guestPhone.addEventListener('input', function () {
      clearTimeout(ptimer);
      ptimer = setTimeout(function () {
        var digits = guestPhone.value.replace(/\D/g, '');
        if (digits.length < 6) { $('phoneMatches').hidden = true; return; }
        hmsJSON(searchUrl + '?q=' + encodeURIComponent(guestPhone.value.trim())).then(function (found) {
          var list = found.filter(function (p) { return (p.phone || '').replace(/\D/g, '') === digits; });
          matchList.innerHTML = '';
          list.forEach(function (p) {
            var li = doc.createElement('li'), label = p.name + ' · ' + p.mrn + (p.phone ? ' · ' + p.phone : '');
            li.dataset.id = p.id; li.dataset.label = label;
            li.append(label + ' — ');
            var a = doc.createElement('a'); a.href = '#'; a.className = 'use-match'; a.textContent = hmsT('Use this patient');
            li.append(a); matchList.append(li);
          });
          $('phoneMatches').hidden = !list.length;
        }, function (err) { hmsShowError(matchList, err, 'li'); $('phoneMatches').hidden = false; });
      }, 300);
    });

    var search = $('patientSearch'), results = $('patientResults'), timer;
    if (!search) return;
    search.addEventListener('input', function () {
      clearTimeout(timer);
      timer = setTimeout(function () {
        var q = search.value.trim();
        results.innerHTML = '';
        if (q.length < 2) return;
        hmsJSON(searchUrl + '?q=' + encodeURIComponent(q)).then(function (list) {
          if (!list.length) { results.innerHTML = '<li class="muted">No match</li>'; return; }
          list.forEach(function (p) {
            var li = doc.createElement('li');
            li.textContent = p.name + ' · ' + p.mrn + (p.phone ? ' · ' + p.phone : '');
            li.addEventListener('click', function () { pick(p.id, li.textContent); results.innerHTML = ''; });
            results.appendChild(li);
          });
        }, function (err) { hmsShowError(results, err, 'li'); });
      }, 250);
    });
    var change = $('changePatient');
    if (change) change.addEventListener('click', function () {
      $('patient_id').value = ''; $('patientPicked').hidden = true; $('patientSearchBox').hidden = false; search.focus();
    });
  });

  /* Encounters → new / edit: insurance box; encounter types (and fees) of the chosen doctor, follow-up suggested */
  page('#payerSel', function (payer) {
    var ins = $('insuranceBox');
    if (ins) { var sync = function () { ins.hidden = payer.value !== 'Insurance'; }; payer.addEventListener('change', sync); sync(); }
    var corp = $('corporateBox');
    if (corp) { var csync = function () { corp.hidden = payer.value !== 'Corporate'; }; payer.addEventListener('change', csync); csync(); }
    var sugg = json('visit-suggestions', {}), types = json('doctor-types', {}), d = $('doctorSel'), et = $('encTypeSel');
    if (!d || !et) return;
    d.addEventListener('change', function () {
      var list = types[d.value] || [], follow = !!sugg[d.value], pick = null;
      et.innerHTML = '';
      if (!list.length) {
        var none = document.createElement('option');
        none.value = ''; none.textContent = d.value ? hmsT('No encounter types set for this doctor') : hmsT('Choose the doctor first');
        et.appendChild(none);
      }
      list.forEach(function (t) {
        var o = document.createElement('option');
        o.value = t.id; o.textContent = t.name + ' — ' + Number(t.fee).toFixed(2) + (t.couple ? ' (couple visit)' : '');
        et.appendChild(o);
        if (pick === null && (follow ? t.follow_up : (!t.follow_up && !t.couple && t.base === 'OP'))) pick = t.id;
      });
      if (pick === null && list.length) pick = list[0].id;
      if (pick !== null) et.value = pick;
    });
  });

  /* Dental chart: quick selections (full mouth, arches, quadrants) and the count of selected teeth */
  page('#odontogram', function (box) {
    var boxes = function () { return box.querySelectorAll('input[name=tooth]'); }, out = $('toothCount');
    var count = function () {
      var n = 0; boxes().forEach(function (c) { if (c.checked) n++; });
      if (out) out.textContent = n ? n + hmsT(' tooth/teeth selected') : hmsT('Select teeth on the chart');
    };
    box.querySelectorAll('[data-teeth]').forEach(function (b) {
      b.addEventListener('click', function () {
        var want = b.getAttribute('data-teeth').split(',');
        boxes().forEach(function (c) { c.checked = want.indexOf(c.value) >= 0; });
        count();
      });
    });
    box.addEventListener('change', count);
    count();
  });

  /* ER board: reload every N seconds unless the user is choosing something on it */
  page('#erBoard', function (el) {
    var secs = parseInt(el.getAttribute('data-refresh'), 10) || 60;
    setInterval(function () {
      var a = document.activeElement;
      if (a && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName)) return;
      var u = new URL(window.location.href);
      u.searchParams.set('auto', '1');  // an automatic refresh: not user activity (idle timeout)
      window.location.replace(u.toString());
    }, secs * 1000);
  });

  /* Periodontal chart: a digit typed in a site moves to the next input (probing a whole arch quickly) */
  page('#perioForm', function (form) {
    var inputs = Array.prototype.slice.call(form.querySelectorAll('input.perio-in'));
    inputs.forEach(function (el, i) {
      el.addEventListener('input', function () {
        var v = el.value;
        if (!/^-?[0-9]+$/.test(v)) return;
        var full = el.getAttribute('maxlength') === '1' || v.length >= 2 || (v !== '1' && v !== '-');
        if (full && inputs[i + 1]) inputs[i + 1].focus();
      });
    });
  });

  /* Encounters → new: patient search */
  page('#patientSearch[data-create-url]', function (search) {
    var results = $('patientResults'), timer;
    search.addEventListener('input', function () {
      clearTimeout(timer);
      timer = setTimeout(function () {
        var q = search.value.trim(); results.innerHTML = '';
        if (q.length < 2) return;
        hmsJSON(search.dataset.searchUrl + '?q=' + encodeURIComponent(q)).then(function (list) {
          if (!list.length) { results.innerHTML = '<li class="muted">No match</li>'; return; }
          list.forEach(function (p) {
            var li = doc.createElement('li');
            li.textContent = p.name + ' · ' + p.mrn + (p.phone ? ' · ' + p.phone : '');
            li.addEventListener('click', function () { location.href = search.dataset.createUrl + '?patient_id=' + p.id; });
            results.appendChild(li);
          });
        }, function (err) { hmsShowError(results, err, 'li'); });
      }, 250);
    });
  });

  /* Encounter view: quick phrases added to the note */
  doc.addEventListener('click', function (ev) {
    var btn = ev.target.closest && ev.target.closest('[data-add-note]');
    if (!btn) return;
    var ta = btn.closest('form').querySelector('textarea'), v = ta.value.trim();
    if (v.indexOf(btn.textContent) < 0) ta.value = v ? v + '. ' + btn.textContent : btn.textContent;
    ta.focus();
  });

  /* Billing → new invoice: tick services, running total */
  page('form.invoice-pick', function (form) {
    var all = form.querySelector('.pick-all');
    if (!all) return;
    var boxes = form.querySelectorAll('input[name=order_id]'), out = form.querySelector('.pick-total');
    function total() {
      var t = 0, n = 0;
      boxes.forEach(function (b) { if (b.checked) { t += parseFloat(b.dataset.amount); n++; } });
      out.textContent = t.toFixed(2);
      all.checked = n === boxes.length; all.indeterminate = n > 0 && n < boxes.length;
    }
    all.addEventListener('change', function () { boxes.forEach(function (b) { b.checked = all.checked; }); total(); });
    boxes.forEach(function (b) { b.addEventListener('change', total); });
    form.addEventListener('submit', function (ev) {
      if (![].some.call(boxes, function (b) { return b.checked; })) { ev.preventDefault(); alert(hmsT('Tick the services to bill.')); }
    });
    total();
  });

  /* Patient registration: filter today's bookings */
  page('#bookingSearch', function (q) {
    var rows = doc.querySelectorAll('#bookingList tbody tr[data-text]'), none = doc.querySelector('#bookingList .no-match');
    q.addEventListener('input', function () {
      var t = q.value.trim().toLowerCase(), shown = 0;
      rows.forEach(function (r) { r.hidden = !!t && r.dataset.text.indexOf(t) < 0; if (!r.hidden) shown++; });
      none.hidden = shown > 0;
    });
  });

  /* Doctor profile: clinic ↔ department */
  page('#clinicSel', function (c) {
    var d = $('deptSel');
    if (!d) return;
    c.addEventListener('change', function () { var o = c.selectedOptions[0]; if (o && o.dataset.dept) d.value = o.dataset.dept; });
    d.addEventListener('change', function () { // keep only clinics of the chosen department
      [].forEach.call(c.options, function (o) { o.hidden = !!(o.dataset.dept && d.value && o.dataset.dept !== d.value); });
      if (c.selectedOptions[0] && c.selectedOptions[0].hidden) c.value = '';
    });
  });

  /* Employees → form: clinician section for clinician types */
  page('#userType', function (type) {
    var sec = $('clinicianSection');
    if (!sec) return;
    var clin = json('clinician-types', []), hasDoctor = type.dataset.hasDoctor === '1';
    var sync = function () { sec.hidden = clin.indexOf(type.value) < 0 && !hasDoctor; };
    type.addEventListener('change', sync); sync();
  });

  /* Employee picker (add doctor / user from an employee) */
  page('#empSel', function (sel) {
    var emps = json('employee-candidates', []), card = $('empDetails'), fresh = $('empNew');
    var name = fresh && fresh.querySelector('[name=emp_full_name]');
    var sync = function () {
      var e = null;
      emps.forEach(function (x) { if (String(x.id) === sel.value) e = x; });
      card.hidden = !e;
      if (e) card.querySelectorAll('[data-k]').forEach(function (dd) {
        var k = dd.dataset.k;
        dd.hidden = dd.previousElementSibling.hidden = !(k in e);  // e.g. no doctor-profile row when adding a doctor
        dd.textContent = e[k] || '—';
      });
      if (fresh) { fresh.hidden = sel.value !== 'new'; name.required = sel.value === 'new'; }
    };
    sel.addEventListener('change', sync); sync();
  });

  /* Users → form: privilege grid */
  page('table.priv', function () {
    var boxes = function () { return [].slice.call(doc.querySelectorAll('table.priv input[name^="p:"]')); };
    var rowSync = function (tr) {
      var bs = [].filter.call(tr.querySelectorAll('input[name^="p:"]'), function (b) { return !b.disabled; });
      tr.querySelector('.row-all').checked = bs.length > 0 && bs.every(function (b) { return b.checked; });
    };
    doc.querySelectorAll('table.priv tr[data-menu]').forEach(function (tr) {
      tr.querySelector('.row-all').addEventListener('change', function (e) {
        tr.querySelectorAll('input[name^="p:"]').forEach(function (b) { if (!b.disabled) b.checked = e.target.checked; });
      });
      tr.querySelectorAll('input[name^="p:"]').forEach(function (b) {
        b.addEventListener('change', function () {
          var view = tr.querySelector('[data-action="view"]');
          if (b.checked && view && !view.disabled) view.checked = true;  // any action needs view
          if (!b.checked && b === view) tr.querySelectorAll('input[name^="p:"]').forEach(function (x) { if (!x.disabled) x.checked = false; });
          rowSync(tr);
        });
      });
      rowSync(tr);
    });
    var sources = json('privilege-sources', []), copy = $('copyFrom');
    if (copy) copy.addEventListener('change', function () {
      var s = null;
      sources.forEach(function (x) { if (String(x.id) === copy.value) s = x; });
      if (!s) return;
      boxes().forEach(function (b) { if (!b.disabled) b.checked = s.privs.indexOf(b.name.slice(2)) >= 0; });
      doc.querySelectorAll('table.priv tr[data-menu]').forEach(rowSync);
    });
    var admin = $('isAdmin'), sec = $('privSection');
    var syncAdmin = function () { sec.hidden = admin && admin.checked; };
    if (admin && sec) { admin.addEventListener('change', syncAdmin); syncAdmin(); }
  });

  /* Settings → registration fields */
  page('#sectionInput', function (input) {
    var btns = doc.querySelectorAll('.sec-btn');
    var show = function (key) {
      btns.forEach(function (b) { b.classList.toggle('on', b.dataset.sec === key); });
      doc.querySelectorAll('.sec-panel').forEach(function (p) { p.hidden = p.id !== 'sec-' + key; });
      input.value = key;
    };
    btns.forEach(function (b) { b.addEventListener('click', function () { show(b.dataset.sec); }); });
    show(input.value || 'personal');

    // Mandatory only makes sense when visible; a list's row fields follow the list's visibility.
    var sync = function () {
      doc.querySelectorAll('tr').forEach(function (tr) {
        var v = tr.querySelector('.vis'), m = tr.querySelector('.man');
        if (!v) return;
        var parent = v.dataset.parent && doc.querySelector('.vis[data-key="' + v.dataset.parent + '"]');
        var on = v.checked && (!parent || parent.checked);
        tr.classList.toggle('off', !on);
        if (m && !v.disabled) { m.disabled = !v.checked; if (!v.checked) m.checked = false; }
      });
    };
    doc.addEventListener('change', function (e) { if (e.target.matches('.vis, .man')) sync(); });
    doc.querySelectorAll('[data-bulk]').forEach(function (b) {
      b.addEventListener('click', function () {
        b.closest('.sec-panel').querySelectorAll('.vis:not(:disabled)').forEach(function (v) { v.checked = b.dataset.bulk === 'v1'; });
        sync();
      });
    });
    sync();
  });

  /* ================= Clinical ================= */

  /* EMR chart → allergies: allergen suggestions per type, reaction rows */
  page('#allergy-form', function (f) {
    var lists = json('allergy-lists', {});
    var hints = {'Drug': hmsT('Choose the generic from the Generic Master: prescribing and dispensing are checked against it (and its combinations).'),
                 'Drug class': hmsT('Every generic whose class (Generic Master) contains this text is checked, e.g. Penicillin.'),
                 'Food': hmsT('Shown on the banner; not checked against medicines.'), 'Other': hmsT('Shown on the banner; not checked against medicines.')};
    var type = f.querySelector('[name=allergen_type]'), dl = $('allergen-list'), hint = f.querySelector('.allergen-hint');
    function upd() {
      dl.innerHTML = '';
      (lists[type.value] || []).forEach(function (v) { var o = doc.createElement('option'); o.value = v; dl.appendChild(o); });
      hint.textContent = hints[type.value] || '';
    }
    type.addEventListener('change', upd); upd();
    f.querySelector('.add-rx').addEventListener('click', function () {
      var row = $('reaction-tpl').content.firstElementChild.cloneNode(true);
      f.querySelector('.reaction-rows').appendChild(row); row.querySelector('input').focus();
    });
  });

  /* Prescribing form: allergy / interaction check before saving (the server checks again) */
  page('form.rx-form[data-check-url]', function (form) {
    var box = form.querySelector('.allergy-warn');
    var rxBox = form.querySelector('.rx-warn'), rxReason = form.querySelector('[name=interaction_reason]');
    var url = form.dataset.checkUrl;
    function fill(ul, items) {
      ul.innerHTML = '';
      items.forEach(function (it) {
        var li = doc.createElement('li');
        if (typeof it === 'string') { li.textContent = it; }
        else {
          li.className = 'sev-' + it.severity.toLowerCase();
          var b = doc.createElement('strong'); b.textContent = it.text; li.appendChild(b);
          if (it.advice) { var a = doc.createElement('div'); a.className = 'small'; a.textContent = hmsT('Advice: ') + it.advice; li.appendChild(a); }
        }
        ul.appendChild(li);
      });
    }
    // a different medicine needs a new check
    form.addEventListener('change', function (ev) {
      if (ev.target.name !== 'allergy_reason' && ev.target.name !== 'interaction_reason') { delete form.dataset.warned; }
    });
    form.addEventListener('submit', function (ev) {
      if (ev.defaultPrevented || form.dataset.checked) return;
      ev.preventDefault();
      var gid = form.querySelector('[name=generic_id]').value, drug = form.querySelector('[name=drug]').value;
      var key = gid ? 'g' + gid : 'd' + drug;
      hmsJSON(url + '?' + new URLSearchParams(gid ? { generic_id: gid } : { drug: drug }))
        .then(function (r) {
          var reason = form.querySelector('[name=allergy_reason]'), alerts = r.alerts || [];
          var needs = alerts.some(function (a) { return a.reason; }), stop = false;
          box.hidden = !r.matches.length; reason.required = !!r.matches.length;
          if (r.matches.length) { fill(box.querySelector('ul'), r.matches); if (!reason.value.trim()) stop = true; }
          rxBox.hidden = !alerts.length; rxReason.required = needs;
          rxBox.querySelector('.rx-warn-reason').hidden = !needs; rxBox.querySelector('.rx-warn-info').hidden = needs;
          if (alerts.length) {
            fill(rxBox.querySelector('ul'), alerts);
            if (needs ? !rxReason.value.trim() : form.dataset.warned !== key) stop = true;
          }
          form.dataset.warned = key;
          if (stop) { (reason.required && !reason.value.trim() ? reason : needs ? rxReason : rxBox).focus(); rxBox.scrollIntoView({ block: 'nearest' }); return; }
          form.dataset.checked = '1'; form.submit();
        }, function (err) {
          // the check could not run: say so and let the user retry; the server checks again on save anyway
          hmsShowError(rxBox.querySelector('ul'), err, 'li'); rxBox.hidden = false; rxBox.scrollIntoView({ block: 'nearest' });
        });
    });
  });

  /* Nursing → vitals: BMI */
  page('#bmi', function (box) {
    var w = doc.querySelector('[name=weight_kg]'), h = doc.querySelector('[name=height_cm]');
    if (!w || !h) return;
    function calc() {
      var kg = parseFloat(w.value), m = parseFloat(h.value) / 100;
      box.value = (kg > 0 && m > 0) ? (kg / (m * m)).toFixed(1) : '';
    }
    w.addEventListener('input', calc); h.addEventListener('input', calc); calc();
  });

  /* Nursing → assessment from a vital template: total score and result band */
  page('.assess-form #total', function (totalEl) {
    var form = totalEl.closest('.assess-form'), bands = json('assessment-bands', []);
    function scoreTotal() {
      var total = 0;
      form.querySelectorAll('input[type=radio]:checked').forEach(function (r) { total += parseFloat(r.dataset.score); });
      totalEl.textContent = Math.round(total * 100) / 100;
      var b = null;
      bands.forEach(function (x) { if (!b && (x.min_score === null || total >= x.min_score) && (x.max_score === null || total <= x.max_score)) b = x; });
      var el = $('result');
      el.textContent = b ? '– ' + b.result + (b.flag === 'critical' ? ' ‼' : b.flag === 'high' ? ' ▲' : '') : '';
      el.className = 'vt ' + (b ? b.flag : '');
    }
    form.addEventListener('input', scoreTotal); form.addEventListener('change', scoreTotal); scoreTotal();
  });

  /* ADT → admit: beds by category, deposit rule */
  page('.ip-admit', function (f) {
    var filter = f.querySelector('.ip-cat-filter'), note = f.querySelector('.ip-dep-note');
    var payer = f.querySelector('.ip-payer'), ins = f.querySelector('.ip-ins');
    function upd() {
      f.querySelectorAll('.bed-opt').forEach(function (o) { o.hidden = filter.value && o.dataset.cat !== filter.value && !o.querySelector('input').checked; });
      var b = f.querySelector('.bed-opt input:checked'), dep = f.querySelector('[name=deposit]');
      if (ins) ins.hidden = payer.value !== 'Insurance';
      if (!b) return;
      var amt = parseFloat(b.closest('.bed-opt').dataset.dep), name = b.closest('.bed-opt').dataset.cname;
      // the deposit follows the chosen bed until staff type their own amount (a filled-in value is not kept)
      var auto = !dep.value || dep.value === dep.dataset.auto;
      if (amt > 0 && payer.value === 'Self pay') {
        note.textContent = name + ': a deposit of at least ' + amt.toFixed(2) + ' is required for self-pay patients.';
        note.classList.remove('muted'); dep.min = amt; dep.required = true;
        if (auto) { dep.value = amt.toFixed(2); dep.dataset.auto = dep.value; }
      } else {
        if (auto && dep.value) { dep.value = ''; dep.dataset.auto = ''; }
        note.textContent = amt > 0 ? name + ': no deposit needed for ' + payer.value.toLowerCase() + ' (optional).' : name + ': deposit optional.';
        note.classList.add('muted'); dep.min = 0; dep.required = false;
      }
    }
    f.addEventListener('change', upd); upd();
  });

  /* Bed Master → bed category: hourly charging; room occupancy */
  page('.ip-basis', function (s) {
    var m = doc.querySelector('.ip-minh'), u = doc.querySelector('.ip-rate-unit');
    function upd() { var h = s.value === 'Per hour'; m.hidden = !h; u.textContent = h ? hmsT('per hour') : hmsT('per day'); }
    s.addEventListener('change', upd); upd();
  });
  page('.bm-occ', function (s) {
    var c = doc.querySelector('.bm-cap');
    function upd() { c.hidden = s.value !== 'Multi'; }
    s.addEventListener('change', upd); upd();
  });

  /* Radiology report: PACS help */
  page('.pacs-help', function (help) {
    function sync() { var r = doc.querySelector('[name=source][value=PACS]'); help.hidden = !(r && r.checked); }
    doc.querySelectorAll('[name=source]').forEach(function (r) { r.addEventListener('change', sync); });
    sync();
  });

  /* Lab result entry: live flags and the critical warning */
  page('.crit-warn', function (warn) {
    function critWarn() { warn.hidden = !doc.querySelector('.live-flag.flag-crit'); }
    doc.querySelectorAll('.diag-input[data-low], .diag-input[data-high]').forEach(function (i) {
      var f = i.parentNode.querySelector('.live-flag');
      function check() {
        var v = parseFloat(i.value), lo = parseFloat(i.dataset.low), hi = parseFloat(i.dataset.high), t = '', c = false;
        var clo = parseFloat(i.dataset.clow), chi = parseFloat(i.dataset.chigh);
        if (!isNaN(v)) {
          if (!isNaN(clo) && v < clo) { t = hmsT('Critical low'); c = true; }
          else if (!isNaN(chi) && v > chi) { t = hmsT('Critical high'); c = true; }
          else if (!isNaN(lo) && v < lo) t = 'Low'; else if (!isNaN(hi) && v > hi) t = 'High';
        }
        f.textContent = c ? '‼ ' + t : t; f.className = 'flag live-flag' + (c ? ' flag-crit' : t ? ' flag-' + t[0].toLowerCase() : '');
        critWarn();
      }
      i.addEventListener('input', check); check();
    });
    doc.querySelectorAll('.diag-select[data-crit]').forEach(function (s) {
      var f = s.parentNode.querySelector('.live-flag'), crit = s.dataset.crit ? s.dataset.crit.split('|') : [];
      function check() {
        var c = s.value && crit.indexOf(s.value) >= 0;
        f.textContent = c ? '‼ Critical' : ''; f.className = 'flag live-flag' + (c ? ' flag-crit' : ''); critWarn();
      }
      s.addEventListener('change', check); check();
    });
  });

  /* Lab test set-up: numeric range or options */
  page('.vt-select', function (sel) {
    function sync() {
      var n = doc.querySelector('.vt-numeric'); if (n) n.hidden = sel.value !== 'Numeric';
      doc.querySelectorAll('.vt-option').forEach(function (e) { e.hidden = sel.value !== 'Option'; });
    }
    sel.addEventListener('change', sync); sync();
  });

  /* Pharmacy → dispense: tick medicines, running total */
  page('form.rx-bill', function (form) {
    var all = form.querySelector('.pick-all');
    if (!all) return;
    var rows = [].slice.call(form.querySelectorAll('tr[data-med]')), out = form.querySelector('.rx-total');
    function box(r) { return r.querySelector('input[name=med_id]'); }
    function total() {
      var t = 0, n = 0, m = 0;
      rows.forEach(function (r) {
        var sel = r.querySelector('.rx-item'), q = r.querySelector('.rx-qty');
        if (!sel) return;
        m++;
        var price = parseFloat(sel.selectedOptions[0].dataset.price) || 0, amt = price * (parseInt(q.value, 10) || 0);
        r.querySelector('.rx-rate').textContent = price.toFixed(2);
        r.querySelector('.rx-amount').textContent = amt.toFixed(2);
        if (box(r).checked) { t += amt; n++; }
      });
      out.textContent = t.toFixed(2);
      all.checked = n === m; all.indeterminate = n > 0 && n < m;
    }
    all.addEventListener('change', function () { rows.forEach(function (r) { if (box(r)) box(r).checked = all.checked; }); total(); });
    form.addEventListener('input', total);
    form.addEventListener('change', total);
    form.addEventListener('submit', function (ev) {
      if (!rows.some(function (r) { return box(r) && box(r).checked; })) { ev.preventDefault(); alert(hmsT('Tick the medicines to bill.')); }
    });
    total();
  });

  /* ================= Masters and inventory ================= */

  /* Drug interactions: suggestions follow the side's type */
  doc.querySelectorAll('.ix-side select').forEach(function (s) {
    s.addEventListener('change', function () {
      s.nextElementSibling.setAttribute('list', s.value === 'Drug class' ? 'ix-classes' : 'ix-generics');
    });
  });

  /* Item Master: dose only for medicines */
  page('#item-type', function (t) {
    var d = $('dose-field');
    if (!d) return;
    function sync() { var med = t.value === 'Medicine'; d.hidden = !med; d.querySelector('select').required = med; }
    t.addEventListener('change', sync); sync();
  });

  /* Templates: switches that switch a box of settings on / off */
  doc.querySelectorAll('[data-toggles]').forEach(function (sw) {
    var box = $(sw.dataset.toggles);
    if (!box) return;
    function sync() { box.classList.toggle('off', !sw.checked); box.querySelectorAll('input, select').forEach(function (i) { i.disabled = !sw.checked; }); }
    sw.addEventListener('change', sync); sync();
  });

  /* Price list: insurance company only for Insurance; price difference as you type */
  page('#pl-payer', function (p) {
    var c = $('pl-company');
    function sync() { c.hidden = p.value !== 'Insurance'; }
    p.addEventListener('change', sync); sync();
  });
  doc.querySelectorAll('.pl-price').forEach(function (i) {
    i.addEventListener('input', function () {
      var m = parseFloat(i.dataset.master), v = parseFloat(i.value), d = i.closest('tr').querySelector('.pl-diff');
      d.textContent = (i.value.trim() !== '' && !isNaN(v) && m) ? ((v - m) / m * 100 >= 0 ? '+' : '') + ((v - m) / m * 100).toFixed(1) + ' %' : '';
      i.classList.add('changed');
    });
  });

  /* Service Master: sub-categories of the chosen category only */
  page('#svc-cat', function (cat) {
    var sub = $('svc-sub');
    if (!sub) return;
    function sync() {
      [].forEach.call(sub.options, function (o) { if (o.dataset.cat) o.hidden = o.dataset.cat !== cat.value; });
      if (sub.selectedOptions[0] && sub.selectedOptions[0].hidden) sub.value = '';
    }
    cat.addEventListener('change', sync); sync();
  });

  /* Vitals master: range for numbers, options for lists */
  page('.vt-num', function () {
    var sel = doc.querySelector('[name=input_type]');
    if (!sel) return;
    function sync() {
      doc.querySelector('.vt-num').hidden = sel.value !== 'number';
      doc.querySelector('.vt-sel').hidden = sel.value !== 'select';
    }
    sel.addEventListener('change', sync); sync();
  });

  /* Vital template form: questions, answers and result bands */
  page('#questions', function (questions) {
    var qSeq = 0;
    function renumber() { questions.querySelectorAll('.tpl-no').forEach(function (el, i) { el.textContent = (i + 1) + '.'; }); }
    function addAnswer(q, text, score) {
      var key = q.querySelector('[name=q_key]').value, tr = doc.createElement('tr');
      tr.innerHTML = '<td><input maxlength="120"></td><td><input class="num" inputmode="decimal"></td>' +
        '<td><button type="button" class="link danger-link small" data-remove-closest="tr">✕</button></td>';
      var ins = tr.querySelectorAll('input');
      ins[0].name = 'a_text_' + key; ins[0].value = text || ''; ins[1].name = 'a_score_' + key; ins[1].value = score || '';
      q.querySelector('tbody').appendChild(tr);
      return ins[0];
    }
    function addQuestion() {
      var node = $('tpl-question').content.firstElementChild.cloneNode(true);
      var key = 'n' + Date.now().toString(36) + (++qSeq);
      node.querySelector('[name=q_key]').value = key;
      node.querySelector('[data-n=q_text]').name = 'q_text_' + key;
      questions.appendChild(node);
      addAnswer(node, 'No', '0'); addAnswer(node, 'Yes', '1');
      renumber();
      node.querySelector('[data-n=q_text]').focus();
    }
    function addBand() { $('bands').appendChild($('tpl-band').content.firstElementChild.cloneNode(true)); }
    doc.addEventListener('click', function (ev) {
      var t = ev.target.closest && ev.target.closest('[data-add-answer], [data-add-question], [data-add-band]');
      if (!t) return;
      if (t.hasAttribute('data-add-answer')) addAnswer(t.closest('.tpl-q')).focus();
      else if (t.hasAttribute('data-add-question')) addQuestion();
      else addBand();
    });
    questions.addEventListener('hms:removed', renumber);
    renumber();
    if (!questions.querySelector('.tpl-q')) addQuestion();
    if (!doc.querySelector('#bands tr')) addBand();
  });

  /* Supplier invoice: GRN totals against the invoice amount */
  page('#inv-form', function (f) {
    var tolerance = parseFloat(f.dataset.tolerance) || 0;
    function sum(cls) { var t = 0; f.querySelectorAll('.' + cls + ':checked').forEach(function (c) { t += parseFloat(c.dataset.amt) || 0; }); return t; }
    function put(id, v) { var el = $(id); if (el) el.textContent = v.toFixed(2); }
    function calc() {
      var g = sum('sum-g'), r = sum('sum-r'), a = $('inv-amt'), i = a ? parseFloat(a.value) || 0 : 0;
      put('t-g', g); put('t-i', i); put('t-v', i - g); put('t-r', r); put('t-p', i - r);
      var v = $('t-v'); if (v) v.classList.toggle('danger-text', Math.abs(i - g) > tolerance && !!i);
    }
    f.addEventListener('input', calc); f.addEventListener('change', calc); calc();
  });

  /* Stores: main store only for sub stores */
  page('#store-type', function (t) {
    var m = $('main-field');
    if (!m) return;
    function sync() { m.hidden = t.value !== 'Sub'; }
    t.addEventListener('change', sync); sync();
  });

  /* Taxes: another component row */
  doc.addEventListener('click', function (ev) {
    var b = ev.target.closest && ev.target.closest('[data-clone-last]');
    if (!b) return;
    var t = doc.querySelector(b.dataset.cloneLast), r = t.rows[t.rows.length - 1].cloneNode(true);
    r.querySelectorAll('input').forEach(function (i) { i.value = ''; i.placeholder = ''; });
    t.appendChild(r);
  });
})();
