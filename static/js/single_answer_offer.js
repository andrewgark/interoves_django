/**
 * «Создать свой Криптик» и «Создать свой порошок»: список предложений игрока и
 * редактор с автосохранением, живым предпросмотром, отправкой и Бездной.
 *
 * window.InterovesSingleAnswerOffer(opts):
 *   opts.bootstrapId  — id json_script со списком предложений;
 *   opts.kind, opts.userId, opts.abyssEnabled, opts.abyssUrlTpl;
 *   opts.fields       — ключи полей, у каждого элемент #offer-edit-<ключ>
 *                       (чекбокс отправляется как '1' или '');
 *   opts.endpoints    — create, preview, detailTpl, sendTpl (с {id});
 *   opts.texts        — empty, play, sendQuestion;
 *   opts.row(o)       — { title, preview }: строка списка, обычный текст;
 *   opts.onFields()   — необязательно: поля формы заполнены или заблокированы;
 *   opts.renderPreview(data, box, check) — ответ предпросмотра.
 *
 * Криптик и порошок, которые уже решали в Бездне, не меняют ответ
 * (games/club/offers/cryptic.py, poroshki.py).
 */
window.InterovesSingleAnswerOffer = function (opts) {
  'use strict';
  var offers = JSON.parse(document.getElementById(opts.bootstrapId).textContent || '[]');
  var listEl = document.getElementById('offer-list');
  var modal = document.getElementById('offer-edit-modal');
  var helpModal = document.getElementById('offer-help-modal');
  var editId = null;
  // Правится задание в Бездне: форма помнит себя при открытии (abyss.liveGuard), иначе null.
  var liveGuard = null;
  var busy = false;
  var autosave = null;
  var FIELDS = opts.fields;
  var endpoints = opts.endpoints;

  function el(id) { return document.getElementById(id); }
  function fieldEl(key) { return el('offer-edit-' + key); }
  function readField(key) {
    var input = fieldEl(key);
    return input.type === 'checkbox' ? (input.checked ? '1' : '') : input.value;
  }
  function writeField(key, value) {
    var input = fieldEl(key);
    if (input.type === 'checkbox') input.checked = !!value;
    else input.value = value || '';
  }
  function csrf() {
    var input = document.querySelector('input[name=csrfmiddlewaretoken]');
    return input ? input.value : '';
  }
  function postJson(url, body) {
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
      body: JSON.stringify(body || {}),
      credentials: 'same-origin'
    }).then(function (r) {
      return r.json().then(function (data) {
        if (!r.ok || !data.ok) throw new Error((data && data.error) || ('HTTP ' + r.status));
        return data;
      });
    });
  }
  function escapeHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function upsert(offer) {
    var i = offers.findIndex(function (o) { return o.id === offer.id; });
    // Автосохранение отвечает без состояния в Бездне: оставляем прежнее.
    if (i >= 0 && !('abyss' in offer)) offer.abyss = offers[i].abyss;
    if (i >= 0) offers[i] = offer; else offers.unshift(offer);
    renderList();
  }
  var abyss = window.InterovesAbyssAuthor({
    enabled: opts.abyssEnabled,
    urlTpl: opts.abyssUrlTpl,
    postJson: postJson,
    onOffer: upsert
  });
  var withdraw = window.InterovesOfferWithdraw({ kind: opts.kind, postJson: postJson, onOffer: upsert });
  function renderList() {
    listEl.innerHTML = '';
    if (!offers.length) {
      listEl.innerHTML = '<p class="support-empty">' + escapeHtml(opts.texts.empty) + '</p>';
      return;
    }
    offers.forEach(function (o) {
      var item = document.createElement('div');
      item.className = 'support-ladder-item';
      item.id = 'offer-' + o.id;
      var num = o.accepted_number ? ('№' + o.accepted_number) : ('#' + o.id);
      var date = (o.sent_at || o.created_at || '').slice(0, 10);
      var row = opts.row(o);
      item.innerHTML =
        '<div class="support-ladder-item__num">' + escapeHtml(num) + '</div>' +
        '<div class="support-ladder-item__body">' +
          '<div class="support-ladder-item__title">' + escapeHtml(row.title) +
            ' <span class="support-flag">' + escapeHtml(abyss.flag(o)) + '</span></div>' +
          '<div class="support-ladder-item__meta">' + escapeHtml(date) +
            (o.admin_note ? ' — <em>' + escapeHtml(o.admin_note) + '</em>' : '') + '</div>' +
          abyss.hintHtml(o) +
          '<div class="support-ladder-item__preview">' + escapeHtml(row.preview) + '</div>' +
        '</div>' +
        '<div class="support-ladder-item__actions">' +
          (abyss.editable(o) ? '<button type="button" class="new-btn new-btn--mini" data-edit="' + o.id + '">править</button>' : '') +
          (o.can_edit ? '<button type="button" class="new-btn new-btn--mini new-btn--ghost" data-send="' + o.id + '">Предложить опубликовать</button>' : '') +
          abyss.actionsHtml(o) +
          withdraw.buttonHtml(o) +
          '<a class="new-btn new-btn--mini new-btn--ghost" href="' + escapeHtml(o.play_url) + '" target="_blank" rel="noopener">' + escapeHtml(opts.texts.play) + '</a>' +
        '</div>';
      listEl.appendChild(item);
    });
  }

  function openLayer(layer) {
    layer.hidden = false;
    layer.classList.add('is-open');
    document.body.style.overflow = 'hidden';
  }
  function closeLayer(layer) {
    layer.classList.remove('is-open');
    layer.hidden = true;
    var stillOpen = document.querySelector('.new-rules-modal.is-open');
    document.body.style.overflow = stillOpen ? 'hidden' : '';
  }
  function closeModal() {
    if (autosave) autosave.close();
    liveGuard = null;
    closeLayer(modal);
    editId = null;
  }
  // Крестик, «Закрыть», фон и Escape: правки задания в Бездне не теряются молча.
  function requestClose() {
    if (liveGuard && !liveGuard.mayClose()) return;
    closeModal();
  }
  modal.querySelectorAll('[data-offer-close]').forEach(function (b) { b.addEventListener('click', requestClose); });
  if (helpModal) helpModal.querySelectorAll('[data-help-close]').forEach(function (b) {
    b.addEventListener('click', function () { closeLayer(helpModal); });
  });
  modal.addEventListener('click', function (e) {
    if (helpModal && e.target.closest('[data-help-open]')) openLayer(helpModal);
  });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    if (helpModal && helpModal.classList.contains('is-open')) closeLayer(helpModal);
    else if (modal.classList.contains('is-open')) requestClose();
  });

  function readEditorPayload() {
    var payload = {};
    FIELDS.forEach(function (key) { payload[key] = readField(key); });
    return payload;
  }
  function restoreEditorPayload(payload) {
    FIELDS.forEach(function (key) { writeField(key, payload[key]); });
    if (opts.onFields) opts.onFields();
    refreshPreview(true);
  }

  // Live breakdown preview from the server: debounced, the latest reply wins.
  var previewTimer = null;
  var previewSeq = 0;
  function refreshPreview(now) {
    clearTimeout(previewTimer);
    previewTimer = setTimeout(function () {
      var seq = ++previewSeq;
      var body = readEditorPayload();
      body.offer_id = editId;
      postJson(endpoints.preview, body).then(function (data) {
        if (seq !== previewSeq) return;
        opts.renderPreview(data, el('offer-preview'), el('offer-preview-check'));
      }).catch(function () {});
    }, now ? 0 : 350);
  }

  function autosaveTime(date) {
    if (!date || typeof date.toLocaleTimeString !== 'function') return '';
    return date.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
  }
  function showAutosaveStatus(state, detail) {
    var box = el('offer-autosave-status');
    var icon = box.querySelector('i');
    detail = detail || {};
    box.dataset.state = state;
    var states = {
      idle: ['Автосохранение включено', 'Можно спокойно закрыть окно — изменения не пропадут.', 'ph-cloud-check'],
      pending: ['Изменения сохранены на устройстве', 'Скоро синхронизируем с сервером…', 'ph-cloud-arrow-up'],
      saving: ['Сохраняем…', 'Отправляем черновик на сервер.', 'ph-circle-notch'],
      saved: ['Все изменения сохранены', detail.savedAt ? ('Сохранено в ' + autosaveTime(detail.savedAt)) : 'Черновик синхронизирован с сервером.', 'ph-cloud-check'],
      restored: ['Черновик восстановлен', 'Продолжайте с места, где остановились.', 'ph-arrow-counter-clockwise'],
      local: ['Черновик сохранён на устройстве', detail.message || 'С сервером пока не получилось — данные не пропадут.', 'ph-device-mobile'],
      error: ['Не удалось сохранить черновик', 'Не закрывайте страницу и проверьте соединение.', 'ph-warning-circle']
    };
    var value = states[state] || states.idle;
    el('offer-autosave-title').textContent = value[0];
    el('offer-autosave-detail').textContent = value[1];
    icon.className = 'ph ' + value[2];
  }

  autosave = window.OfferDraftAutosave.create({
    storagePrefix: 'interoves_offer_draft_v1:' + opts.kind + ':' + opts.userId,
    getPayload: readEditorPayload,
    restorePayload: restoreEditorPayload,
    canSync: function () { return true; },
    save: function (id, payload) {
      return postJson(endpoints.detailTpl.replace('{id}', String(id)), payload);
    },
    onSaved: function (data) { if (data && data.offer) upsert(data.offer); },
    onStatus: showAutosaveStatus
  });

  modal.addEventListener('input', function (e) {
    if (!e.target.matches('input, textarea')) return;
    autosave.changed();
    if (e.target.id !== 'offer-edit-comment') refreshPreview(false);
  });

  function openEdit(offer) {
    editId = offer.id;
    el('offer-edit-error').hidden = true;
    var sub = [];
    if (offer.status_label && offer.status_label !== 'Черновик') sub.push(offer.status_label);
    if (offer.admin_note) sub.push('Редакторы: ' + offer.admin_note);
    el('offer-edit-sub').textContent = sub.join('. ');
    el('offer-edit-sub').hidden = !sub.length;
    FIELDS.forEach(function (key) { writeField(key, offer[key]); });
    el('offer-edit-preview').href = offer.play_url || '#';
    var mode = abyss.editorMode(offer);
    var canEdit = mode.canEdit;
    FIELDS.forEach(function (key) { fieldEl(key).disabled = !canEdit; });
    // Ответ задания, которое уже решали, не меняется.
    fieldEl('answer').disabled = !canEdit || mode.published;
    if (opts.onFields) opts.onFields();
    el('offer-edit-answer-locked').hidden = !(canEdit && mode.published);
    el('offer-edit-save').disabled = !canEdit;
    el('offer-edit-send').disabled = !canEdit;
    var abyssEditBtn = el('offer-edit-abyss');
    if (abyssEditBtn) {
      abyssEditBtn.disabled = !canEdit;
      abyssEditBtn.hidden = !abyss.canPublishDraft(offer);
    }
    if (mode.autosave) autosave.open(offer.id, readEditorPayload());
    liveGuard = abyss.liveGuard(offer, readEditorPayload);
    openLayer(modal);
    refreshPreview(true);
  }

  function showError(e) {
    var err = el('offer-edit-error');
    err.hidden = false;
    err.textContent = e.message || String(e);
  }

  function sendById(id, fromModal) {
    if (!id || busy) return;
    abyss.confirmSend(opts.texts.sendQuestion).then(function (body) {
      if (!body || busy || (fromModal && editId !== id)) return;
      busy = true;
      (fromModal ? autosave.flush() : Promise.resolve()).then(function () {
        return postJson(endpoints.sendTpl.replace('{id}', String(id)), body);
      }).then(function (data) {
        autosave.discard(id);
        upsert(data.offer);
        if (editId === id) closeModal();
      }).catch(function (e) {
        if (fromModal) showError(e); else alert(e.message || String(e));
      }).finally(function () { busy = false; });
    });
  }

  var abyssBtn = el('offer-edit-abyss');
  if (abyssBtn) {
    abyssBtn.addEventListener('click', function () {
      if (!editId || busy) return;
      var publishingId = editId;
      busy = true;
      autosave.flush().then(function () {
        busy = false;
        return abyss.publish(publishingId);
      }).then(function (offer) {
        if (!offer) return;
        autosave.discard(publishingId);
        closeModal();
      }).catch(showError).finally(function () { busy = false; });
    });
  }

  listEl.addEventListener('click', function (e) {
    if (withdraw.handleClick(e)) return;
    if (abyss.handleClick(e)) return;
    var editBtn = e.target.closest('[data-edit]');
    if (editBtn) {
      var id = parseInt(editBtn.getAttribute('data-edit'), 10);
      var offer = offers.find(function (o) { return o.id === id; });
      if (offer) openEdit(offer);
      return;
    }
    var sendBtn = e.target.closest('[data-send]');
    if (sendBtn) sendById(parseInt(sendBtn.getAttribute('data-send'), 10), false);
  });

  el('offer-create-btn').addEventListener('click', function () {
    if (busy) return;
    busy = true;
    postJson(endpoints.create, {})
      .then(function (data) { upsert(data.offer); openEdit(data.offer); })
      .catch(function (e) { alert(e.message || String(e)); })
      .finally(function () { busy = false; });
  });
  el('offer-edit-save').addEventListener('click', function () {
    if (!editId || busy) return;
    busy = true;
    var saving = liveGuard
      ? liveGuard.save(endpoints.detailTpl.replace('{id}', String(editId)))
      : autosave.flush();
    saving.then(function () { closeModal(); })
      .catch(showError)
      .finally(function () { busy = false; });
  });
  el('offer-edit-send').addEventListener('click', function () { sendById(editId, true); });

  renderList();
  (function focusOfferFromHash() {
    var m = /^#offer-(\d+)$/.exec(window.location.hash || '');
    var item = m && el('offer-' + m[1]);
    if (!item) return;
    item.style.outline = '2px solid var(--accent)';
    item.style.borderRadius = '8px';
    item.scrollIntoView({ block: 'center' });
  })();
};
