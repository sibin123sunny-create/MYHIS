/* Closed-loop barcode MAR: wristband MRN + medicine barcode / GTIN five-rights verification. */
(function () {
  'use strict';

  var box = document.getElementById('mar-scanner');
  if (!box) return;

  var wbIn = document.getElementById('mar-wb-input');
  var wbBtn = document.getElementById('mar-wb-btn');
  var wbBadge = document.getElementById('mar-wb-status');
  var medIn = document.getElementById('mar-med-input');
  var medBtn = document.getElementById('mar-med-btn');
  var medBadge = document.getElementById('mar-med-status');
  var rightsBox = document.getElementById('mar-five-rights');
  var alertBox = document.getElementById('mar-scan-alert');
  var scanUrl = box.dataset.scanUrl;
  var day = box.dataset.day || '';
  var verifiedWb = '';
  var lastMed = '';

  function csrfToken() {
    var el = document.querySelector('input[name="_csrf"]');
    return el ? el.value : '';
  }

  function postJSON(payload) {
    return fetch(scanUrl, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'X-CSRF-Token': csrfToken(),
        'X-Tab-Token': window.hmsTabToken || '',
        'X-Facility': (document.querySelector('meta[name="hms-facility"]') || {}).content || ''
      },
      body: JSON.stringify(payload)
    }).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (data) {
        if (!r.ok || (data && data.ok === false)) {
          throw new Error((data && data.error) || hmsT('Barcode check failed.'));
        }
        return data;
      });
    });
  }

  function showAlert(kind, text) {
    if (!alertBox) return;
    if (!text) {
      alertBox.hidden = true;
      alertBox.textContent = '';
      alertBox.className = 'small';
      return;
    }
    var cls = kind === 'ok' ? 'mar-scan-alert-ok' : (kind === 'bad' ? 'mar-scan-alert-bad' : 'mar-scan-alert-warn');
    alertBox.className = 'small ' + cls;
    alertBox.textContent = text;
    alertBox.hidden = false;
  }

  function setRightPill(key, label, ok, statusText) {
    var pill = rightsBox && rightsBox.querySelector('[data-right="' + key + '"]');
    if (!pill) return;
    pill.textContent = label + ': ' + (ok ? '✓ ' : '⚠ ') + statusText;
    pill.className = 'badge ' + (ok ? 'mar-given' : 'mar-overdue');
  }

  function renderRights(rights) {
    if (!rights) return;
    var labels = {
      patient: hmsT('1. Patient'),
      drug: '2. Drug',
      dose: '3. Dose',
      route: '4. Route',
      time: '5. Time'
    };
    Object.keys(labels).forEach(function (k) {
      if (rights[k]) setRightPill(k, labels[k], !!rights[k].ok, rights[k].status);
    });
  }

  function syncFormsWristband(code) {
    document.querySelectorAll('form.mar-form input[name="patient_scan_code"]').forEach(function (inp) {
      inp.value = code || '';
    });
  }

  function findDoseDetails(medId, scheduledAt) {
    if (!medId) return null;
    if (scheduledAt) {
      var exact = document.querySelector('details[data-mar-med="' + medId + '"][data-mar-at="' + scheduledAt + '"]');
      if (exact) return exact;
    }
    return document.querySelector('details[data-mar-med="' + medId + '"]')
      || document.querySelector('details[data-mar-prn="' + medId + '"]');
  }

  function applyToForm(details, medCode, data) {
    if (!details) return;
    details.open = true;
    var form = details.querySelector('form.mar-form');
    if (!form) return;
    var pIn = form.querySelector('input[name="patient_scan_code"]');
    var mIn = form.querySelector('input[name="med_scan_code"]');
    var statusEl = form.querySelector('[data-mar-form-status]');
    var ovWrap = form.querySelector('[data-mar-override-wrap]');
    var ovIn = form.querySelector('input[name="override_reason"]');
    if (pIn) pIn.value = verifiedWb || (wbIn ? wbIn.value.trim() : '');
    if (mIn) mIn.value = medCode || '';
    if (statusEl) {
      statusEl.textContent = data.warnings && data.warnings.length
        ? '⚠ ' + data.warnings.join(' ')
        : '✓ ' + data.message;
      statusEl.className = 'mar-form-scan small ' + (data.warnings && data.warnings.length ? 'mar-allergy' : 'mar-verified');
    }
    var hasWarn = !!(data.warnings && data.warnings.length);
    if (ovWrap) ovWrap.hidden = !hasWarn;
    if (ovIn) ovIn.required = hasWarn;
    details.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    if (hasWarn && ovIn) {
      ovIn.focus();
    } else {
      var btn = form.querySelector('button.primary');
      if (btn) btn.focus();
    }
  }

  function checkWristband() {
    var code = (wbIn && wbIn.value || '').trim();
    if (!code) return;
    postJSON({ stage: 'Wristband', wristband_code: code }).then(function (data) {
      if (data.right_patient) {
        verifiedWb = code.toUpperCase();
        wbBadge.textContent = hmsT('✓ Right Patient · ') + data.mrn;
        wbBadge.className = 'badge mar-given';
        setRightPill('patient', hmsT('1. Patient'), true, 'Verified');
        syncFormsWristband(verifiedWb);
        showAlert('ok', data.message);
        if (lastMed && medIn) {
          checkMedicine();
        } else if (medIn) {
          medIn.focus();
        }
      } else {
        verifiedWb = '';
        wbBadge.textContent = hmsT('⚠ Wrong patient wristband');
        wbBadge.className = 'badge mar-overdue';
        setRightPill('patient', hmsT('1. Patient'), false, hmsT('Wrong patient'));
        syncFormsWristband('');
        showAlert('bad', '⚠ ' + data.message);
        if (wbIn) wbIn.select();
      }
    }).catch(function (err) {
      showAlert('bad', err.message);
    });
  }

  function checkMedicine() {
    var code = (medIn && medIn.value || '').trim();
    if (!code) return;
    lastMed = code;
    var openForm = document.querySelector('details[open] form.mar-form');
    var payload = {
      stage: 'Medicine',
      wristband_code: verifiedWb || (wbIn ? wbIn.value.trim() : ''),
      medicine_code: code,
      day: day
    };
    if (openForm) {
      var mid = openForm.querySelector('input[name="medication_id"]');
      var sat = openForm.querySelector('input[name="scheduled_at"]');
      var gtm = openForm.querySelector('input[name="given_time"]');
      var dse = openForm.querySelector('input[name="dose"]');
      var rte = openForm.querySelector('select[name="route"]');
      if (mid && mid.value) payload.medication_id = mid.value;
      if (sat && sat.value) payload.scheduled_at = sat.value;
      if (gtm && gtm.value) payload.given_time = gtm.value;
      if (dse) payload.dose = dse.value;
      if (rte) payload.route = rte.value;
    }
    postJSON(payload).then(function (data) {
      if (data.five_rights) renderRights(data.five_rights);
      if (data.outcome === 'Verified') {
        medBadge.textContent = '✓ ' + (data.item ? data.item.brand_name : 'Verified');
        medBadge.className = 'badge mar-given';
        showAlert('ok', '✓ ' + data.message);
      } else if (data.outcome === 'Blocked') {
        medBadge.textContent = hmsT('⚠ Blocked');
        medBadge.className = 'badge mar-overdue';
        showAlert('bad', '⚠ ' + data.message);
      } else {
        medBadge.textContent = hmsT('⚠ Check warnings');
        medBadge.className = 'badge mar-due';
        showAlert('warn', '⚠ ' + (data.warnings || [data.message]).join(' '));
      }
      var target = (openForm && openForm.closest('details'))
        || findDoseDetails(data.medication_id, data.scheduled_at);
      applyToForm(target, code, data);
    }).catch(function (err) {
      showAlert('bad', err.message);
    });
  }

  if (wbBtn) wbBtn.addEventListener('click', checkWristband);
  if (wbIn) wbIn.addEventListener('keydown', function (ev) {
    if (ev.key === 'Enter') { ev.preventDefault(); checkWristband(); }
  });
  if (medBtn) medBtn.addEventListener('click', checkMedicine);
  if (medIn) medIn.addEventListener('keydown', function (ev) {
    if (ev.key === 'Enter') { ev.preventDefault(); checkMedicine(); }
  });

  // Reveal override input whenever dose or route is altered after a barcode scan.
  document.addEventListener('change', function (ev) {
    var form = ev.target && ev.target.closest && ev.target.closest('form.mar-form');
    if (!form) return;
    var mIn = form.querySelector('input[name="med_scan_code"]');
    if (!mIn || !mIn.value) return;
    var doseIn = form.querySelector('input[name="dose"]');
    var routeSel = form.querySelector('select[name="route"]');
    var doseDiff = doseIn && doseIn.dataset.prescribed && doseIn.value.trim().toLowerCase() !== doseIn.dataset.prescribed.trim().toLowerCase();
    var routeDiff = routeSel && routeSel.dataset.prescribed && routeSel.value.trim().toLowerCase() !== routeSel.dataset.prescribed.trim().toLowerCase();
    if (doseDiff || routeDiff) {
      var ovWrap = form.querySelector('[data-mar-override-wrap]');
      var ovIn = form.querySelector('input[name="override_reason"]');
      if (ovWrap) ovWrap.hidden = false;
      if (ovIn) ovIn.required = true;
    }
  });
})();
