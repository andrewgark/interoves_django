/*
 * Бездна на страницах автора («Мои Лесенки», «Мои Салатики»).
 *
 * window.InterovesAbyssAuthor(opts) → помощник одной страницы:
 *   opts.enabled  — Бездна видна этому пользователю (до запуска — только staff);
 *   opts.urlTpl   — URL действия для offer 0 и действия publish
 *                   (/abyss/my/<kind>/0/publish/), id и действие подставляются;
 *   opts.postJson — (url, body) → Promise с ответом { ok, offer };
 *   opts.onOffer  — (offer) → обновить строку списка.
 *
 * Строке предложения сервер добавляет offer.abyss = { status, label, hint, editable, path, results_url }
 * (games.abyss.service.attach_states) или null.
 *
 * Задание в Бездне с editable автор правит, как админ: без автосохранения,
 * кнопкой «Сохранить», и сервер принимает только готовое задание
 * (games.abyss.editing). Редактор спрашивает режим у editorMode(o), а
 * сохраняет и закрывается через liveGuard(o, readPayload).
 */
(function () {
  'use strict';

  function escapeHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  var CONFIRM = {
    publish: 'Выложить задание в Бездну? Его увидят все.',
    accept: 'Выложить задание в Бездну? Его увидят все.',
    withdraw: 'Убрать задание из Бездны? Оно вернётся в черновики.'
  };

  var LIVE_NOTE = 'Задание уже в Бездне: правки сразу увидят игроки. ' +
    'Если поменяются ответы, посылки всех игроков перепроверятся.';

  var LIVE_DISCARD = 'Закрыть без сохранения? Правки задания в Бездне пропадут.';

  // Подсказка над ошибкой редактора: одна на страницу, создаётся по первому требованию.
  function liveNoteElement() {
    if (typeof document === 'undefined') return null;
    var el = document.getElementById('offer-edit-live');
    if (el) return el;
    var anchor = document.getElementById('offer-edit-error');
    if (!anchor) return null;
    el = document.createElement('p');
    el.id = 'offer-edit-live';
    el.className = 'support-hint abyss-live-note';
    el.innerHTML = '<i class="ph ph-spiral" aria-hidden="true"></i> <span></span>';
    el.querySelector('span').textContent = LIVE_NOTE;
    anchor.parentNode.insertBefore(el, anchor);
    return el;
  }

  function setHidden(id, hidden) {
    if (typeof document === 'undefined') return;
    var el = document.getElementById(id);
    if (el) el.hidden = hidden;
  }

  var sendModal = null;

  function buildSendModal() {
    var root = document.createElement('div');
    root.className = 'new-rules-modal';
    root.id = 'abyss-send-modal';
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-modal', 'true');
    root.setAttribute('aria-labelledby', 'abyss-send-title');
    root.hidden = true;
    root.innerHTML =
      '<div class="new-rules-overlay" data-abyss-send-cancel></div>' +
      '<div class="new-rules-modal__box pal-card abyss-send">' +
        '<button type="button" class="new-rules-modal__close" aria-label="Закрыть" data-abyss-send-cancel><i class="ph ph-x" aria-hidden="true"></i></button>' +
        '<h2 id="abyss-send-title" class="pal-title abyss-send__title"></h2>' +
        '<label class="abyss-send__check"><input type="checkbox" data-abyss-send-fallback checked>' +
          '<span>Если не возьмут в ежедневные, опубликовать в <a href="/abyss/" target="_blank" rel="noopener">Бездне</a>: там задания игроков решают без редактуры</span></label>' +
        '<div class="new-rules-modal__actions abyss-send__actions">' +
          '<button type="button" class="new-btn" data-abyss-send-ok>Предложить</button>' +
          '<button type="button" class="new-btn new-btn--ghost" data-abyss-send-cancel>Отмена</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(root);
    return root;
  }

  // Окно «Предложить в ежедневные» с галочкой; null — передумали.
  function confirmSendWithFallback(question) {
    if (!sendModal) sendModal = buildSendModal();
    var modal = sendModal;
    modal.querySelector('#abyss-send-title').textContent = question;
    modal.querySelector('[data-abyss-send-fallback]').checked = true;
    var previousOverflow = document.body.style.overflow;
    return new Promise(function (resolve) {
      function close(result) {
        modal.classList.remove('is-open');
        modal.hidden = true;
        document.body.style.overflow = previousOverflow;
        modal.removeEventListener('click', onClick);
        document.removeEventListener('keydown', onKey, true);
        resolve(result);
      }
      function onClick(e) {
        if (e.target.closest('[data-abyss-send-ok]')) {
          close({ abyss_fallback: modal.querySelector('[data-abyss-send-fallback]').checked });
        } else if (e.target.closest('[data-abyss-send-cancel]')) {
          close(null);
        }
      }
      function onKey(e) {
        if (e.key !== 'Escape') return;
        // Окно поверх редактора: Escape закрывает только его.
        e.stopPropagation();
        close(null);
      }
      modal.addEventListener('click', onClick);
      document.addEventListener('keydown', onKey, true);
      modal.hidden = false;
      modal.classList.add('is-open');
      document.body.style.overflow = 'hidden';
      modal.querySelector('[data-abyss-send-ok]').focus();
    });
  }

  // opts.canPublish(o) и opts.confirm — для типов без черновиков (Цензурка):
  // когда показывать «В Бездну» и какими словами переспрашивать.
  window.InterovesAbyssAuthor = function (opts) {
    var enabled = !!opts.enabled;
    var busy = false;
    var confirmText = Object.assign({}, CONFIRM, opts.confirm || {});

    function actionUrl(id, action) {
      return opts.urlTpl.replace('/0/publish/', '/' + id + '/' + action + '/');
    }
    function state(o) {
      return enabled && o && o.abyss ? o.abyss : null;
    }
    // Задание в Бездне, которое автор может править.
    function liveEdit(o) {
      var a = state(o);
      return !!(a && a.editable && o.status === 'abyss');
    }
    function canPublishDraft(o) {
      if (typeof opts.canPublish === 'function') {
        return enabled && !!o && typeof o.id === 'number' && !!opts.canPublish(o);
      }
      // Принятое в ежедневные (даже возвращённое на доработку) — выпуск, не Бездна.
      return enabled && o && o.can_edit && typeof o.id === 'number' &&
        o.kind !== 'idea' && !!o.play_url && !o.production_number;
    }
    // Строка недельного лимита на странице автора (data-abyss-quota), если она есть.
    function showQuota(text) {
      if (typeof text !== 'string' || typeof document === 'undefined') return;
      var el = document.querySelector('[data-abyss-quota]');
      if (!el) return;
      el.textContent = text;
      el.hidden = !text;
    }
    function run(id, action) {
      if (busy) return Promise.resolve(null);
      if (!window.confirm(confirmText[action])) return Promise.resolve(null);
      busy = true;
      return opts.postJson(actionUrl(id, action), {})
        .then(function (data) {
          opts.onOffer(data.offer);
          showQuota(data.quota_text);
          return data.offer;
        })
        .finally(function () { busy = false; });
    }

    return {
      enabled: enabled,
      // Подпись статуса: у выложенного предложения — состояние в Бездне.
      flag: function (o) {
        var a = state(o);
        if (a && o.status === 'abyss' && a.label) return a.label;
        return o.status_label || '';
      },
      hintHtml: function (o) {
        var a = state(o);
        if (!a) return '';
        // Согласие важно, пока задание ждёт решения по ежедневным.
        if (a.status === 'fallback' && o.status !== 'sent') return '';
        if (a.status === 'hidden' && o.status !== 'draft') return '';
        var text = a.hint;
        if (a.status === 'published') {
          // text: как задание принимают игроки (решили, лайки, утонуло); ссылки — на
          // само задание по номеру и его таблицу (без номера — в каталог).
          var links = a.path
            ? '<a href="' + escapeHtml(a.path) + '">Задание в Бездне</a>' +
              (a.results_url ? ', <a href="' + escapeHtml(a.results_url) + '">таблица результатов</a>' : '')
            : '<a href="/abyss/">Смотреть в Бездне</a>';
          return '<div class="support-ladder-item__meta abyss-author-hint"><i class="ph ph-spiral" aria-hidden="true"></i> ' +
            (text ? escapeHtml(text) + ' ' : '') + links + '</div>';
        }
        if (!text) return '';
        return '<div class="support-ladder-item__meta abyss-author-hint"><i class="ph ph-spiral" aria-hidden="true"></i> ' +
          escapeHtml(text) + '</div>';
      },
      actionsHtml: function (o) {
        var a = state(o);
        var id = o && o.id;
        function button(action, label, ghost) {
          return '<button type="button" class="new-btn new-btn--mini' + (ghost ? ' new-btn--ghost' : '') +
            '" data-abyss-action="' + action + '" data-abyss-id="' + id + '">' + escapeHtml(label) + '</button>';
        }
        if (a && o.status === 'abyss') {
          if (a.status === 'invited') return button('accept', 'Выложить в Бездну') + button('withdraw', 'Оставить себе', true);
          if (a.status === 'pending') return button('withdraw', 'Не выкладывать', true);
          if (a.status === 'published') return button('withdraw', 'Убрать из Бездны', true);
        }
        if (canPublishDraft(o)) return button('publish', 'В Бездну', true);
        return '';
      },
      canPublishDraft: canPublishDraft,
      liveEdit: liveEdit,
      // Показывать ли «Править»: черновик или задание в Бездне.
      editable: function (o) {
        return !!(o && o.can_edit) || liveEdit(o);
      },
      // Режим редактора для o. У задания в Бездне нет автосохранения и отправки
      // в ежедневные, зато есть подсказка, что правки увидят игроки. Кнопки
      // и статус автосохранения — общие id редакторов «Мои …».
      editorMode: function (o) {
        var live = liveEdit(o);
        var draft = !!(o && o.can_edit);
        setHidden('offer-edit-send', live);
        setHidden('offer-autosave-status', !draft);
        var note = live ? liveNoteElement() : (typeof document === 'undefined' ? null : document.getElementById('offer-edit-live'));
        if (note) note.hidden = !live;
        // published: задание выходило в Бездне и его решал кто-то, кроме автора,
        // даже если его потом сняли (ответ и сетка Салатика тогда не меняются).
        var a = state(o);
        return {
          canEdit: draft || live, live: live, autosave: draft,
          published: !!(a && a.played)
        };
      },
      // Правки задания в Бездне живут только в форме, без автосохранения.
      // liveGuard(o, readPayload) запоминает форму при открытии (null — не Бездна):
      //   dirty() — форма изменилась;
      //   save(url) — сохранить; без изменений ничего не отправляет, → Promise;
      //   mayClose() — можно закрыть, при несохранённых правках переспрашивает.
      liveGuard: function (o, readPayload) {
        if (!liveEdit(o)) return null;
        var snapshot = JSON.stringify(readPayload());
        function dirty() {
          return JSON.stringify(readPayload()) !== snapshot;
        }
        return {
          dirty: dirty,
          save: function (url) {
            if (!dirty()) return Promise.resolve(null);
            var payload = readPayload();
            return opts.postJson(url, payload).then(function (data) {
              snapshot = JSON.stringify(payload);
              opts.onOffer(data.offer);
              return data.offer;
            });
          },
          mayClose: function () {
            return !dirty() || window.confirm(LIVE_DISCARD);
          }
        };
      },
      handleClick: function (e) {
        var btn = e.target.closest('[data-abyss-action]');
        if (!btn) return false;
        run(parseInt(btn.getAttribute('data-abyss-id'), 10), btn.getAttribute('data-abyss-action'))
          .catch(function (err) { alert(err.message || String(err)); });
        return true;
      },
      // Кнопка «В Бездну» в редакторе: страница сначала сохраняет черновик.
      publish: function (id) {
        return run(id, 'publish');
      },
      // Тело запроса отправки в ежедневные, или null, если автор передумал.
      confirmSend: function (question) {
        if (!enabled) return Promise.resolve(window.confirm(question) ? {} : null);
        return confirmSendWithFallback(question);
      }
    };
  };
})();
