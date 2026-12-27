/*
 * Support console: one page for every daily game schedule.
 *
 * The page (support/daily_schedule.html) holds the toolbar, tabs and list;
 * this file renders rows, inserts, reorders, defers, deletes, generates and
 * edits through the same endpoints for every game (see daily_views.py).
 * A game only says what its row shows and what its editor fields are.
 *
 *   var dc = SupportDailyConsole.mount({ item: {...}, onEdit: ... });
 *   SupportDailyConsole.mountEditor(dc, { fill: ..., read: ... });
 *   SupportDailyConsole.mountOffers(dc, { ... });
 */
(function (global) {
  'use strict';

  var U = global.SupportScheduleTabs;

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function readJson(id, fallback) {
    var node = document.getElementById(id);
    if (!node) return fallback;
    try { return JSON.parse(node.textContent || 'null') || fallback; } catch (err) { return fallback; }
  }

  function endpoint(template, id) {
    return String(template || '').replace('{id}', encodeURIComponent(String(id)));
  }

  function errorText(err) {
    return (err && err.message) || String(err || 'Ошибка');
  }

  function activeRows(rows) {
    return (rows || []).filter(function (row) { return !row.is_deferred; });
  }

  function lastPublished(rows) {
    return activeRows(rows).reduce(function (last, row) {
      return row.is_published ? Math.max(last, Number(row.number) || 0) : last;
    }, 0);
  }

  function rowsForTab(rows, tab) {
    var all = rows || [];
    if (tab === 'deferred') return all.filter(function (row) { return row.is_deferred; });
    var active = activeRows(all).slice().sort(function (a, b) { return a.number - b.number; });
    if (tab === 'published') return active.filter(function (row) { return row.is_published; }).reverse();
    if (tab === 'future') return active.filter(function (row) { return !row.is_published; });
    return active;
  }

  /* «Всего 12, вышло 9, впереди 3, отложено 1. Сегодня №9.» */
  function scheduleSummary(rows, todayLabel) {
    var active = activeRows(rows);
    var published = active.filter(function (row) { return row.is_published; }).length;
    var deferred = (rows || []).length - active.length;
    var today = active.find(function (row) { return row.is_today; });
    var parts = ['Всего ' + active.length, 'вышло ' + published, 'впереди ' + (active.length - published)];
    if (deferred) parts.push('отложено ' + deferred);
    var text = parts.join(', ') + '.';
    if (today) {
      var label = todayLabel || 'сегодня';
      text += ' ' + label.charAt(0).toUpperCase() + label.slice(1) + ' №' + today.number + '.';
    }
    return text;
  }

  function statusFlag(row, todayLabel) {
    if (row.is_deferred) return '<span class="support-flag">отложен</span>';
    if (row.is_today) return '<span class="support-flag support-flag--ok">' + esc(todayLabel || 'сегодня') + '</span>';
    if (row.is_published) return '<span class="support-flag">вышел</span>';
    return '<span class="support-flag support-flag--warn">скоро</span>';
  }

  function siteUrl(row) {
    return row.site_url || row.play_url || row.preview_url || '';
  }

  function miniButton(attrs, label, extraClass) {
    return '<button type="button" class="new-btn new-btn--mini new-btn--ghost' +
      (extraClass ? ' ' + extraClass : '') + '" ' + attrs + '>' + label + '</button>';
  }

  /*
   * One schedule row. ``ctx``: {todayLabel, canReorder, hooks, hasEdit,
   * canForbid}. Hooks may add title flags, meta pieces, preview and actions.
   */
  function rowHtml(row, ctx) {
    var hooks = ctx.hooks || [];
    function collect(name) {
      var out = [];
      hooks.forEach(function (hook) {
        if (!hook[name]) return;
        var value = hook[name](row);
        if (value == null || value === '') return;
        out = out.concat(value);
      });
      return out.filter(function (value) { return value !== '' && value != null; });
    }
    var title = collect('title')[0] || esc(row.name || ('№' + row.number));
    var preview = collect('preview')[0];
    var movable = !row.is_published && !row.is_deferred;
    var handle = movable
      ? '<button type="button" class="support-ladder-item__handle support-schedule-handle"' +
        (ctx.canReorder ? '' : ' disabled') +
        ' aria-label="Перетащить выпуск №' + row.number + '" data-tooltip="Перетащить; стрелки вверх и вниз меняют порядок">⠿</button>'
      : '<span class="support-ladder-item__handle support-ladder-item__handle--locked" data-tooltip="' +
        (row.is_deferred ? 'Отложен: без даты' : 'Вышел: порядок зафиксирован') +
        '"><i class="ph ph-lock-simple" aria-hidden="true"></i></span>';
    var meta = ['<span class="support-cell-mono">' + esc(row.is_deferred ? 'без даты' : (row.publish_date || 'дата не задана')) + '</span>',
      'id ' + esc(row.link_id)].concat(collect('meta'));
    var url = siteUrl(row);
    var actions = [];
    if (ctx.hasEdit) actions.push('<button type="button" class="new-btn new-btn--mini" data-dc-edit="' + row.link_id + '">править</button>');
    if (url) actions.push('<a class="new-btn new-btn--mini new-btn--ghost" href="' + esc(url) + '" target="_blank" rel="noopener" data-tooltip="Открыть на сайте, в том числе до даты выхода">сайт</a>');
    actions = actions.concat(collect('actions'));
    if (!row.is_published) {
      if (!row.is_deferred) {
        actions.push(miniButton('data-schedule-jump="top" data-tooltip="Поставить первым из будущих" aria-label="Поставить первым из будущих"', '↑', 'support-schedule-jump'));
        actions.push(miniButton('data-schedule-jump="bottom" data-tooltip="Поставить в конец расписания" aria-label="Поставить в конец расписания"', '↓', 'support-schedule-jump'));
      }
      actions.push(row.is_deferred
        ? miniButton('data-dc-restore="' + row.link_id + '" data-tooltip="Вернуть в конец расписания"', 'вернуть')
        : miniButton('data-dc-defer="' + row.link_id + '" data-tooltip="Убрать из расписания в отложенные, без даты"', 'отложить'));
      if (ctx.canForbid) actions.push(miniButton('data-dc-forbid="' + row.link_id + '" data-tooltip="Убрать и больше не генерировать"', 'запретить', 'support-item-forbid'));
      actions.push(miniButton('data-dc-delete="' + row.link_id + '" data-tooltip="Удалить из расписания"', 'удалить', 'support-item-delete'));
    }
    var classes = ['support-ladder-item', 'support-schedule-item'];
    if (row.is_today) classes.push('is-today');
    if (row.is_published) classes.push('is-locked');
    else classes.push('is-future');
    if (row.is_deferred) classes.push('is-deferred');
    return '<div class="' + classes.join(' ') + '" data-link-id="' + row.link_id + '" data-published="' +
      (row.is_published ? '1' : '0') + '" draggable="' + (movable && ctx.canReorder ? 'true' : 'false') + '">' +
      handle +
      '<div class="support-ladder-item__num">№' + esc(row.number) + '</div>' +
      '<div class="support-ladder-item__body">' +
        '<div class="support-ladder-item__title">' + title + ' ' + statusFlag(row, ctx.todayLabel) +
          (collect('flags').length ? ' ' + collect('flags').join(' ') : '') + '</div>' +
        '<div class="support-ladder-item__meta support-row-meta">' + meta.map(function (part) {
          return '<span>' + part + '</span>';
        }).join('') + '</div>' +
        (preview ? '<div class="support-ladder-item__preview">' + preview + '</div>' : '') +
      '</div>' +
      '<div class="support-ladder-item__actions">' + actions.join('') + '</div>' +
    '</div>';
  }

  function insertHtml(number) {
    return '<div class="support-ladder-insert"><button type="button" class="support-ladder-insert__btn" data-dc-insert="' +
      number + '" data-tooltip="Вставить перед №' + number + '" aria-label="Вставить новый выпуск перед №' + number + '">+</button></div>';
  }

  function mount(options) {
    options = options || {};
    var config = readJson('dc-config', {});
    var endpoints = config.endpoints || {};
    var state = { rows: readJson('dc-rows', []), tab: 'future', busy: false };
    var hooks = [options.item || {}];
    var tabs = {};
    var clickHandlers = [];
    var listeners = { rows: [] };
    var listEl = document.getElementById('dc-list');
    var listCard = document.getElementById('dc-list-card');
    var metaEl = document.getElementById('dc-meta');
    var noticeEl = document.getElementById('dc-notice');
    var tabsEl = document.getElementById('dc-tabs');
    var insertEnd = document.querySelector('[data-dc-insert-end]');

    var api = {
      config: config,
      endpoints: endpoints,
      esc: esc,
      list: listEl,
      rows: function () { return state.rows; },
      row: function (linkId) {
        return state.rows.find(function (row) { return String(row.link_id) === String(linkId); }) || null;
      },
      tab: function () { return state.tab; },
      isBusy: function () { return state.busy; },
      url: function (name, id) {
        if (!endpoints[name]) throw new Error('Нет действия ' + name);
        return id == null ? endpoints[name] : endpoint(endpoints[name], id);
      },
      has: function (name) { return !!endpoints[name]; },
      get: function (name, id) { return U.requestJson(api.url(name, id)); },
      post: function (name, id, body) { return U.postJson(api.url(name, id), body || {}); },
      setRows: setRows,
      refresh: render,
      run: run,
      notify: notify,
      setTab: setTab,
      addHook: function (hook) { hooks.push(hook); render(); },
      addTab: function (name, def) { tabs[name] = def; },
      onClick: function (selector, handler) { clickHandlers.push([selector, handler]); },
      onRows: function (fn) { listeners.rows.push(fn); },
      setTabCount: setTabCount,
      nextNumber: function () {
        return activeRows(state.rows).reduce(function (max, row) { return Math.max(max, row.number); }, 0) + 1;
      },
      openEdit: function (linkId, trigger, item) {
        if (options.onEdit) options.onEdit(linkId, trigger, item);
      },
    };

    function setBusy(on) {
      state.busy = !!on;
      listEl.classList.toggle('is-busy', state.busy);
      document.querySelectorAll('[data-dc-busy]').forEach(function (el) { el.disabled = state.busy; });
    }

    function notify(message, kind) {
      if (!noticeEl) { if (kind === 'error') alert(message); return; }
      noticeEl.className = 'support-notice' + (kind === 'error' ? ' support-notice--error' : '');
      noticeEl.innerHTML = '<span>' + esc(message) + '</span>' +
        '<button type="button" class="support-notice__close" aria-label="Скрыть">×</button>';
      noticeEl.hidden = false;
      noticeEl.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    }

    /*
     * Run one console action: guarded by the busy flag, errors go to
     * ``opts.errorEl`` (an editor) or the page notice.
     */
    function run(work, opts) {
      opts = opts || {};
      if (state.busy) return Promise.resolve();
      setBusy(true);
      if (opts.errorEl) { opts.errorEl.hidden = true; opts.errorEl.textContent = ''; }
      return Promise.resolve().then(work).catch(function (err) {
        if (opts.onError) opts.onError(err);
        if (opts.errorEl) {
          opts.errorEl.textContent = errorText(err);
          opts.errorEl.hidden = false;
        } else {
          notify(errorText(err), 'error');
        }
      }).finally(function () { setBusy(false); });
    }

    function setTabCount(name, count) {
      var button = tabsEl && tabsEl.querySelector('[data-tab="' + name + '"]');
      if (!button) return;
      if (!button.dataset.label) button.dataset.label = button.textContent.replace(/\s*\(\d+\)\s*$/, '');
      button.textContent = button.dataset.label + (count ? ' (' + count + ')' : '');
    }

    function setRows(rows) {
      if (rows) state.rows = rows.slice();
      setTabCount('deferred', state.rows.filter(function (row) { return row.is_deferred; }).length);
      listeners.rows.forEach(function (fn) { fn(state.rows); });
      render();
    }

    /* «Расписание» и «Будущие»: можно переставлять и вставлять. */
    function isEditableList() {
      return (state.tab === 'schedule' || state.tab === 'future') && !tabs[state.tab];
    }

    function renderMeta() {
      if (!metaEl) return;
      var text = scheduleSummary(state.rows, config.todayLabel);
      if (options.metaExtra) text += options.metaExtra(state.rows);
      metaEl.textContent = text;
    }

    function render() {
      renderMeta();
      var extra = tabs[state.tab];
      if (insertEnd) insertEnd.hidden = !isEditableList();
      Object.keys(tabs).forEach(function (name) {
        if (tabs[name].panel) tabs[name].panel.hidden = name !== state.tab;
      });
      if (listCard) listCard.hidden = !!(extra && extra.panel);
      listEl.classList.toggle('support-schedule-readonly', !isEditableList());
      if (extra) {
        if (extra.render) extra.render(listEl, api);
        return;
      }
      var rows = rowsForTab(state.rows, state.tab);
      if (!rows.length) {
        listEl.innerHTML = '<p class="support-empty">' + (isEditableList()
          ? 'Пока пусто. ' + (options.emptyHint || 'Нажмите «+ В конец».')
          : 'В этой вкладке пока ничего нет.') + '</p>';
        return;
      }
      var ctx = {
        todayLabel: config.todayLabel,
        canReorder: isEditableList(),
        hooks: hooks,
        hasEdit: !!options.onEdit,
        canForbid: !!endpoints.forbid,
      };
      listEl.innerHTML = rows.map(function (row) {
        var insert = isEditableList() && !row.is_published ? insertHtml(row.number) : '';
        return insert + rowHtml(row, ctx);
      }).join('');
    }

    function setTab(name) {
      state.tab = name;
      if (tabsEl) {
        tabsEl.querySelectorAll('[data-tab]').forEach(function (button) {
          var active = button.getAttribute('data-tab') === name;
          button.classList.toggle('is-active', active);
          button.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
      }
      if (tabs[name] && tabs[name].onShow) tabs[name].onShow(api);
      render();
    }

    function insertAt(number, trigger) {
      if (options.onInsert) { options.onInsert(number, trigger); return; }
      run(function () {
        return api.post('create', null, { at_number: number }).then(function (data) {
          setRows(data.rows);
          if (data.item && options.onEdit) options.onEdit(data.item.link_id, trigger, data.item);
        });
      });
    }

    function rowAction(name, linkId, confirmText) {
      if (confirmText && !window.confirm(confirmText)) return;
      run(function () {
        return api.post(name, linkId, {}).then(function (data) {
          setRows(data.rows);
          if (data.banned && options.onBanned) options.onBanned(data.banned);
        });
      });
    }

    function rowLabel(linkId) {
      var row = api.row(linkId);
      return row ? '№' + row.number + ' «' + (row.name || '') + '»' : 'выпуск';
    }

    listEl.addEventListener('click', function (event) {
      for (var i = 0; i < clickHandlers.length; i += 1) {
        var hit = event.target.closest(clickHandlers[i][0]);
        if (hit && listEl.contains(hit)) { event.preventDefault(); clickHandlers[i][1](hit, event); return; }
      }
      var target;
      if ((target = event.target.closest('[data-dc-insert]'))) {
        insertAt(parseInt(target.getAttribute('data-dc-insert'), 10), target);
      } else if ((target = event.target.closest('[data-dc-edit]'))) {
        api.openEdit(parseInt(target.getAttribute('data-dc-edit'), 10), target);
      } else if ((target = event.target.closest('[data-dc-defer]'))) {
        rowAction('defer', target.getAttribute('data-dc-defer'));
      } else if ((target = event.target.closest('[data-dc-restore]'))) {
        rowAction('restore', target.getAttribute('data-dc-restore'));
      } else if ((target = event.target.closest('[data-dc-forbid]'))) {
        var forbidId = target.getAttribute('data-dc-forbid');
        rowAction('forbid', forbidId, 'Запретить ' + rowLabel(forbidId) + ' и убрать из расписания? Генерация больше его не выберет.');
      } else if ((target = event.target.closest('[data-dc-delete]'))) {
        var deleteId = target.getAttribute('data-dc-delete');
        rowAction('delete', deleteId, (options.deleteConfirm || function (label) {
          return 'Удалить ' + label + ' из расписания? Следующие выпуски сдвинутся на день раньше.';
        })(rowLabel(deleteId)));
      }
    });

    if (insertEnd) {
      insertEnd.addEventListener('click', function () { insertAt(api.nextNumber(), insertEnd); });
    }
    if (tabsEl) {
      tabsEl.addEventListener('click', function (event) {
        var button = event.target.closest('[data-tab]');
        if (button) setTab(button.getAttribute('data-tab'));
      });
    }
    if (noticeEl) {
      noticeEl.addEventListener('click', function (event) {
        if (event.target.closest('.support-notice__close')) noticeEl.hidden = true;
      });
    }

    var startInput = document.getElementById('dc-publish-start');
    var startSave = document.getElementById('dc-save-start');
    if (startInput && startSave && endpoints.publish_start) {
      startSave.addEventListener('click', function () {
        if (!startInput.value) { notify('Укажите дату №1', 'error'); return; }
        run(function () {
          return api.post('publish_start', null, { publish_start: startInput.value }).then(function (data) {
            startInput.value = data.publish_start || startInput.value;
            setRows(data.rows);
            notify('Дата №1: ' + startInput.value + '. Даты выпусков пересчитаны.');
          });
        });
      });
    }

    var genButton = document.getElementById('dc-generate');
    var genInput = document.getElementById('dc-gen-n');
    if (genButton && genInput && endpoints.generate) {
      genButton.addEventListener('click', function () {
        var n = parseInt(genInput.value, 10) || 0;
        if (n < 1) { notify('Сколько выпусков добавить?', 'error'); return; }
        var label = genButton.textContent;
        genButton.textContent = 'Генерируем…';
        run(function () {
          return api.post('generate', null, { n: n }).then(function (data) {
            setRows(data.rows);
            notify('Добавлено выпусков: ' + (data.created_count || 0) + '.');
            if (options.onGenerated) options.onGenerated(data);
          });
        }).finally(function () { genButton.textContent = label; });
      });
    }

    U.mountSortable(listEl, {
      isBusy: function () { return state.busy || !isEditableList(); },
      canDrag: function (item) { return item.dataset.published !== '1'; },
      minIndex: function () {
        return state.tab === 'future' ? 0 : rowsForTab(state.rows, 'published').length;
      },
      onOrder: function (visibleOrder, meta) {
        var published = rowsForTab(state.rows, 'published').slice().reverse().map(function (row) { return row.link_id; });
        var order = state.tab === 'future' ? published.concat(visibleOrder) : visibleOrder;
        var previous = state.rows;
        // Show the new order at once; the server answer replaces it.
        var byId = {};
        previous.forEach(function (row) { byId[row.link_id] = row; });
        state.rows = order.map(function (id, index) {
          return Object.assign({}, byId[id], { number: index + 1 });
        }).concat(previous.filter(function (row) { return row.is_deferred; }));
        render();
        run(function () {
          return api.post('reorder', null, { order: order }).then(function (data) {
            setRows(data.rows);
            if (meta && meta.keyboard) {
              var moved = listEl.querySelector('[data-link-id="' + meta.movedId + '"] .support-schedule-handle');
              if (moved) moved.focus();
            }
          });
        }, { onError: function () { state.rows = previous; render(); } });
      },
    });

    setRows(state.rows);
    if (config.initialEdit && options.onEdit) {
      setTimeout(function () { options.onEdit(config.initialEdit); }, 0);
    }
    return api;
  }

  /*
   * The schedule item editor (support/partials/daily_edit_modal.html).
   * opts: fill(item, ctx), read() → body, title ('Выпуск №'),
   * keepOpen (refill after save instead of closing), afterSave(data), initialFocus.
   */
  function mountEditor(dc, opts) {
    var modalEl = document.getElementById('dc-edit-modal');
    var $ = function (id) { return document.getElementById(id); };
    var errorEl = $('dc-edit-error');
    var editing = null;
    var modal = U.mountModal(modalEl, {
      closeSelector: '[data-dc-edit-close]',
      initialFocus: opts.initialFocus,
      onClose: function () { editing = null; if (opts.onClose) opts.onClose(); },
    });

    function offerFor(item) {
      return dc.offerForLink ? dc.offerForLink(item.link_id) : null;
    }

    function fill(item) {
      editing = { link_id: item.link_id, item: item };
      var row = dc.row(item.link_id);
      var published = !!(row ? row.is_published : item.is_published);
      var offer = offerFor(item);
      $('dc-edit-title').textContent = (opts.title || 'Выпуск №') + item.number;
      var sub = [];
      if (item.publish_date) sub.push('выход ' + item.publish_date);
      sub.push('id ' + item.link_id);
      if (offer && offer.telegram_handle) sub.push('Telegram @' + offer.telegram_handle);
      if (published && opts.publishedNote) sub.push(opts.publishedNote);
      $('dc-edit-sub').textContent = sub.join(', ');
      var site = $('dc-edit-site');
      if (site) {
        var url = siteUrl(item);
        site.hidden = !url;
        site.href = url || '#';
      }
      var reset = $('dc-edit-reset');
      if (reset) reset.hidden = !dc.has('reset_progress');
      var revision = $('dc-edit-revision');
      if (revision) revision.hidden = !(offer && offer.status !== 'draft');
      var del = $('dc-edit-delete');
      if (del) del.hidden = published;
      errorEl.hidden = true;
      opts.fill(item, { published: published, offer: offer, modal: modalEl });
    }

    function open(linkId, trigger, item) {
      if (item) { fill(item); modal.open(trigger); return; }
      dc.run(function () {
        return dc.get('detail', linkId).then(function (data) { fill(data.item); modal.open(trigger); });
      });
    }

    $('dc-edit-save').addEventListener('click', function () {
      if (!editing) return;
      var body = opts.read();
      if (!body) return;
      var linkId = editing.link_id;
      dc.run(function () {
        return dc.post('save', linkId, body).then(function (data) {
          dc.setRows(data.rows);
          if (opts.keepOpen && data.item) fill(data.item);
          else modal.close();
          if (opts.afterSave) opts.afterSave(data);
        });
      }, { errorEl: errorEl });
    });

    var reset = $('dc-edit-reset');
    if (reset) {
      reset.addEventListener('click', function () {
        if (!editing) return;
        if (!window.confirm('Сбросить прогресс всех игроков по этому выпуску?')) return;
        dc.run(function () {
          return dc.post('reset_progress', editing.link_id, {}).then(function (data) {
            dc.notify(resetSummary(data.reset));
          });
        }, { errorEl: errorEl });
      });
    }
    var revision = $('dc-edit-revision');
    if (revision) {
      revision.addEventListener('click', function () {
        if (!editing || !dc.requestLinkRevision) return;
        dc.requestLinkRevision(editing.link_id).then(function (ok) { if (ok) modal.close(); });
      });
    }
    var del = $('dc-edit-delete');
    if (del) {
      del.addEventListener('click', function () {
        if (!editing) return;
        var row = dc.row(editing.link_id);
        if (!window.confirm('Удалить выпуск №' + (row ? row.number : '') + ' из расписания?')) return;
        dc.run(function () {
          return dc.post('delete', editing.link_id, {}).then(function (data) { dc.setRows(data.rows); modal.close(); });
        }, { errorEl: errorEl });
      });
    }

    return {
      open: open,
      close: function () { modal.close(); },
      editing: function () { return editing; },
      errorEl: errorEl,
      modal: modalEl,
    };
  }

  /* Дубли предложения: [{text, url}] из games.club.offers.duplicates. */
  function duplicatesHtml(rows) {
    return (rows || []).map(function (row) {
      var text = esc(row.text);
      return '<div class="support-hint"><span class="support-flag support-flag--warn">дубль</span> ' +
        (row.url ? '<a href="' + esc(row.url) + '" target="_blank" rel="noopener">' + text + '</a>' : text) + '</div>';
    }).join('');
  }

  function resetSummary(reset) {
    reset = reset || {};
    var parts = [];
    if (reset.attempts != null) parts.push('посылок ' + reset.attempts);
    if (reset.chains != null) parts.push('цепочек ' + reset.chains);
    if (reset.hint_attempts != null) parts.push('подсказок ' + reset.hint_attempts);
    return 'Прогресс сброшен' + (parts.length ? ': ' + parts.join(', ') : '') + '.';
  }

  function shortDate(value) {
    return String(value || '').slice(0, 16).replace('T', ' ');
  }

  /*
   * Author offers: «Отправленные» and «На доработке» tabs, the offer editor
   * (support/partials/daily_offer_modal.html) and the «автор» marks on rows.
   * opts: fill(offer), read() → body, title(offer), preview(offer),
   * flags(offer), noun ('Лесенку').
   */
  function mountOffers(dc, opts) {
    var $ = function (id) { return document.getElementById(id); };
    var state = {
      sent: readJson('dc-offers', []),
      revisions: readJson('dc-revisions', []),
      byLink: dc.config.offerByLink || {},
    };
    var modalEl = $('dc-offer-modal');
    var errorEl = $('dc-offer-error');
    var editingId = null;
    var current = null;
    var modal = U.mountModal(modalEl, {
      closeSelector: '[data-dc-offer-close]',
      initialFocus: opts.initialFocus,
      onClose: function () { editingId = null; current = null; },
    });

    function remember(offer) {
      if (!offer) return;
      Object.keys(state.byLink).forEach(function (linkId) {
        if (state.byLink[linkId] && state.byLink[linkId].id === offer.id) delete state.byLink[linkId];
      });
      if (offer.accepted_link_id) state.byLink[String(offer.accepted_link_id)] = offer;
    }

    function apply(data) {
      if (data.offers) state.sent = data.offers;
      if (data.revisions) state.revisions = data.revisions;
      remember(data.offer);
      dc.setTabCount('sent', state.sent.length);
      dc.setTabCount('revision', state.revisions.length);
      if (data.rows) dc.setRows(data.rows); else dc.refresh();
    }

    dc.offerForLink = function (linkId) { return state.byLink[String(linkId)] || null; };

    dc.requestLinkRevision = function (linkId) {
      var note = window.prompt('Заметка для автора (необязательно):', '');
      if (note === null) return Promise.resolve(false);
      var done = false;
      return dc.run(function () {
        return dc.post('link_revision', linkId, { admin_note: note }).then(function (data) {
          apply(data);
          done = true;
          dc.notify('Отправлено автору на доработку.');
        });
      }).then(function () { return done; });
    };

    dc.addHook({
      flags: function (row) { return dc.offerForLink(row.link_id) ? '<span class="support-flag">автор</span>' : ''; },
      meta: function (row) {
        var offer = dc.offerForLink(row.link_id);
        return offer && offer.telegram_handle ? 'Telegram @' + esc(offer.telegram_handle) : '';
      },
      actions: function (row) {
        var offer = dc.offerForLink(row.link_id);
        return offer && offer.status !== 'draft' && !row.is_published
          ? miniButton('data-dc-link-revision="' + row.link_id + '" data-tooltip="Вернуть автору: выпуск уйдёт из расписания"', 'на доработку')
          : '';
      },
    });
    dc.onClick('[data-dc-link-revision]', function (button) {
      dc.requestLinkRevision(button.getAttribute('data-dc-link-revision'));
    });
    dc.onClick('[data-dc-offer-edit]', function (button) {
      open(parseInt(button.getAttribute('data-dc-offer-edit'), 10), button);
    });

    function renderOffers(listEl, offers, isRevision) {
      if (!offers.length) {
        listEl.innerHTML = '<p class="support-empty">' + (isRevision ? 'Нет предложений на доработке.' : 'Нет отправленных предложений.') + '</p>';
        return;
      }
      listEl.innerHTML = offers.map(function (offer) {
        var meta = [esc(shortDate(isRevision ? offer.updated_at : offer.sent_at || offer.updated_at) || '—')];
        if (offer.user_name) meta.push(esc(offer.user_name));
        if (offer.telegram_handle) meta.push('Telegram @' + esc(offer.telegram_handle));
        if (offer.production_number) meta.push('в расписании №' + esc(offer.production_number));
        var notes = '';
        if (isRevision && offer.admin_note) notes += '<div class="support-hint">Заметка: ' + esc(offer.admin_note) + '</div>';
        if (offer.comment) notes += '<div class="support-hint">Комментарий автора: ' + esc(offer.comment) + '</div>';
        notes += duplicatesHtml(offer.duplicates);
        var flags = (opts.flags ? opts.flags(offer) : []).concat(
          '<span class="support-flag support-flag--warn">' + esc(offer.status_label || (isRevision ? 'на доработке' : 'отправлено')) + '</span>'
        );
        var preview = opts.preview ? opts.preview(offer) : '';
        return '<div class="support-ladder-item support-schedule-item">' +
          '<span></span><div class="support-ladder-item__num">#' + offer.id + '</div>' +
          '<div class="support-ladder-item__body">' +
            '<div class="support-ladder-item__title">' + (opts.title ? opts.title(offer) : esc(offer.author || offer.user_name)) + ' ' + flags.join(' ') + '</div>' +
            '<div class="support-ladder-item__meta support-row-meta">' + meta.map(function (part) { return '<span>' + part + '</span>'; }).join('') + '</div>' +
            (preview ? '<div class="support-ladder-item__preview">' + preview + '</div>' : '') +
            notes +
          '</div>' +
          '<div class="support-ladder-item__actions">' +
            '<button type="button" class="new-btn new-btn--mini" data-dc-offer-edit="' + offer.id + '">править</button>' +
            (offer.play_url ? '<a class="new-btn new-btn--mini new-btn--ghost" href="' + esc(offer.play_url) + '" target="_blank" rel="noopener">превью</a>' : '') +
          '</div>' +
        '</div>';
      }).join('');
    }

    dc.addTab('sent', { render: function (listEl) { renderOffers(listEl, state.sent, false); } });
    dc.addTab('revision', { render: function (listEl) { renderOffers(listEl, state.revisions, true); } });

    function fill(offer) {
      editingId = offer.id;
      current = offer;
      $('dc-offer-title').textContent = (opts.modalTitle ? opts.modalTitle(offer) : 'Предложение') + ' #' + offer.id;
      var sub = [];
      if (offer.user_name) sub.push(offer.user_name);
      if (offer.telegram_handle) sub.push('Telegram @' + offer.telegram_handle);
      if (offer.status_label) sub.push(offer.status_label);
      $('dc-offer-sub').textContent = sub.join(', ');
      $('dc-offer-comment').value = offer.comment || '';
      $('dc-offer-admin-note').value = offer.admin_note || '';
      var preview = $('dc-offer-preview');
      preview.hidden = !offer.play_url;
      preview.href = offer.play_url || '#';
      $('dc-offer-accept').hidden = offer.status !== 'sent';
      $('dc-offer-revision').hidden = offer.status === 'draft';
      $('dc-offer-reset').hidden = opts.canReset ? !opts.canReset(offer) : false;
      errorEl.hidden = true;
      opts.fill(offer, modalEl);
    }

    function open(offerId, trigger, offer) {
      if (offer) { fill(offer); modal.open(trigger); return; }
      dc.run(function () {
        return dc.get('offer_detail', offerId).then(function (data) { fill(data.offer); modal.open(trigger); });
      });
    }

    function body() {
      return Object.assign(opts.read(modalEl, current), { comment: $('dc-offer-comment').value });
    }

    $('dc-offer-save').addEventListener('click', function () {
      if (editingId == null) return;
      dc.run(function () {
        return dc.post('offer_save', editingId, body()).then(function (data) {
          apply(data);
          fill(data.offer);
          dc.notify('Предложение #' + data.offer.id + ' сохранено.');
        });
      }, { errorEl: errorEl });
    });
    $('dc-offer-accept').addEventListener('click', function () {
      if (editingId == null) return;
      if (!window.confirm('Сохранить и принять ' + (opts.noun || 'предложение') + ' в конец расписания?')) return;
      var id = editingId;
      dc.run(function () {
        return dc.post('offer_save', id, body()).then(function () {
          return dc.post('offer_accept', id, {});
        }).then(function (data) {
          apply(data);
          modal.close();
          dc.setTab('future');
          dc.notify('Принято: ' + (data.offer && data.offer.production_number ? 'выпуск №' + data.offer.production_number : 'в расписании') + '.');
        });
      }, { errorEl: errorEl });
    });
    $('dc-offer-revision').addEventListener('click', function () {
      if (editingId == null) return;
      var id = editingId;
      dc.run(function () {
        return dc.post('offer_revision', id, { admin_note: $('dc-offer-admin-note').value }).then(function (data) {
          apply(data);
          modal.close();
          dc.notify('Предложение #' + id + ' отправлено автору на доработку.');
        });
      }, { errorEl: errorEl });
    });
    $('dc-offer-reset').addEventListener('click', function () {
      if (editingId == null) return;
      if (!window.confirm('Сбросить прогресс всех, кто решал это предложение?')) return;
      dc.run(function () {
        return dc.post('offer_reset', editingId, {}).then(function (data) { dc.notify(resetSummary(data.reset)); });
      }, { errorEl: errorEl });
    });

    dc.setTabCount('sent', state.sent.length);
    dc.setTabCount('revision', state.revisions.length);
    dc.refresh();
    return { open: open, apply: apply, state: state, modal: modalEl };
  }

  /* «Запрещённые»: generation never picks these again. */
  function mountBanned(dc, opts) {
    var banned = readJson('dc-banned', []);
    function render(listEl) {
      if (!banned.length) { listEl.innerHTML = '<p class="support-empty">Пока ничего не запрещено.</p>'; return; }
      listEl.innerHTML = '<div class="support-banned-list">' + banned.map(function (item, index) {
        return '<div class="support-banned-item"><div class="support-banned-item__main">' +
          '<div class="support-banned-item__word">' + esc(opts.label(item)) + '</div>' +
          (item.banned_at ? '<div class="support-banned-item__meta">' + esc(item.banned_at) + '</div>' : '') +
          '</div>' + miniButton('data-dc-unban="' + index + '"', 'снять запрет') + '</div>';
      }).join('') + '</div>';
    }
    function set(next) {
      banned = next || [];
      dc.setTabCount('banned', banned.length);
      dc.refresh();
    }
    dc.addTab('banned', { render: render });
    dc.onClick('[data-dc-unban]', function (button) {
      var item = banned[parseInt(button.getAttribute('data-dc-unban'), 10)];
      if (!item || !window.confirm('Снять запрет с «' + opts.label(item) + '»?')) return;
      dc.run(function () { return dc.post('unban', null, opts.unbanBody(item)).then(function (data) { set(data.banned); }); });
    });
    dc.setTabCount('banned', banned.length);
    return { set: set };
  }

  global.SupportDailyConsole = {
    mount: mount,
    mountEditor: mountEditor,
    mountOffers: mountOffers,
    duplicatesHtml: duplicatesHtml,
    mountBanned: mountBanned,
    esc: esc,
    rowHtml: rowHtml,
    rowsForTab: rowsForTab,
    scheduleSummary: scheduleSummary,
    lastPublished: lastPublished,
    resetSummary: resetSummary,
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = global.SupportDailyConsole;
})(typeof window !== 'undefined' ? window : globalThis);
