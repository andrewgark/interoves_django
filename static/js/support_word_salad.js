/* Support console: Салатик (see support_daily_console.js). */
(function () {
  'use strict';

  var DC = window.SupportDailyConsole;
  var Editor = window.WordSaladGridEditor;
  var esc = DC.esc;
  var $ = function (id) { return document.getElementById(id); };
  var grids = {};
  var nearSuggest = {};
  var recheckTimer = null;
  var editor;
  var dc;

  /* Answers are typed in caps; wait for IME composition to finish. */
  var composing = [];
  function uppercase(field) {
    var upper = field.value.toUpperCase();
    if (field.value === upper) return;
    var start = field.selectionStart;
    var end = field.selectionEnd;
    field.value = upper;
    if (start !== null && end !== null) field.setSelectionRange(start, end);
  }
  document.addEventListener('compositionstart', function (event) {
    if (event.target.matches && event.target.matches('[data-salad-upper]')) composing.push(event.target);
  });
  document.addEventListener('compositionend', function (event) {
    var index = composing.indexOf(event.target);
    if (index < 0) return;
    composing.splice(index, 1);
    uppercase(event.target);
  });

  function validate(prefix) {
    var status = $(prefix + '-validation');
    var grid = grids[prefix];
    if (!Editor || !status) return;
    if (nearSuggest[prefix]) nearSuggest[prefix].refresh();
    var result = Editor.validateLive(
      grid ? grid.getGrid() : [],
      $(prefix + '-words').value,
      $(prefix + '-rare-words').value,
      $(prefix + '-near-words').value
    );
    if (grid) grid.highlightRemovable(result.removableCells);
    status.hidden = false;
    if (!result.errors.length) {
      status.className = 'ws-grid-editor__status is-ok';
      status.textContent = 'Сетка собирается.';
      return;
    }
    status.className = 'ws-grid-editor__status is-error';
    status.textContent = result.errors[0] +
      (result.missingWords.length ? ' Не находятся: ' + result.missingWords.join(', ') + '.' : '');
  }

  function mountGrid(prefix, gridText) {
    if (grids[prefix]) grids[prefix].destroy();
    grids[prefix] = Editor.mount($(prefix + '-grid'), {
      grid: gridText || '',
      onChange: function () { validate(prefix); },
    });
  }

  /* Players' votes on the answers, as they stood when the editor was opened. */
  function renderWordVotes(prefix, votes) {
    var box = $(prefix + '-word-votes');
    if (!box) return;
    box.hidden = !votes || !votes.length;
    box.innerHTML = box.hidden ? '' : '<span class="ws-word-votes__title">Оценки игроков</span>' + votes.map(function (item) {
      var bad = item.dislikes >= 5 && item.dislikes > item.likes;
      return '<span class="ws-word-votes__item' + (bad ? ' is-bad' : '') + (item.removed ? ' is-removed' : '') + '"' +
        (item.removed ? ' data-tooltip="Сейчас не ответ"' : '') + '>' + esc(item.word) +
        ' <span class="ws-word-votes__up">▲' + Number(item.likes) + '</span>' +
        ' <span class="ws-word-votes__down">▼' + Number(item.dislikes) + '</span></span>';
    }).join('');
  }

  function fillPuzzle(prefix, data) {
    renderWordVotes(prefix, data.word_votes);
    ['words', 'rare-words', 'near-words'].forEach(function (name) {
      var field = $(prefix + '-' + name);
      field.value = data[name.replace('-', '_') + '_text'] || '';
      uppercase(field);
    });
    $(prefix + '-words-unordered').checked = !!data.words_unordered;
    mountGrid(prefix, data.grid_text || '');
    validate(prefix);
  }

  function readPuzzle(prefix) {
    return {
      grid_text: grids[prefix] ? grids[prefix].getGridText() : '',
      words_text: $(prefix + '-words').value,
      rare_words_text: $(prefix + '-rare-words').value,
      near_words_text: $(prefix + '-near-words').value,
      words_unordered: $(prefix + '-words-unordered').checked,
    };
  }

  ['dc-edit', 'dc-offer'].forEach(function (prefix) {
    ['words', 'rare-words', 'near-words'].forEach(function (name) {
      $(prefix + '-' + name).addEventListener('input', function (event) {
        if (!event.isComposing && composing.indexOf(event.target) < 0) uppercase(event.target);
        validate(prefix);
      });
    });
  });

  function showQueueReceipt(receipt) {
    var node = $('support-queue-receipt');
    if (!node || !receipt || !receipt.jobs || !receipt.jobs.length) return;
    var jobs = receipt.jobs.map(function (job) {
      return '<li>' + (job.created ? 'Создана' : 'Дополнена') +
        ' <a href="' + esc(job.observatory_url || job.url) + '">задача #' + job.id + '</a>: ' +
        (job.new_items || 0) + ' новых' +
        (job.existing_items ? ', ещё ' + job.existing_items + ' уже были в ней' : '') + '</li>';
    }).join('');
    var total = (receipt.new_items || 0) + (receipt.existing_items || 0);
    node.innerHTML = '<strong>Перепроверка в очереди: задач ' + receipt.jobs.length + ', посылок ' + total + '</strong>' +
      '<ul>' + jobs + '</ul>' +
      '<a class="new-btn new-btn--mini new-btn--ghost" href="/support/queues/">Открыть очередь</a>';
    node.hidden = false;
  }

  function showRecheck(job) {
    var status = $('word-salad-recheck-status');
    var progress = $('word-salad-recheck-progress');
    var retry = $('word-salad-recheck-retry');
    if (!job) return;
    status.hidden = false;
    retry.hidden = job.status !== 'failed';
    retry.dataset.jobId = job.id || '';
    progress.hidden = false;
    progress.value = Math.max(0, Math.min(100, Number(job.progress || 0)));
    if (job.status === 'completed') {
      status.textContent = 'Перепроверка завершена: игроков ' + job.completed_actors + ', добавлено ответов ' + job.credited_attempts + '.';
    } else if (job.status === 'failed') {
      status.textContent = 'Перепроверка остановлена: ' + (job.last_error || 'ошибка') + '.';
    } else {
      status.textContent = 'Перепроверка в фоне: ' + (job.completed_actors || 0) + ' из ' + (job.total_actors || '…') + ' игроков (' + (job.progress || 0) + '%).';
    }
  }

  function clearRecheck() {
    if (recheckTimer) clearInterval(recheckTimer);
    recheckTimer = null;
    ['word-salad-recheck-status', 'word-salad-recheck-progress', 'word-salad-recheck-retry'].forEach(function (id) {
      $(id).hidden = true;
    });
  }

  function pollRecheck(job) {
    if (!job || !job.id) return;
    if (recheckTimer) clearInterval(recheckTimer);
    showRecheck(job);
    if (job.status === 'completed' || job.status === 'failed') return;
    recheckTimer = setInterval(function () {
      dc.get('recheck_status', job.id).then(function (data) {
        showRecheck(data.recheck);
        if (data.recheck.status === 'completed' || data.recheck.status === 'failed') {
          clearInterval(recheckTimer);
          recheckTimer = null;
        }
      }).catch(function () {});
    }, 2000);
  }

  dc = DC.mount({
    item: {
      title: function (row) { return esc(row.theme || row.name); },
      preview: function (row) { return esc(row.words_preview || ''); },
      meta: function (row) {
        var parts = ['<span class="support-cell-mono">' + esc(row.grid_preview || '—') + '</span>', row.words_count + ' сл.'];
        if (row.author) parts.push(esc(row.author));
        if (row.intro_is_important) parts.push('<span class="support-ladder-item__mixed" data-tooltip="Важное замечание в тексте под темой">⚠ важно</span>');
        return parts;
      },
    },
    onEdit: function (linkId, trigger, item) { editor.open(linkId, trigger, item); },
  });

  editor = DC.mountEditor(dc, {
    initialFocus: '#dc-edit-theme',
    publishedNote: 'уже вышел: новые слова перепроверят все посылки',
    onClose: clearRecheck,
    fill: function (item, ctx) {
      clearRecheck();
      $('dc-edit-theme').value = item.theme || '';
      $('dc-edit-intro').value = item.intro || '';
      $('dc-edit-intro-important').checked = !!item.intro_is_important;
      $('dc-edit-author').value = item.author || '';
      $('word-salad-recheck').hidden = false;
      fillPuzzle('dc-edit', item);
    },
    read: function () {
      if (!grids['dc-edit']) {
        editor.errorEl.textContent = 'Редактор сетки не загрузился. Обновите страницу.';
        editor.errorEl.hidden = false;
        return null;
      }
      return Object.assign({
        theme: $('dc-edit-theme').value,
        intro: $('dc-edit-intro').value,
        intro_is_important: $('dc-edit-intro-important').checked,
        author: $('dc-edit-author').value,
      }, readPuzzle('dc-edit'));
    },
    // Stay in the editor: the save may start a background recheck.
    keepOpen: true,
    afterSave: function (data) {
      showQueueReceipt(data.item && data.item.queue_receipt);
      pollRecheck(data.item && data.item.recheck_job);
      dc.notify('Салатик №' + data.item.number + ' сохранён.');
    },
  });

  $('word-salad-recheck').addEventListener('click', function () {
    var editing = editor.editing();
    if (!editing || !editing.link_id) return;
    if (!window.confirm('Перепроверить все посылки всех игроков? Цепочки пересоберутся, уже собранным Салатикам новые слова засчитаются в момент последней успешной посылки.')) return;
    dc.run(function () {
      return dc.post('recheck', editing.link_id, {}).then(function (data) {
        showQueueReceipt((data.recheck || {}).queue_receipt);
        pollRecheck(data.recheck);
      });
    }, { errorEl: editor.errorEl });
  });
  $('word-salad-recheck-retry').addEventListener('click', function () {
    var jobId = this.dataset.jobId;
    if (!jobId) return;
    dc.run(function () {
      return dc.post('recheck_retry', jobId, {}).then(function (data) { pollRecheck(data.recheck); });
    }, { errorEl: editor.errorEl });
  });

  DC.mountOffers(dc, {
    noun: 'Салатик',
    initialFocus: '#dc-offer-theme',
    modalTitle: function (offer) { return offer.kind === 'idea' ? 'Идея Салатика' : 'Салатик автора'; },
    title: function (offer) { return esc(offer.theme || 'Салатик'); },
    flags: function (offer) { return offer.kind_label ? ['<span class="support-flag">' + esc(offer.kind_label) + '</span>'] : []; },
    preview: function (offer) { return esc(offer.kind === 'idea' ? offer.idea_text : (offer.words_text || '').split('\n').slice(0, 6).join(', ')); },
    canReset: function (offer) { return offer.kind !== 'idea'; },
    fill: function (offer) {
      var idea = offer.kind === 'idea';
      $('dc-offer-theme').value = offer.theme || '';
      $('dc-offer-author').value = offer.author || '';
      $('dc-offer-idea').value = offer.idea_text || '';
      $('dc-offer-suggested').value = offer.suggested_words || '';
      $('dc-offer-idea-fields').hidden = !idea;
      $('dc-offer-full-fields').hidden = idea;
      if (!idea) fillPuzzle('dc-offer', offer);
    },
    read: function (modal, offer) {
      return Object.assign({
        theme: $('dc-offer-theme').value,
        author: $('dc-offer-author').value,
        idea_text: $('dc-offer-idea').value,
        suggested_words: $('dc-offer-suggested').value,
      }, offer && offer.kind === 'idea' ? {} : readPuzzle('dc-offer'));
    },
  });

  function mountNear(prefix) {
    var host = $(prefix + '-near-suggest');
    if (!Editor || !Editor.mountNearSuggestions || !host || !dc.has('near_candidates')) return;
    nearSuggest[prefix] = Editor.mountNearSuggestions(host, {
      nearField: $(prefix + '-near-words'),
      readPayload: function () { return readPuzzle(prefix); },
      request: function (payload) { return dc.post('near_candidates', null, payload); },
    });
  }
  mountNear('dc-edit');
  mountNear('dc-offer');
})();
