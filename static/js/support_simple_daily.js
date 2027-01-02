/* Support console: простые ежедневные разделы — адвент, Криптики, Порошки (see support_daily_console.js). */
(function () {
  'use strict';

  var DC = window.SupportDailyConsole;
  var U = window.SupportScheduleTabs;
  var esc = DC.esc;
  var $ = function (id) { return document.getElementById(id); };
  var modalEl = $('dc-edit-modal');
  var dayFields = Array.prototype.slice.call(modalEl.querySelectorAll('[data-day-field]'));
  var editor;
  var configEl = $('dc-config');
  var config = configEl ? JSON.parse(configEl.textContent || '{}') || {} : {};
  var hintsEditor = window.SupportDayHints && config.hints
    ? window.SupportDayHints.mount($('sd-hints'), config.hints)
    : null;

  var dc = DC.mount({
    emptyHint: 'Нажмите «+ В конец», чтобы добавить первый день.',
    metaExtra: function (rows) {
      var afterEnd = rows.filter(function (row) { return row.is_after_end; }).length;
      return afterEnd ? ' После последнего дня: ' + afterEnd + '.' : '';
    },
    deleteConfirm: function (label) { return 'Удалить ' + label + '? Следующие дни сдвинутся на день раньше.'; },
    item: {
      flags: function (row) {
        var out = row.is_after_end ? '<span class="support-flag support-flag--warn">не выйдет: после последнего дня</span>' : '';
        if (row.hint_count) {
          out += '<span class="support-flag" data-tooltip="Подсказок у дня"><i class="ph ph-lightbulb" aria-hidden="true"></i> ' +
            row.hint_count + '</span>';
        }
        (row.tags || []).forEach(function (tag) {
          out += '<span class="support-flag support-flag--tag" data-tooltip="' + esc(tag.about) + '">' +
            esc(tag.name) + '</span>';
        });
        return out;
      },
      meta: function (row) {
        if (!row.author) return '';
        // The server saves only http(s) links as a source.
        return /^https?:\/\//i.test(row.source_url || '')
          ? [esc(row.author), '<a class="new-link-dotted" href="' + esc(row.source_url) +
            '" target="_blank" rel="noopener">' + esc(row.source_label || 'источник') + '</a>']
          : esc(row.author);
      },
      preview: function (row) { return row.summary ? esc(row.summary) : '<em>ответ не задан</em>'; },
    },
    onEdit: function (linkId, trigger, item) { editor.open(linkId, trigger, item); },
  });

  // A checkbox field is '1' when ticked, '' otherwise (DayField kind 'checkbox').
  function fieldValue(input) {
    if (input.type === 'checkbox') return input.checked ? '1' : '';
    return input.value;
  }
  function setFieldValue(input, value) {
    if (input.type === 'checkbox') input.checked = value === '1' || value === true;
    else input.value = value || '';
  }

  // «Ответ раскидан между 3 и 4 строчками»: the hidden value spreads over its own inputs.
  document.querySelectorAll('[data-split-answer]').forEach(function (box) { window.SplitAnswerForm.mount(box); });
  function showSplitAnswer(input) {
    if (input.splitAnswer) input.splitAnswer.fill();
  }

  function currentFields() {
    var fields = {};
    dayFields.forEach(function (input) { fields[input.getAttribute('data-day-field')] = fieldValue(input); });
    return fields;
  }

  function updatePreviews() {
    modalEl.querySelectorAll('[data-day-preview]').forEach(function (box) {
      var source = modalEl.querySelector('[data-day-field="' + box.getAttribute('data-day-preview') + '"]');
      box.innerHTML = source ? source.value : '';
    });
  }

  // A section preview without its own check (Порошки): what stops saving, or ``okText``.
  function renderProblems(check, problems, okText) {
    check.className = 'cx-check ' + (problems.length ? 'cx-check--err' : 'cx-check--ok');
    check.innerHTML = problems.length
      ? '<i class="ph ph-warning-circle" aria-hidden="true"></i> ' + problems.map(esc).join('<br>')
      : '<i class="ph ph-check-circle" aria-hidden="true"></i> ' + esc(okText);
  }

  // Server-side preview (cryptic explanation): debounced, the latest reply wins.
  var previewTimer = null;
  var previewSeq = 0;
  var hasPreview = !!$('sd-preview');
  function refreshServerPreview(now) {
    if (!hasPreview) return;
    clearTimeout(previewTimer);
    previewTimer = setTimeout(function () {
      var seq = ++previewSeq;
      dc.post('preview', null, { fields: currentFields() }).then(function (data) {
        if (seq !== previewSeq) return;
        $('sd-preview').innerHTML = data.html || '';
        if (data.problems) renderProblems($('sd-preview-check'), data.problems, 'День можно сохранить.');
        else window.CrypticPreviewCheck.render(
          $('sd-preview-check'), data, 'Разбор не заполнен: подсказок 💡 не будет, а после решения покажем только ответ.'
        );
      }).catch(function () {});
    }, now ? 0 : 350);
  }

  editor = DC.mountEditor(dc, {
    initialFocus: '[data-day-field]',
    title: 'День №',
    publishedNote: 'уже вышел: новые варианты ответа перепроверят все отправленные ответы',
    fill: function (item) {
      var values = item.fields || {};
      $('sd-edit-name').value = item.name || '';
      dayFields.forEach(function (input) {
        setFieldValue(input, values[input.getAttribute('data-day-field')]);
        showSplitAnswer(input);
      });
      modalEl.querySelectorAll('[data-media-status]').forEach(function (el) { el.textContent = ''; });
      updatePreviews();
      refreshServerPreview(true);
      if (hintsEditor) hintsEditor.set(item.hints || []);
    },
    read: function () {
      var body = { name: $('sd-edit-name').value, fields: currentFields() };
      if (hintsEditor) body.hints = hintsEditor.read();
      return body;
    },
  });

  dayFields.forEach(function (input) {
    input.addEventListener(input.type === 'checkbox' ? 'change' : 'input', function () {
      updatePreviews();
      refreshServerPreview(false);
    });
  });

  // Players' offers: tabs and the editor shared with Лесенки (mountOffers).
  var offerEl = $('dc-offer-modal');
  if (offerEl) {
    var offerFields = Array.prototype.slice.call(offerEl.querySelectorAll('[data-offer-field]'));
    var readOffer = function () {
      var body = {};
      offerFields.forEach(function (input) { body[input.getAttribute('data-offer-field')] = fieldValue(input); });
      return body;
    };
    var offerTimer = null;
    var offerSeq = 0;
    var refreshOffer = function (now) {
      clearTimeout(offerTimer);
      offerTimer = setTimeout(function () {
        var seq = ++offerSeq;
        dc.post('offer_preview', null, readOffer()).then(function (data) {
          if (seq !== offerSeq) return;
          var check = $('sd-offer-preview-check');
          $('sd-offer-preview').innerHTML = data.html || '';
          // Порошки answer with one ``problem`` and advice, Криптики with the breakdown check.
          if (!('notes' in data)) {
            window.CrypticPreviewCheck.render(check, data, 'Подробного разбора нет: смотрите комментарий автора.');
          } else if (data.problem) {
            renderProblems(check, [data.problem]);
          } else {
            renderProblems(check, [], ['Порошок можно принять'].concat(data.notes).join('. ') + '.');
          }
        }).catch(function () {});
      }, now ? 0 : 350);
    };
    offerFields.forEach(function (input) {
      input.addEventListener(input.type === 'checkbox' ? 'change' : 'input', function () { refreshOffer(false); });
    });
    DC.mountOffers(dc, {
      noun: config.offersNoun,
      initialFocus: '[data-offer-field]',
      title: function (offer) { return esc(offer.answer || 'Без ответа'); },
      preview: function (offer) {
        // poem_html and explanation_html come escaped from the server.
        var notes = (offer.notes || []).slice();
        if (offer.answers) notes.unshift('Другие ответы: ' + offer.answers.split('\n').filter(Boolean).join(', '));
        if (offer.syllable_check === false) notes.push('Проверка двух слогов выключена');
        return (offer.poem_html || '<p class="cryptic-clue support-cx-offer__clue">' + esc(offer.clue) +
            ' <span class="cryptic-clue__len">(' + esc(offer.shown_enumeration) + ')</span></p>') +
          (offer.explanation_html ? '<div class="cx-box">' + offer.explanation_html + '</div>' : '') +
          notes.map(function (note) { return '<div class="support-hint">' + esc(note) + '</div>'; }).join('');
      },
      // An offer has no task of its own: nobody's progress to reset.
      canReset: function () { return false; },
      fill: function (offer) {
        offerFields.forEach(function (input) {
          var key = input.getAttribute('data-offer-field');
          setFieldValue(input, offer[key]);
          input.disabled = key === 'answer' && offer.answer_locked;
          showSplitAnswer(input);
        });
        $('sd-offer-locked').hidden = !offer.answer_locked;
        refreshOffer(true);
      },
      read: readOffer,
    });
    // «#sent» — the link in the editors' Telegram message.
    if (location.hash === '#sent') dc.setTab('sent');
  }

  // «Добавить пачкой»: «Проверить» shows the days, «Добавить в конец» appends them all.
  var bulkEl = $('sd-bulk-modal');
  if (bulkEl) {
    var bulkModal = U.mountModal(bulkEl, { closeSelector: '[data-bulk-close]', initialFocus: '#sd-bulk-text' });
    var bulkText = $('sd-bulk-text');
    var bulkResult = $('sd-bulk-result');
    var bulkAdd = $('sd-bulk-add');
    var bulkChecked = null;
    var bulkShow = function (ok, html) {
      bulkResult.className = 'cx-check ' + (ok ? 'cx-check--ok' : 'cx-check--err');
      bulkResult.innerHTML = html;
    };
    var bulkFail = function (err) {
      bulkShow(false, '<i class="ph ph-warning-circle" aria-hidden="true"></i> ' + esc(err.message || String(err)));
    };
    $('sd-bulk-open').addEventListener('click', function (event) { bulkModal.open(event.currentTarget); });
    bulkText.addEventListener('input', function () { bulkChecked = null; bulkAdd.disabled = true; });
    $('sd-bulk-check').addEventListener('click', function () {
      var text = bulkText.value;
      dc.post('bulk', null, { text: text, dry_run: true }).then(function (data) {
        bulkChecked = text;
        bulkAdd.disabled = false;
        bulkShow(true, '<i class="ph ph-check-circle" aria-hidden="true"></i> Дней: ' + data.days.length +
          '<ol>' + data.days.map(function (day) {
            return '<li>' + esc(day.label) + ' → <b>' + esc(day.answer) + '</b> (© ' + esc(day.author) + ')</li>';
          }).join('') + '</ol>');
      }).catch(bulkFail);
    });
    bulkAdd.addEventListener('click', function () {
      if (bulkChecked === null) return;
      bulkAdd.disabled = true;
      dc.post('bulk', null, { text: bulkChecked }).then(function (data) {
        dc.setRows(data.rows);
        bulkModal.close();
        bulkText.value = '';
        bulkResult.innerHTML = '';
        bulkChecked = null;
        dc.notify('Дни добавлены в конец.');
      }).catch(function (err) { bulkAdd.disabled = false; bulkFail(err); });
    });
  }

  // Media: upload to Images / Audio and insert the HTML at the cursor.
  var mediaInput = $('sd-media-input');
  var mediaTarget = null;
  function insertAtCursor(textarea, html) {
    var start = textarea.selectionStart != null ? textarea.selectionStart : textarea.value.length;
    var end = textarea.selectionEnd != null ? textarea.selectionEnd : start;
    textarea.value = textarea.value.slice(0, start) + html + textarea.value.slice(end);
    var caret = start + html.length;
    textarea.focus();
    textarea.setSelectionRange(caret, caret);
    // Hint cards keep their state from input events.
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    updatePreviews();
  }
  modalEl.addEventListener('click', function (event) {
    var pick = event.target.closest('[data-media-pick]');
    if (!pick) return;
    var key = pick.getAttribute('data-media-pick');
    mediaTarget = key
      ? {
        textarea: modalEl.querySelector('[data-day-field="' + key + '"]'),
        status: modalEl.querySelector('[data-media-status="' + key + '"]'),
      }
      : (hintsEditor && hintsEditor.mediaTarget(pick));
    mediaInput.accept = pick.getAttribute('data-media-accept') || '';
    mediaInput.value = '';
    mediaInput.click();
  });
  mediaInput.addEventListener('change', function () {
    var file = mediaInput.files && mediaInput.files[0];
    var target = mediaTarget;
    if (!file || !target || !target.textarea) return;
    var status = target.status;
    var textarea = target.textarea;
    if (status) status.textContent = 'Загружаю «' + file.name + '»…';
    var form = new FormData();
    form.append('file', file);
    var csrf = document.querySelector('input[name=csrfmiddlewaretoken]');
    fetch(dc.url('upload'), {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-CSRFToken': csrf ? csrf.value : '' },
      body: form,
    }).then(function (response) {
      return response.json().catch(function () { return { ok: false, error: 'HTTP ' + response.status }; });
    }).then(function (data) {
      if (!data.ok) throw new Error(data.error || 'Не удалось загрузить');
      insertAtCursor(textarea, data.html);
      if (status) status.textContent = data.kind === 'audio'
        ? 'Вставлена кнопка плеера. Подпись на кнопке можно поменять в HTML.'
        : 'Картинка вставлена.';
    }).catch(function (err) {
      if (status) status.textContent = '';
      editor.errorEl.textContent = err.message || String(err);
      editor.errorEl.hidden = false;
    });
  });

  var helpEl = $('sd-help-modal');
  if (helpEl) {
    // Help opens above the day editor: Escape closes only the help, and the
    // page stays scroll-locked while the editor is still open.
    var helpModal = U.mountModal(helpEl, {
      closeSelector: '[data-help-close]',
      onClose: function () {
        if (document.querySelector('.new-rules-modal.is-open')) document.body.style.overflow = 'hidden';
      },
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && helpEl.classList.contains('is-open')) {
        event.stopImmediatePropagation();
        helpModal.close();
      }
    }, true);
    document.addEventListener('click', function (event) {
      var opener = event.target.closest('[data-help-open]');
      if (opener) helpModal.open(opener);
    });
  }

  $('sd-settings-save').addEventListener('click', function () {
    dc.run(function () {
      return dc.post('settings', null, {
        title: $('sd-title').value,
        description: $('sd-description').value,
        start_date: $('sd-start').value,
        end_date: $('sd-end').value,
        show_answer: $('sd-show-answer').checked,
      }).then(function (data) {
        dc.setRows(data.rows);
        dc.notify('Настройки сохранены.');
      });
    });
  });
})();
