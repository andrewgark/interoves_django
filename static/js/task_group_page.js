/*
 * Task group page (Ladder, Salad, Walls, Десяточки): moved verbatim from an
 * inline script in task_group.html. Template values arrive through
 * window.interovesTaskGroupPage, set right before this file is loaded.
 */
(function () {
  var T = function (text) { return typeof window !== 'undefined' && window.interovesUi ? window.interovesUi.t(text) : text; };
  // Page values from the template (task_group.html): this file is static so
  // that browsers cache it instead of downloading it with every page.
  var PAGE = window.interovesTaskGroupPage || {};
  var PAGE_URLS = PAGE.urls || {};
  var isAuthenticated = document.body && document.body.dataset && document.body.dataset.authenticated === '1';
  var playMode = PAGE.playMode || '';
  window.InterovesPlayMode = playMode;
  var ANON_KEY_NAME = 'interoves_anon_key';
  var anonKeyMem = null;
  var hintConfirm = window.InterovesHintConfirm.create();
  function readAnonCookie() {
    try {
      var m = document.cookie.match(/(?:^|;\s*)interoves_browser=([^;]+)/);
      return m ? decodeURIComponent(m[1]) : '';
    } catch (e) { return ''; }
  }
  function persistAnonKey(key) {
    if (!key) return;
    try { localStorage.setItem(ANON_KEY_NAME, key); } catch (e) {}
  }
  // Cookie is source of truth. Do not mint a UUID or treat ?anon= as authority.
  function getAnonKey() {
    if (anonKeyMem) return anonKeyMem;
    var key = readAnonCookie();
    if (!key) {
      try { key = localStorage.getItem(ANON_KEY_NAME) || ''; } catch (e) {}
    }
    anonKeyMem = key || null;
    if (key) persistAnonKey(key);
    return key;
  }

  var anonKey = getAnonKey();
  document.querySelectorAll('input.new-anon-key-field').forEach(function (el) {
    el.value = anonKey;
  });

  function bindDailySolveTimer() {
    if (!window.interovesDailySolveTimer) return;
    window.interovesDailySolveTimer.bindFromDocument(document, {
      teamMode: !!PAGE.dailyTimingTeamMode,
      getAnonKey: function () { return isAuthenticated ? '' : anonKey; },
      getCsrf: function () {
        if (window.InterovesPageCsrf) return window.InterovesPageCsrf.pageToken();
        var el = document.querySelector('#interoves-page-csrf input[name=csrfmiddlewaretoken]');
        return el ? el.value : '';
      }
    });
  }
  // The Ladder tutorial offer holds the clock until the player answers it.
  if (window.interovesTimerGate) window.interovesTimerGate.then(bindDailySolveTimer);
  else bindDailySolveTimer();

  function anonCookieWorks() {
    return !!anonKey && readAnonCookie() === anonKey;
  }
  function anonFetchHeaders(extra) {
    var h = extra || {};
    h['X-Requested-With'] = 'XMLHttpRequest';
    h['X-Interoves-Play-Mode'] = playMode;
    if (!isAuthenticated && anonKey) h['X-Interoves-Anon'] = anonKey;
    if (window.InterovesPageCsrf) {
      var csrfToken = window.InterovesPageCsrf.pageToken();
      if (csrfToken) h['X-CSRFToken'] = csrfToken;
    }
    return h;
  }
  function gameplayContextForTask(taskId) {
    var root = document.querySelector(
      '.new-taskcard[data-gameplay-context][id="new-task-' + taskId + '"]'
    );
    return root ? (root.getAttribute('data-gameplay-context') || '') : '';
  }
  // error: the server's code. Only an actor mismatch means another account;
  // an expired or foreign token is just an old page.
  function showGameplayContextMismatch(msg, error) {
    if (msg) {
      msg.textContent = error === 'gameplay_actor_context_mismatch'
        ? T('Аккаунт изменился в другой вкладке. Игра будет перезагружена.')
        : T('Страница устарела. Игра будет перезагружена.');
    }
    window.setTimeout(function () { window.location.reload(); }, 250);
  }
  function flushAnalyticsEvents(events) {
    var payload = events;
    if (payload && !Array.isArray(payload)) {
      if (payload.daily_timing) {
        document.dispatchEvent(new CustomEvent('interoves:daily-timing', { detail: payload.daily_timing }));
      }
      if (payload.replay_available && typeof window.revealReplayControl === 'function') {
        window.revealReplayControl();
      }
      events = payload.analytics_events;
    }
    if (!window.interovesAnalytics || !window.interovesAnalytics.flushPendingGoals) return;
    window.interovesAnalytics.flushPendingGoals(events || []);
  }
  window.revealReplayControl = function () {
    document.querySelectorAll('[data-replay-control]').forEach(function (control) {
      control.hidden = false;
    });
  };
  function appendAnonToPagerLinks() {
    if (isAuthenticated || anonCookieWorks()) return;
    document.querySelectorAll('[data-daily-nav-link][href], .new-tg-pager__link[href]').forEach(function (a) {
      try {
        var u = new URL(a.href, window.location.origin);
        if (u.searchParams.get('anon') !== anonKey) {
          u.searchParams.set('anon', anonKey);
          a.href = u.toString();
        }
      } catch (e) {}
    });
  }
  appendAnonToPagerLinks();

  function preservePageScroll(run) {
    var x = window.scrollX || 0;
    var y = window.scrollY || 0;
    run();
    function restore() { window.scrollTo(x, y); }
    restore();
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(function () {
        restore();
        requestAnimationFrame(restore);
      });
    }
  }

  function focusPreventScroll(el) {
    if (!el) return;
    try { el.focus({ preventScroll: true }); }
    catch (e) { try { el.focus(); } catch (e2) {} }
  }

  // Disabling the focused submit button (the ✓ of a Замены line) drops focus
  // to <body>, and Tab would then start over from the top of the page. Give it
  // back once the button is enabled again, unless the player has moved on. A
  // card redrawn meanwhile has a new button under the same form id.
  function reenableSubmitButton(btn, form, hadFocus) {
    if (!btn) return;
    btn.disabled = false;
    if (!hadFocus) return;
    var active = document.activeElement;
    if (active && active !== document.body) return;
    if (!btn.isConnected) {
      var freshForm = form && form.id ? document.getElementById(form.id) : null;
      btn = freshForm ? freshForm.querySelector('button[type=submit]') : null;
    }
    if (btn && !btn.disabled) focusPreventScroll(btn);
  }

  // ── Raddle state machine ────────────────────────────────────────────────
  // Single owner of "is the user typing right now". Native focus is not that
  // answer: Android keeps an input focused after Back dismisses the keyboard.
  // Decisions live in static/js/raddle_state.js (node-testable); this layer
  // only reads the DOM and applies the effects the controller allows.
  var RaddleCtl = window.RaddleState;
  var raddleInputIntent = window.MobileInputIntent
    ? window.MobileInputIntent.create({ keyboardCloseDelta: 120 })
    : null;
  var raddleSession = RaddleCtl.createInputSession({ intent: raddleInputIntent });
  var raddleRequests = RaddleCtl.createRequestRegistry();
  // Observes the same viewport as the session, purely to detect the keyboard
  // closing even when a tap on empty space already ended the session.
  var raddleKeyboardCloseIntent = window.MobileInputIntent
    ? window.MobileInputIntent.create({ keyboardCloseDelta: 120 })
    : null;
  // An ordinary answer field the player is typing in. A server card (after
  // «Проверить» or a teammate's WebSocket update) replaces the field; keep the
  // soft keyboard up by focusing its replacement — unless the keyboard was
  // closed meanwhile (Android keeps the old input as activeElement after Back).
  var ordinaryInputIntent = window.MobileInputIntent
    ? window.MobileInputIntent.create({ keyboardCloseDelta: 120 })
    : null;
  var ORDINARY_TEXT_FIELD = 'input[name="text"]:not([type="hidden"]), textarea[name="text"]';
  function ordinaryTextFieldForm(el) {
    if (!el || !el.matches || !el.closest) return null;
    // Порошок на две строки: фокус в одном из двух полей, ответ — в «text».
    if (!el.matches(ORDINARY_TEXT_FIELD) && !el.matches('input[data-poroshok-part]')) return null;
    var form = el.closest('form.new-attempt-form');
    if (!form || isRaddleLineForm(form) || form.classList.contains('new-replacements-line-form')) return null;
    return form;
  }
  document.addEventListener('focusin', function (e) {
    var form = ordinaryTextFieldForm(e.target);
    if (form && ordinaryInputIntent) ordinaryInputIntent.activate(form.getAttribute('data-task-id') || '');
  });

  // The sticky pin is appended to <body>, outside .new-raddle-task, so it
  // carries the task id itself.
  function raddleTaskIdFromElement(el) {
    if (!el || !el.closest) return '';
    var pin = el.closest('.new-raddle-sticky-pin[data-raddle-pin-task-id]');
    if (pin) return String(pin.getAttribute('data-raddle-pin-task-id') || '');
    var taskRoot = el.closest('.new-raddle-task');
    return taskRoot ? String(taskRoot.getAttribute('data-task-id') || '') : '';
  }

  function raddleAnchorFromElement(el) {
    if (!el || !el.closest) return null;
    var taskId = raddleTaskIdFromElement(el);
    var row = el.closest('.new-raddle-row[data-word-index]');
    if (!taskId || !row) return null;
    return {
      taskId: taskId,
      wordIndex: row.getAttribute('data-word-index'),
      owner: el.closest('.new-raddle-sticky-pin') ? 'pin' : 'real',
    };
  }

  // Explicit user action (tap, typing, Tab): opens or re-opens the session.
  function beginRaddleInputSession(el) {
    var at = raddleAnchorFromElement(el);
    if (at) {
      raddleSession.begin(at.taskId, at.wordIndex, at.owner);
      if (raddleKeyboardCloseIntent) raddleKeyboardCloseIntent.activate(at.taskId);
      return;
    }
    var taskId = raddleTaskIdFromElement(el);
    if (!taskId) return;
    raddleSession.begin(taskId, null, 'real');
    if (raddleKeyboardCloseIntent) raddleKeyboardCloseIntent.activate(taskId);
  }

  // Ступенька, вокруг которой пользователь работает: anchor сессии, если он от
  // этого задания. Слово может быть уже решено (своим ходом или напарником) —
  // тогда setRaddleFocus сам возьмёт ближайшую playable в сторону движения.
  function raddleAnchoredFocusIndex(taskRoot) {
    var anchor = raddleSession.anchor;
    if (!anchor || !taskRoot) return null;
    if (String(anchor.taskId) !== String(taskRoot.getAttribute('data-task-id') || '')) {
      return null;
    }
    return anchor.wordIndex;
  }

  function hasRaddleInputIntent(taskRoot) {
    if (!taskRoot) return false;
    return raddleSession.isActive(String(taskRoot.getAttribute('data-task-id') || ''));
  }

  function raddleMayApply(source, effect, taskRoot) {
    return RaddleCtl.mayApplyEffect(source, effect, {
      sessionActive: hasRaddleInputIntent(taskRoot),
    });
  }

  // Which event is currently driving the DOM. Nested helpers (setRaddleFocus →
  // updateRaddleStickyPin → focus transfer) read it instead of passing a source
  // through every signature. The default is the most restrictive rebuild-capable
  // source, so an unlabelled path can never move focus on its own.
  var raddleEffectSource = 'live.update';
  function withRaddleSource(source, run) {
    var previous = raddleEffectSource;
    raddleEffectSource = source;
    try { return run(); } finally { raddleEffectSource = previous; }
  }

  function observeRaddleViewport() {
    var viewport = window.visualViewport;
    // In screen units, not CSS px: a pinch or browser zoom (phones in desktop-
    // site mode zoom to the field) changes visualViewport.width/height but not
    // width*scale, so it is not mistaken for a rotation or a closed keyboard
    // that ends the input session and drops focus on the next card redraw.
    var scale = viewport && viewport.scale > 0 ? viewport.scale : 1;
    var width = (viewport ? viewport.width : window.innerWidth) * scale;
    var height = (viewport ? viewport.height : window.innerHeight) * scale;
    if (raddleInputIntent) raddleInputIntent.observeViewport(width, height);
    if (ordinaryInputIntent) ordinaryInputIntent.observeViewport(width, height);
    var closed = raddleKeyboardCloseIntent
      ? raddleKeyboardCloseIntent.observeViewport(width, height)
      : false;
    if (closed) onRaddleKeyboardClosed();
  }
  observeRaddleViewport();

  function isRaddleLineForm(form) {
    return form && form.classList && form.classList.contains('new-raddle-line-form');
  }

  function raddleInputValue(input) {
    if (!input) return '';
    if (typeof RaddleMaskedInput !== 'undefined' && RaddleMaskedInput.getSubmitValue) {
      return RaddleMaskedInput.getSubmitValue(input);
    }
    return String(input.value || '').trim();
  }

  function prepareRaddleLineForm(form) {
    var msg = form.querySelector('.new-attempt-msg');
    if (!msg && form.id) {
      msg = document.querySelector('[data-msg-for="' + form.id + '"]');
    }
    var wordInput = document.querySelector('input[name="word"][form="' + form.id + '"]');
    if (!wordInput || !raddleInputValue(wordInput)) {
      if (msg) {
        if (msg.classList && msg.classList.contains('new-raddle-word-msg')) {
          msg.style.display = 'block';
        }
        msg.textContent = T('Пустой ответ.');
      }
      return false;
    }
    return true;
  }

  function formSubmitUrl(form) {
    // <input name="action"> shadows HTMLFormElement.action with the input node.
    if (!form) return '';
    var attr = form.getAttribute('action');
    if (attr) return attr;
    return typeof form.action === 'string' ? form.action : '';
  }

  function formPostBody(form) {
    var fd;
    if (isRaddleLineForm(form)) {
      fd = new FormData(form);
      var wordInput = document.querySelector('input[name="word"][form="' + form.id + '"]');
      if (wordInput) {
        var wordVal = (typeof RaddleMaskedInput !== 'undefined' && RaddleMaskedInput.getSubmitValue)
          ? RaddleMaskedInput.getSubmitValue(wordInput)
          : wordInput.value;
        fd.set('word', wordVal);
      }
    } else {
      fd = new FormData(form);
    }
    if (window.InterovesPageCsrf) window.InterovesPageCsrf.stampFormData(fd);
    if (window.WordSaladPath && typeof window.WordSaladPath.stampOfferShare === 'function') {
      window.WordSaladPath.stampOfferShare(fd);
    }
    return fd;
  }

  function parseFetchJson(r) {
    var parsed = window.InterovesFetchJson
      ? window.InterovesFetchJson.parseJsonResponse(r)
      : r.json();
    return parsed.then(function (data) {
      if (
        r.status === 409 && data && data.reload_required &&
        [
          'invalid_gameplay_context',
          'gameplay_context_expired',
          'gameplay_context_required',
          'gameplay_context_task_mismatch',
          'gameplay_actor_context_mismatch',
        ].indexOf(data.error) >= 0
      ) data.context_mismatch = data.error;
      return data;
    });
  }

  function postForm(form) {
    if (form && form.dataset && form.dataset.submitting === '1') return;
    if (form && form.getAttribute('data-offline-answered') === '1') return;
    var submitBtnEarly = form && form.querySelector('button[type=submit]');
    if (submitBtnEarly) { try { submitBtnEarly.blur(); } catch (e) {} }
    if (form && form.getAttribute('data-proportions-form') === '1') {
      var prow = form.querySelector('.new-proportions-answer-row');
      var pleft = prow && prow.querySelector('[data-side="left"]');
      var pright = prow && prow.querySelector('[data-side="right"]');
      var phidden = form.querySelector('input.new-proportions-text-input');
      var pl = proportionsChipLabel(pleft);
      var pr = proportionsChipLabel(pright);
      if (phidden && pl && pr) {
        phidden.value = pl + ' / ' + pr;
      }
    }
    var attemptFeedbackTaskId = form && form.getAttribute('data-task-id');
    var submittedAttemptText = '';
    var submittedAttemptFormKey = '';
    var isOrdinaryAttemptForm =
      form && form.classList && form.classList.contains('new-attempt-form') &&
      !isRaddleLineForm(form) &&
      !form.classList.contains('new-replacements-line-form');
    if (isOrdinaryAttemptForm) {
      submittedAttemptText = ordinaryAttemptTextValue(form);
      submittedAttemptFormKey = ordinaryAttemptFormKey(form);
      clearOrdinaryWrongFeedback(attemptFeedbackTaskId);
    }
    if (form && form.dataset) form.dataset.submitting = '1';
    var submitBtn = form.querySelector('button[type=submit]');
    if (!submitBtn && form.id) {
      submitBtn = document.querySelector('button[type="submit"][form="' + form.id + '"]');
    }
    var submitHadFocus = !!submitBtn && document.activeElement === submitBtn;
    if (submitBtn) submitBtn.disabled = true;
    var msg = form.querySelector('.new-attempt-msg');
    if (!msg && form.id) {
      msg = document.querySelector('[data-msg-for="' + form.id + '"]');
    }
    if (msg && msg.classList && (msg.classList.contains('new-replacements-line-msg') || msg.classList.contains('new-raddle-word-msg'))) {
      msg.style.display = 'block';
    }
    if (msg) msg.textContent = T('Проверяем…');
    // An answer the page checked itself, for the queue if the network is gone.
    var ordinarySent = null;
    ordinaryClientVerdict(isOrdinaryAttemptForm ? form : null, submittedAttemptText)
      .then(function (verdict) {
        if (verdict) showOrdinaryClientVerdict(msg, verdict);
        var body = formPostBody(form);
        if (verdict) body.set('client_verdict', verdict);
        // A norm_matcher spec knows only right answers: without a verdict the
        // answer still waits in the queue, for the server to judge.
        if (isOrdinaryAttemptForm && form.hasAttribute('data-offline-spec') && submittedAttemptText.trim()) {
          if (window.InterovesClientEventId) body.set('client_event_id', window.InterovesClientEventId.create());
          // No navigator.onLine check here or in the queues below: Chrome
          // can keep it at false on a working network (VPN), and a queue
          // that trusted it never sent (2026-11-16). The fetch itself tells:
          // when it fails, the catch below queues the answer.
          ordinarySent = { body: body, verdict: verdict };
        }
        return fetchWithTimeout(formSubmitUrl(form), {
          method: 'POST',
          headers: anonFetchHeaders(),
          body: body,
          credentials: 'same-origin',
        }, ANSWER_FETCH_TIMEOUT_MS);
      })
      .then(parseFetchJson)
      .then(function (data) {
        if (form && form.dataset) form.dataset.submitting = '0';
        reenableSubmitButton(submitBtn, form, submitHadFocus);
        if (!data || !data.status) {
          if (msg) msg.textContent = T('Ошибка: пустой ответ.');
          return;
        }
        if (data.context_mismatch) {
          showGameplayContextMismatch(msg, data.context_mismatch);
          return;
        }
        if (data.error === 'replay_required') {
          if (msg) msg.textContent = T('Игра уже завершена. Нажмите «Сыграть заново», чтобы продолжить.');
          return;
        }
        if (data.error === 'stale_replay') {
          if (msg) msg.textContent = T('Сессия повторной игры устарела. Страница будет обновлена.');
          window.setTimeout(function () { window.location.reload(); }, 250);
          return;
        }
        // Салатик: ответы поменяли, пока страница была открыта, и номер слова
        // в подсказке устарел. Подсказка не взята: страница обновится.
        if (data.status === 'stale_board') {
          if (msg) msg.textContent = 'Ответы в салатике изменились. Страница будет обновлена.';
          window.setTimeout(function () { window.location.reload(); }, 250);
          return;
        }
        flushAnalyticsEvents(data);
        // Лесенка (турнирная кнопка / Enter) идёт через ту же матрицу ответов,
        // что и авто-режим: второй набор условий здесь расходился с контрактом
        // (duplicate обрабатывался ниже, без raddle_duplicate_solved).
        if (isRaddleLineForm(form)) {
          var lineInput = document.querySelector('input[name="word"][form="' + form.id + '"]');
          var lineRow = lineInput ? lineInput.closest('.new-raddle-row') : null;
          withRaddleSource('server.advance', function () {
            applyRaddleAttemptResponse(
              form, lineInput, lineRow, data, form.getAttribute('data-word-index')
            );
          });
          return;
        }
        if (data.status === 'ok') {
          // Keep the hints panel open on the taken hint (in-place HTML, else reload).
          if (form && form.classList && form.classList.contains('new-hint-form') && form.getAttribute('data-skip-hints-open') !== '1') {
            var tid = form.getAttribute('data-task-id') || '';
            var hintNumber = hintFormValue(form, 'hint_number', '');
            if (tid && data.update_task_html_new && typeof applyNewUiTaskHtml === 'function') {
              try {
                if (!applyNewUiTaskHtml(data.update_task_html_new)) {
                  window.location.reload();
                  return;
                }
              } catch (e) {
                window.location.reload();
                return;
              }
              if (window.InterovesTaskHints) window.InterovesTaskHints.reveal(tid, hintNumber);
              return;
            }
            if (tid) {
              try {
                var u2 = new URL(window.location.href);
                u2.searchParams.set('hints_open', tid);
                if (hintNumber) u2.searchParams.set('hint_number', hintNumber);
                u2.hash = 'new-task-hints-' + tid;
                window.location.replace(u2.toString());
                return;
              } catch (e) {}
            }
          }
          if (data.update_task_html_new && typeof applyNewUiTaskHtml === 'function') {
            if (shouldShowOrdinaryAttemptFeedbackForForm(data.attempt_status, form)) {
              rememberOrdinaryWrongFeedback(
                data.task_id || attemptFeedbackTaskId,
                submittedAttemptText,
                data.attempt_status,
                submittedAttemptFormKey,
                data.attempt_message
              );
            }
            try {
              if (!applyNewUiTaskHtml(data.update_task_html_new)) {
                window.location.reload();
                return;
              }
            } catch (e) {
              window.location.reload();
              return;
            }
            if (shouldShowOrdinaryAttemptFeedbackForForm(data.attempt_status, form)) {
              restoreOrdinaryWrongFeedback(data.task_id || attemptFeedbackTaskId);
              if (!skipsAttemptsPopover(form)) {
                openAttemptsPopoverForTask(data.task_id || attemptFeedbackTaskId, data.attempt_id);
              }
            }
            return;
          }
          if (shouldShowOrdinaryAttemptFeedbackForForm(data.attempt_status, form) && !skipsAttemptsPopover(form)) {
            rememberAttemptsPopoverAfterReload(
              data.task_id || attemptFeedbackTaskId,
              data.attempt_id,
              submittedAttemptText,
              data.attempt_status
            );
          }
          window.location.reload();
          return;
        }
        if (data.status === 'no_profile') {
          if (msg) msg.textContent = T('Нужно заполнить профиль.');
          return;
        }
        if (data.status === 'no_team') {
          if (msg) msg.textContent = T('Для командного режима нужна команда.');
          return;
        }
        if (data.status === 'no_anon') {
          if (msg) msg.textContent = T('Не удалось отправить ответ. Обновите страницу и попробуйте ещё раз.');
          return;
        }
        // Ниже — только не-raddle формы: Лесенка вышла из этого потока выше.
        if (data.status === 'duplicate') {
          if (msg) msg.textContent = T('Вы уже отправляли такой ответ.');
          if (!skipsAttemptsPopover(form)) {
            openAttemptsPopoverForTask(data.task_id || attemptFeedbackTaskId, data.attempt_id);
          }
          return;
        }
        if (data.status === 'give_up_unavailable') {
          if (msg) msg.textContent = T('Сдаться можно, когда взяты все подсказки.');
          return;
        }
        if (data.status === 'not_all_required_hints_taken') {
          if (msg) msg.textContent = T('Сначала возьмите требуемые подсказки.');
          return;
        }
        if (data.status === 'attempt_limit_exceeded') {
          if (msg) msg.textContent = T('Попытки закончились.');
          return;
        }
        if (data.status === 'empty') {
          if (msg) msg.textContent = 'Пустой ответ. Заполните хотя бы одно слово в строке.';
          return;
        }
        if (data.status === 'invalid_form') {
          if (msg) msg.textContent = T('Не удалось отправить ответ (проверьте поле и попробуйте ещё раз).');
          return;
        }
        if (data.status === 'no_access') {
          if (msg) msg.textContent = T('Нет доступа к отправке.');
          return;
        }
        if (msg) msg.textContent = T('Не удалось отправить: ') + data.status;
      })
      .catch(function (err) {
        if (form && form.dataset) form.dataset.submitting = '0';
        reenableSubmitButton(submitBtn, form, submitHadFocus);
        // No network: the checked answer waits in the queue (a resend after a
        // lost response is answered by its client_event_id, not counted twice).
        if (ordinarySent && !(err && err.httpStatus)
            && queueOrdinaryAnswer(form, ordinarySent.body, ordinarySent.verdict)) {
          return;
        }
        if (isRaddleLineForm(form) && raddleWordAlreadySolved(form, form.getAttribute('data-word-index'))) {
          return;
        }
        if (msg) {
          msg.textContent = (err && err.httpStatus === 403)
            ? T('Сессия устарела. Обновите страницу.')
            : T('Ошибка сети.');
        }
      });
  }

  function proportionsChipLabel(slot) {
    if (!slot) return '';
    var chip = slot.querySelector('.new-proportions-chip');
    if (!chip) return '';
    return (chip.getAttribute('data-label') || chip.textContent || '').trim();
  }
  function refreshProportionsSubmit(form) {
    if (!form || form.getAttribute('data-proportions-form') !== '1') return;
    var row = form.querySelector('.new-proportions-answer-row');
    if (!row) return;
    var left = row.querySelector('[data-side="left"]');
    var right = row.querySelector('[data-side="right"]');
    var btn = null;
    if (form.id) {
      btn = document.querySelector('button[type="submit"][data-proportions-submit][form="' + form.id + '"]');
    }
    if (!btn) btn = form.querySelector('[data-proportions-submit]');
    if (btn) btn.disabled = !(proportionsChipLabel(left) && proportionsChipLabel(right));
  }
  function refreshAllProportionsSubmits() {
    document.querySelectorAll('form.new-attempt-form[data-proportions-form="1"]').forEach(refreshProportionsSubmit);
  }

  var REPL_LINE_CONFIRM_SKIP_KEY = 'interoves_repl_line_confirm_skip';
  var pendingReplLineForm = null;

  function replStorageRevision(taskId) {
    var root = document.querySelector('.new-replacements-task[data-task-id="' + taskId + '"]');
    return root ? (root.getAttribute('data-task-revision') || '') : '';
  }
  function replUiModeKey(taskId) {
    return 'replacements_lines_ui_mode_v2_' + taskId + '_' + (replStorageRevision(taskId) || 'legacy');
  }
  function replWholeDraftKey(taskId) {
    return 'replacements_lines_whole_v3_' + taskId + '_' + (replStorageRevision(taskId) || 'legacy');
  }
  function replLinePastesKey(taskId) {
    return 'replacements_lines_linepaste_v3_' + taskId + '_' + (replStorageRevision(taskId) || 'legacy');
  }
  var ReplParse = window.ReplacementsInputParse;
  if (!ReplParse) {
    console.error('replacements_input_parse.js not loaded');
  }
  function splitWholeLines(text) {
    return ReplParse ? ReplParse.splitWholeLines(text) : String(text || '').split(/\r?\n/);
  }
  function normPasteText(s) {
    return ReplParse ? ReplParse.normPasteText(s) : String(s || '').replace(/\u00a0/g, ' ').replace(/\r\n/g, '\n');
  }
  function parseReplLineAnswersSmart(container, raw, nSlots) {
    if (!ReplParse) return null;
    return ReplParse.parseReplLineAnswersSmart(container, raw, nSlots);
  }
  /**
   * A paste into one slot's editor that clearly holds the whole line: values
   * separated by tabs or «;», quoted values, or the restored line with its
   * fixed words. A plain phrase like «ЧЁРНАЯ ДЫРА» stays one slot's guess.
   */
  function parseReplLinePasteStrict(row, raw) {
    if (!ReplParse || !row) return null;
    var n = parseInt(row.getAttribute('data-slot-count'), 10) || 0;
    if (n < 2) return null;
    var first = ReplParse.firstNonEmptyLineInRaw(normPasteText(raw)).replace(/\s+$/, '');
    if (!first.replace(/\s/g, '')) return null;
    var out = ReplParse.parseReplTabLine(first, n);
    var quoted = ReplParse.normalizeQuotesLine(first).match(/"[^"]*"|«[^»]*»/g) || [];
    if (!out && quoted.length >= 2) {
      out = ReplParse.parseReplQuotedDoubleLine(first, n) || ReplParse.parseReplGuillemetLine(first, n);
    }
    if (!out) {
      var container = row.querySelector('[data-repl-words-wrap]');
      var ex = ReplParse.extractReplWordsLiterals(container);
      // The paste is the restored line: its fixed words plus one word per slot.
      var pattern = ex.nSlots === n ? ReplParse.templateTokenPattern(ex.literals, n) : null;
      var hasFixedWords = !!pattern && pattern.some(function (w) { return w !== null; });
      if (hasFixedWords && ReplParse.letterTokenSpans(first).length === pattern.length) {
        out = ReplParse.parseReplTokenLine(first, ex.literals, n);
      }
    }
    return out && out.length === n ? out : null;
  }
  function buildFullAnswerLineFromWordsRow(row) {
    return window.ReplacementsBoard ? window.ReplacementsBoard.lineText(row) : '';
  }
  function forEachReplUnsolvedRow(taskRoot, fn) {
    taskRoot.querySelectorAll('tr.new-replacements-row:not(.new-replacements-row--solved)').forEach(fn);
  }
  function collectRowAnswersInOrder(row) {
    var out = [];
    row.querySelectorAll('input[name="answers[]"]').forEach(function (inp) {
      out.push((inp.value || '').trim());
    });
    return out;
  }
  function fillRowWordInputsFromParsed(row, parsed) {
    if (!parsed || !row || !window.ReplacementsBoard) return false;
    var lineIndex = parseInt(row.getAttribute('data-line-index'), 10);
    if (isNaN(lineIndex)) return false;
    window.ReplacementsBoard.setLineValues(row.getAttribute('data-task-id'), lineIndex, parsed);
    return true;
  }
  function replacementsApplyFillOneLineRow(row, taskRoot) {
    var pf = row.querySelector('[data-line-paste]');
    var n = parseInt(row.getAttribute('data-slot-count'), 10) || 0;
    var container = row.querySelector('[data-repl-words-wrap]');
    var form = row.querySelector('form.new-replacements-line-form');
    var msg = form && form.id ? document.querySelector('[data-msg-for="' + form.id + '"]') : null;
    var parsed = parseReplLineAnswersSmart(container, pf ? pf.value : '', n);
    if (!parsed) {
      if (msg) {
        msg.style.display = 'block';
        msg.textContent = 'Не удалось разобрать строку. Кавычки "…"/«…», Tab или целая строка как справа в «по словам».';
      }
      return;
    }
    fillRowWordInputsFromParsed(row, parsed);
    replMirrorField(pf, replLineTextFromGuesses(row), true);
    syncReplDraftFieldsFromGuesses(taskRoot, false);
    if (msg) {
      msg.style.display = 'block';
      msg.textContent = 'Подставлено. Проверить: ✓ или Ctrl+Enter.';
    }
  }
  function replacementsApplyFillWords(taskRoot) {
    var mode = taskRoot.getAttribute('data-ui-mode') || 'words';
    var msgEl = taskRoot.querySelector('[data-repl-fill-msg]');
    function setMsg(text, isErr) {
      if (!msgEl) return;
      msgEl.textContent = text || '';
      msgEl.hidden = !text;
      msgEl.classList.toggle('is-error', !!isErr);
    }
    setMsg('', false);
    if (mode !== 'whole') {
      setMsg('Эта кнопка только в режиме «Весь текст». В режиме «По строкам» используйте «Подставить» у каждой строки.', true);
      return;
    }
    var badLines = [];
    var ta = taskRoot.querySelector('.new-replacements-whole__textarea');
    var lines = ta ? splitWholeLines(ta.value) : [];
    forEachReplUnsolvedRow(taskRoot, function (row) {
      var li = parseInt(row.getAttribute('data-line-index'), 10);
      var n = parseInt(row.getAttribute('data-slot-count'), 10) || 0;
      var raw = !isNaN(li) && lines[li] !== undefined ? lines[li] : '';
      var container = row.querySelector('[data-repl-words-wrap]');
      var parsed = parseReplLineAnswersSmart(container, raw, n);
      if (!parsed) badLines.push(isNaN(li) ? '?' : String(li + 1));
      else fillRowWordInputsFromParsed(row, parsed);
    });
    if (badLines.length) {
      setMsg(
        'Не удалось разобрать строки № ' + badLines.join(', ') + '. Попробуйте кавычки "…" или «…» вокруг каждого ответа, Tab между ячейками или целую строку как в режиме «по словам».',
        true,
      );
      return;
    }
    try {
      localStorage.setItem(replUiModeKey(taskRoot.getAttribute('data-task-id')), 'words');
    } catch (e) {}
    setReplUiMode(taskRoot, 'words', true);
    syncReplDraftFieldsFromGuesses(taskRoot, true);
    setMsg('Ответы перенесены в поля по словам. Нажмите ✓ у нужных строк.', false);
  }
  function syncWholeTextareaFromLinePastes(taskRoot) {
    var rows = taskRoot.querySelectorAll('tr.new-replacements-row');
    var parts = [];
    for (var r = 0; r < rows.length; r++) {
      var row = rows[r];
      if (row.classList.contains('new-replacements-row--solved')) {
        parts.push('');
        continue;
      }
      var hasWordVals = false;
      row.querySelectorAll('input[name="answers[]"]').forEach(function (inp) {
        if ((inp.value || '').trim()) hasWordVals = true;
      });
      if (hasWordVals) {
        parts.push(buildFullAnswerLineFromWordsRow(row));
      } else {
        var pf = row.querySelector('[data-line-paste]');
        parts.push(pf ? pf.value : '');
      }
    }
    var ta = taskRoot.querySelector('.new-replacements-whole__textarea');
    if (ta) ta.value = parts.join('\n');
  }
  function syncLinePastesFromWhole(taskRoot) {
    var ta = taskRoot.querySelector('.new-replacements-whole__textarea');
    if (!ta) return;
    var lines = splitWholeLines(ta.value);
    var rows = taskRoot.querySelectorAll('tr.new-replacements-row');
    for (var r = 0; r < rows.length; r++) {
      var row = rows[r];
      if (row.classList.contains('new-replacements-row--solved')) continue;
      var pf = row.querySelector('[data-line-paste]');
      if (pf) pf.value = lines[r] !== undefined ? lines[r] : '';
    }
  }
  /*
   * The «по строкам» fields and the «весь текст» textarea mirror the shared
   * guesses, so a teammate's words show up there too. A field the player
   * edited and did not apply yet («Подставить») is left alone: it differs
   * from the text it last mirrored.
   */
  function replMirrorField(field, text, force) {
    if (!field) return;
    var mirrored = field.getAttribute('data-repl-mirrored');
    var dirty = mirrored === null
      ? !!field.value && field.value !== text
      : field.value !== mirrored;
    if (force || !dirty) field.value = text;
    field.setAttribute('data-repl-mirrored', text);
  }
  function replWholeTextFromGuesses(taskRoot) {
    var parts = [];
    taskRoot.querySelectorAll('tr.new-replacements-row').forEach(function (row) {
      var filled = !row.classList.contains('new-replacements-row--solved') &&
        collectRowEditableValues(row).some(function (v) { return !!v; });
      parts.push(filled ? buildFullAnswerLineFromWordsRow(row) : '');
    });
    while (parts.length && !parts[parts.length - 1]) parts.pop();
    return parts.join('\n');
  }
  function collectRowEditableValues(row) {
    var out = [];
    row.querySelectorAll('input[name="answers[]"][data-repl-editable]').forEach(function (inp) {
      out.push((inp.value || '').trim());
    });
    return out;
  }
  function replLineTextFromGuesses(row) {
    var parts = collectRowAnswersInOrder(row);
    return collectRowEditableValues(row).some(function (v) { return !!v; }) ? parts.join('\t') : '';
  }
  function syncReplDraftFieldsFromGuesses(taskRoot, force) {
    if (!taskRoot) return;
    forEachReplUnsolvedRow(taskRoot, function (row) {
      replMirrorField(row.querySelector('[data-line-paste]'), replLineTextFromGuesses(row), force);
    });
    replMirrorField(
      taskRoot.querySelector('.new-replacements-whole__textarea'),
      replWholeTextFromGuesses(taskRoot),
      force,
    );
    saveReplLinePastesDraft(taskRoot);
    saveReplWholeDraft(taskRoot);
  }
  function applyReplModeVisibility(taskRoot) {
    var mode = taskRoot.getAttribute('data-ui-mode') || 'words';
    taskRoot.querySelectorAll('[data-repl-lines-only]').forEach(function (el) {
      el.hidden = mode !== 'lines';
    });
    taskRoot.querySelectorAll('[data-repl-whole-only]').forEach(function (el) {
      el.hidden = mode !== 'whole';
    });
    taskRoot.querySelectorAll('[data-repl-fill-words]').forEach(function (btn) {
      btn.hidden = mode !== 'whole';
    });
    taskRoot.querySelectorAll('[data-repl-fill-line]').forEach(function (btn) {
      btn.hidden = mode !== 'lines';
    });
    var fillMsgTop = taskRoot.querySelector('[data-repl-fill-msg]');
    if (fillMsgTop && mode !== 'whole') {
      fillMsgTop.hidden = true;
      fillMsgTop.textContent = '';
      fillMsgTop.classList.remove('is-error');
    }
  }
  function setReplUiMode(taskRoot, mode, isInitial) {
    if (mode !== 'words' && mode !== 'lines' && mode !== 'whole') mode = 'words';
    taskRoot.setAttribute('data-ui-mode', mode);
    taskRoot.querySelectorAll('[data-repl-mode-btn]').forEach(function (btn) {
      var m = btn.getAttribute('data-repl-mode-btn');
      var on = m === mode;
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    applyReplModeVisibility(taskRoot);
    if (!isInitial) {
      try {
        localStorage.setItem(replUiModeKey(taskRoot.getAttribute('data-task-id')), mode);
      } catch (e) {}
    }
  }
  function switchReplUiMode(taskRoot, newMode) {
    var fillMsg = taskRoot.querySelector('[data-repl-fill-msg]');
    if (fillMsg) {
      fillMsg.textContent = '';
      fillMsg.hidden = true;
      fillMsg.classList.remove('is-error');
    }
    var old = taskRoot.getAttribute('data-ui-mode') || 'words';
    if (old === newMode) return;
    // From «по словам» nothing to carry over: the fields already mirror the
    // shared guesses (and keep any edit not applied yet).
    if (old === 'lines' && newMode === 'whole') {
      syncWholeTextareaFromLinePastes(taskRoot);
    } else if (old === 'whole' && newMode === 'lines') {
      syncLinePastesFromWhole(taskRoot);
    }
    saveReplLinePastesDraft(taskRoot);
    saveReplWholeDraft(taskRoot);
    setReplUiMode(taskRoot, newMode, false);
  }
  function saveReplWholeDraft(taskRoot) {
    var tid = taskRoot.getAttribute('data-task-id');
    var ta = taskRoot.querySelector('.new-replacements-whole__textarea');
    if (!tid || !ta) return;
    try {
      // Only an edit not applied yet; the rest comes from the shared guesses.
      if (ta.value !== ta.getAttribute('data-repl-mirrored')) {
        localStorage.setItem(replWholeDraftKey(tid), ta.value);
      } else {
        localStorage.removeItem(replWholeDraftKey(tid));
      }
    } catch (e) {}
  }
  function saveReplLinePastesDraft(taskRoot) {
    var tid = taskRoot.getAttribute('data-task-id');
    if (!tid) return;
    var o = {};
    taskRoot.querySelectorAll('[data-line-paste]').forEach(function (pf) {
      var row = pf.closest('tr');
      if (!row || row.classList.contains('new-replacements-row--solved')) return;
      var idx = row.getAttribute('data-line-index');
      if (idx !== null && pf.value !== pf.getAttribute('data-repl-mirrored')) o[idx] = pf.value;
    });
    try {
      if (Object.keys(o).length) localStorage.setItem(replLinePastesKey(tid), JSON.stringify(o));
      else localStorage.removeItem(replLinePastesKey(tid));
    } catch (e) {}
  }
  function restoreReplLinePastesDraft(taskRoot) {
    var tid = taskRoot.getAttribute('data-task-id');
    if (!tid) return;
    try {
      var raw = localStorage.getItem(replLinePastesKey(tid));
      if (!raw) return;
      var o = JSON.parse(raw);
      if (!o || typeof o !== 'object') return;
      taskRoot.querySelectorAll('[data-line-paste]').forEach(function (pf) {
        var row = pf.closest('tr');
        if (!row) return;
        var idx = row.getAttribute('data-line-index');
        if (idx !== null && o[idx] !== undefined) pf.value = o[idx];
      });
    } catch (e) {}
  }
  function restoreReplWholeDraft(taskRoot) {
    var tid = taskRoot.getAttribute('data-task-id');
    var ta = taskRoot.querySelector('.new-replacements-whole__textarea');
    if (!tid || !ta) return;
    try {
      var v = localStorage.getItem(replWholeDraftKey(tid));
      if (v !== null) ta.value = v;
    } catch (e) {}
  }
  function initReplacementsLinesUi(root) {
    var scope = root || document;
    scope.querySelectorAll('.new-replacements-task').forEach(function (taskRoot) {
      if (taskRoot.getAttribute('data-repl-ui-bound') === '1') return;
      taskRoot.setAttribute('data-repl-ui-bound', '1');
      var tid = taskRoot.getAttribute('data-task-id');
      restoreReplLinePastesDraft(taskRoot);
      restoreReplWholeDraft(taskRoot);
      syncReplDraftFieldsFromGuesses(taskRoot, false);
      var mode = 'words';
      try {
        mode = localStorage.getItem(replUiModeKey(tid)) || 'words';
      } catch (e) {}
      setReplUiMode(taskRoot, mode, true);
      taskRoot.querySelectorAll('[data-repl-mode-btn]').forEach(function (btn) {
        btn.addEventListener('click', function () {
          var m = btn.getAttribute('data-repl-mode-btn');
          if (m) switchReplUiMode(taskRoot, m);
        });
      });
      taskRoot.querySelectorAll('[data-repl-fill-words]').forEach(function (btn) {
        btn.addEventListener('click', function () {
          replacementsApplyFillWords(taskRoot);
        });
      });
      taskRoot.addEventListener('click', function (e) {
        var b = e.target && e.target.closest && e.target.closest('[data-repl-fill-line]');
        if (!b || !taskRoot.contains(b)) return;
        var row = b.closest('tr.new-replacements-row');
        if (row) replacementsApplyFillOneLineRow(row, taskRoot);
      });
      var ta = taskRoot.querySelector('.new-replacements-whole__textarea');
      if (ta) {
        ta.addEventListener('input', function () { saveReplWholeDraft(taskRoot); });
        ta.addEventListener('change', function () { saveReplWholeDraft(taskRoot); });
      }
      taskRoot.querySelectorAll('[data-line-paste]').forEach(function (pf) {
        pf.addEventListener('input', function () { saveReplLinePastesDraft(taskRoot); });
        pf.addEventListener('change', function () { saveReplLinePastesDraft(taskRoot); });
        // Enter: «Подставить». Ctrl+Enter (⌘+Enter): send the line, the field
        // going in first (applyReplLineFieldBeforeSend); focus stays here.
        pf.addEventListener('keydown', function (e) {
          if (e.key !== 'Enter' || e.altKey || e.shiftKey || e.isComposing) return;
          var row = pf.closest('tr.new-replacements-row');
          if (!row) return;
          e.preventDefault();
          if (!e.ctrlKey && !e.metaKey) {
            replacementsApplyFillOneLineRow(row, taskRoot);
            return;
          }
          var form = row.querySelector('form.new-replacements-line-form');
          if (form && form.getAttribute('data-submitting') !== '1') form.requestSubmit();
        });
      });
    });
  }
  window.initReplacementsLinesUi = initReplacementsLinesUi;

  function prepareReplacementsJsonAnswers(form) {
    var row = form.closest('tr');
    if (!row) return true;
    form.querySelectorAll('input[name="answers"][data-repl-json]').forEach(function (n) { n.remove(); });
    row.querySelectorAll('input[name="answers[]"]').forEach(function (inp) { inp.disabled = false; });
    return true;
  }
  /*
   * ✓ sends the words that stand in the text. A line typed into «По строкам»
   * or «Весь текст» and not applied yet («Подставить») goes in first, so the
   * check is of what the player sees, not of older words (a teammate's, or
   * their own from before). False when that line cannot be read.
   */
  function applyReplLineFieldBeforeSend(form) {
    var row = form.closest('tr.new-replacements-row');
    var taskRoot = form.closest('.new-replacements-task');
    if (!row || !taskRoot) return true;
    var mode = taskRoot.getAttribute('data-ui-mode') || 'words';
    var msg = form.id ? document.querySelector('[data-msg-for="' + form.id + '"]') : null;
    var n = parseInt(row.getAttribute('data-slot-count'), 10) || 0;
    var container = row.querySelector('[data-repl-words-wrap]');
    var raw = null;
    if (mode === 'lines') {
      var pf = row.querySelector('[data-line-paste]');
      if (pf && pf.value !== pf.getAttribute('data-repl-mirrored')) raw = pf.value;
    } else if (mode === 'whole') {
      var ta = taskRoot.querySelector('.new-replacements-whole__textarea');
      var li = parseInt(row.getAttribute('data-line-index'), 10);
      if (ta && !isNaN(li)) {
        var typed = splitWholeLines(ta.value)[li];
        var mirrored = splitWholeLines(ta.getAttribute('data-repl-mirrored') || '')[li];
        if (typed !== undefined && typed !== mirrored) raw = typed;
      }
    }
    // An emptied field is not a line to send: the words in the text go.
    if (raw === null || !raw.replace(/\s/g, '')) return true;
    var parsed = parseReplLineAnswersSmart(container, raw, n);
    if (!parsed) {
      if (msg) {
        msg.style.display = 'block';
        msg.textContent = mode === 'whole'
          ? 'Не удалось разобрать эту строку в «Весь текст». Кавычки "…"/«…», Tab или целая строка как в тексте.'
          : 'Не удалось разобрать строку. Кавычки "…"/«…», Tab или целая строка как в тексте.';
      }
      return false;
    }
    fillRowWordInputsFromParsed(row, parsed);
    if (mode === 'lines') replMirrorField(row.querySelector('[data-line-paste]'), replLineTextFromGuesses(row), true);
    syncReplDraftFieldsFromGuesses(taskRoot, false);
    return true;
  }

  function buildReplacementsLinePreviewFromForm(form) {
    var row = form && form.closest ? form.closest('tr') : null;
    return row ? buildFullAnswerLineFromWordsRow(row) : '';
  }
  // The ✓ the dialog was opened from: focus goes back to it on close, so a
  // confirmed line is sent from the button and keeps it (reenableSubmitButton).
  var replLineConfirmReturnFocus = null;
  function closeReplLineConfirmModal() {
    var modal = document.getElementById('new-repl-line-confirm-modal');
    pendingReplLineForm = null;
    var returnFocus = replLineConfirmReturnFocus;
    replLineConfirmReturnFocus = null;
    if (!modal) return;
    modal.setAttribute('hidden', '');
    modal.classList.remove('is-open');
    document.body.style.overflow = '';
    if (returnFocus && returnFocus.isConnected) focusPreventScroll(returnFocus);
  }
  function openReplLineConfirmModal(form) {
    var modal = document.getElementById('new-repl-line-confirm-modal');
    if (!modal) return;
    pendingReplLineForm = form;
    replLineConfirmReturnFocus = document.activeElement !== document.body ? document.activeElement : null;
    var previewEl = document.getElementById('new-repl-line-confirm-preview');
    if (previewEl) {
      var line = buildReplacementsLinePreviewFromForm(form);
      previewEl.textContent = line.length ? line : '—';
    }
    var dontShow = modal.querySelector('[data-repl-line-confirm-dont-show]');
    if (dontShow) dontShow.checked = false;
    modal.removeAttribute('hidden');
    modal.classList.add('is-open');
    document.body.style.overflow = 'hidden';
    var yesBtn = modal.querySelector('[data-repl-line-confirm-yes]');
    if (yesBtn) yesBtn.focus();
  }
  function confirmReplLineSubmit() {
    var form = pendingReplLineForm;
    var modal = document.getElementById('new-repl-line-confirm-modal');
    var chk = modal && modal.querySelector('[data-repl-line-confirm-dont-show]');
    var saveDontShow = chk && chk.checked;
    closeReplLineConfirmModal();
    if (saveDontShow) {
      try {
        localStorage.setItem(REPL_LINE_CONFIRM_SKIP_KEY, '1');
      } catch (e) {}
    }
    if (!form) return;
    form.setAttribute('data-repl-line-confirm', '1');
    form.requestSubmit();
  }
  (function replLineConfirmModalUi() {
    var modal = document.getElementById('new-repl-line-confirm-modal');
    if (!modal) return;
    document.querySelectorAll('[data-repl-line-confirm-close]').forEach(function (el) {
      el.addEventListener('click', closeReplLineConfirmModal);
    });
    var yes = modal.querySelector('[data-repl-line-confirm-yes]');
    if (yes) yes.addEventListener('click', confirmReplLineSubmit);
    modal.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        closeReplLineConfirmModal();
      }
    });
  })();

  // allowScroll ставится только там, где подсказка и есть цель действия (нажали
  // 💡). Иначе страницу уносило к подсказке на каждом setRaddleFocus: тап по
  // полю, верный ответ, live-update, перерисовка — то есть ровно «ввожу ответ, а
  // страница скроллится».
  function highlightRaddleClue(taskRoot, hintIndex, allowScroll) {
    if (!taskRoot) return;
    taskRoot.querySelectorAll('.new-raddle-clue--active').forEach(function (el) {
      el.classList.remove('new-raddle-clue--active');
    });
    taskRoot.querySelectorAll('.new-raddle-clues__list--active').forEach(function (el) {
      el.classList.remove('new-raddle-clues__list--active');
    });
    if (hintIndex === null || hintIndex === undefined || hintIndex === '') return;
    // Финал Лесенки: два блока-варианта — один раз подсвечиваем только верный ul,
    // без --active/--revealed на отдельных предложениях в обоих блоках.
    var correctOption = taskRoot.querySelector('[data-raddle-correct-option]');
    if (correctOption) {
      correctOption.classList.add('new-raddle-clues__list--active');
      if (allowScroll) {
        try {
          correctOption.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        } catch (err) {}
      }
      return;
    }
    var clues = taskRoot.querySelectorAll('.new-raddle-clue[data-hint-index="' + hintIndex + '"]');
    if (!clues.length) return;
    clues.forEach(function (clue) {
      clue.classList.add('new-raddle-clue--active');
    });
    if (allowScroll) {
      try {
        clues[0].scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      } catch (err) {}
    }
  }

  function postRaddleAssistForm(form) {
    if (form && form.dataset && form.dataset.submitting === '1') return;
    var taskRoot = form.closest('.new-raddle-task');
    var wordIdx = form.getAttribute('data-word-index');
    var clueHintIndex = form.getAttribute('data-clue-hint-index');
    var tierInput = form.querySelector('input[name="tier"]');
    var tier = tierInput ? tierInput.value : '1';
    // 💡 повторно: только подсветка, без запроса (setRaddleFocus сам вызывает highlight)
    if (tier === '1' && form.getAttribute('data-clue-already-taken') === '1') {
      if (taskRoot) setRaddleFocus(taskRoot, wordIdx, { revealClue: true });
      return;
    }
    if (form && form.dataset) form.dataset.submitting = '1';
    var taskId = form.getAttribute('data-task-id');
    // The offline pack fixes assist tiers; the next card load fetches a fresh one.
    // A hint not given (no network, a refusal) leaves the old pack in use.
    var packBeforeHint = raddleOfflinePacks[taskId];
    delete raddleOfflinePacks[taskId];
    function keepRaddlePack() {
      if (packBeforeHint && !raddleOfflinePacks[taskId]) raddleOfflinePacks[taskId] = packBeforeHint;
    }
    var msg = document.querySelector('[data-msg-for="raddle-form-' + taskId + '-' + wordIdx + '"]');
    if (msg && tier !== '1') {
      msg.style.display = 'block';
      msg.textContent = '…';
    }
    fetchWithTimeout(formSubmitUrl(form), {
      method: 'POST',
      headers: anonFetchHeaders(),
      body: formPostBody(form),
      credentials: 'same-origin',
    }, ANSWER_FETCH_TIMEOUT_MS)
      .then(parseFetchJson)
      .then(function (data) {
        if (form && form.dataset) form.dataset.submitting = '0';
        if (!data || data.status !== 'ok') keepRaddlePack();
        if (!data || !data.status) {
          if (msg) {
            msg.style.display = 'block';
            msg.textContent = T('Ошибка ответа.');
          }
          return;
        }
        flushAnalyticsEvents(data);
        // 💡: ok или duplicate → подсветить; при ok обновить HTML
        if (tier === '1' && (data.status === 'ok' || data.status === 'duplicate')) {
          if (data.status === 'ok' && data.update_task_html_new && typeof applyNewUiTaskHtml === 'function') {
            if (!applyRaddleTaskHtmlOrReload(data, taskId, 'assist-clue')) return;
            var fresh = document.querySelector('.new-raddle-task[data-task-id="' + taskId + '"]');
            if (fresh) setRaddleFocus(fresh, wordIdx, { revealClue: true });
            return;
          }
          if (taskRoot) {
            // В режиме двух блоков — revealed только у верного варианта.
            var revealRoot = taskRoot.querySelector('[data-raddle-correct-option]') || taskRoot;
            revealRoot.querySelectorAll(
              '.new-raddle-clue[data-hint-index="' + clueHintIndex + '"]'
            ).forEach(function (clue) {
              clue.classList.add('new-raddle-clue--revealed');
            });
            setRaddleFocus(taskRoot, wordIdx, { revealClue: true });
          }
          if (msg) {
            msg.textContent = '';
            msg.style.display = 'none';
          }
          return;
        }
        if (data.status === 'ok') {
          if (data.update_task_html_new && typeof applyNewUiTaskHtml === 'function') {
            if (!applyRaddleTaskHtmlOrReload(data, taskId, data.raddle_auto_solved ? 'assist-auto-solved' : 'assist')) return;
            return;
          }
          window.location.reload();
          return;
        }
        var texts = {
          duplicate: 'Подсказка уже использована.',
          need_clue_first: 'Сначала возьмите подсказку.',
          not_playable: 'Это слово сейчас нельзя подсказать.',
          already_solved: 'Слово уже решено.',
          no_more_letters: 'Последнюю букву слова не открываем.',
          disabled: 'Подсказки отключены.',
          no_access: 'Нет доступа.',
        };
        if (msg) {
          msg.style.display = 'block';
          msg.textContent = texts[data.status] || ('Не удалось: ' + data.status);
        }
      })
      .catch(function (err) {
        keepRaddlePack();
        if (form && form.dataset) form.dataset.submitting = '0';
        if (msg) {
          msg.style.display = 'block';
          msg.textContent = (err && err.httpStatus === 403)
            ? T('Сессия устарела. Обновите страницу.')
            : T('Ошибка сети.');
        }
      });
  }

  function raddleStatusText(status) {
    var texts = {
      duplicate: 'Вы уже отправляли это слово.',
      empty: T('Пустой ответ.'),
      no_team: T('Для командного режима нужна команда.'),
      no_profile: T('Нужно заполнить профиль.'),
      no_anon: T('Не удалось отправить ответ. Обновите страницу и попробуйте ещё раз.'),
      no_access: T('Нет доступа к отправке.'),
      invalid_form: T('Не удалось отправить ответ (проверьте поле и попробуйте ещё раз).'),
      attempt_limit_exceeded: 'Попытки по этому слову закончились.',
      not_all_required_hints_taken: T('Сначала возьмите требуемые подсказки.'),
    };
    return texts[status] || T('Не удалось отправить ответ. Обновите страницу и попробуйте ещё раз.');
  }

  function syncRaddleStickyPinRowState(taskRoot) {
    var pin = getRaddleStickyPin(taskRoot);
    var table = getRaddleLadderTable(taskRoot);
    if (!pin || !table) return;
    pin.querySelectorAll('.new-raddle-sticky-pin__row[data-word-index]').forEach(function (pinRow) {
      var idx = pinRow.getAttribute('data-word-index');
      var src = table.querySelector('.new-raddle-row[data-word-index="' + idx + '"]');
      if (!src) return;
      pinRow.classList.toggle('new-raddle-row--wrong', src.classList.contains('new-raddle-row--wrong'));
      pinRow.classList.toggle('new-raddle-row--checking', src.classList.contains('new-raddle-row--checking'));
    });
  }

  function clearRaddleWrong(row) {
    if (row) row.classList.remove('new-raddle-row--wrong');
    var taskRoot = row && row.closest ? row.closest('.new-raddle-task') : null;
    if (taskRoot) syncRaddleStickyPinRowState(taskRoot);
  }

  function markRaddleWrong(row, input) {
    if (row) row.classList.add('new-raddle-row--wrong');
    var taskRoot = row && row.closest ? row.closest('.new-raddle-task') : null;
    // The input DOM did not change, so its native focus is already preserved.
    // Refocusing from an async response would reopen a keyboard dismissed while
    // the request was in flight (Android keeps such inputs as activeElement).
    if (taskRoot) syncRaddleStickyPinRowState(taskRoot);
  }

  // Пока ответ проверяется, показываем крутящийся индикатор вместо ❌.
  function setRaddleRowChecking(row, checking) {
    if (!row) return;
    if (checking) {
      row.classList.remove('new-raddle-row--wrong');
      row.classList.add('new-raddle-row--checking');
    } else {
      row.classList.remove('new-raddle-row--checking');
    }
    var taskRoot = row.closest ? row.closest('.new-raddle-task') : null;
    if (taskRoot) syncRaddleStickyPinRowState(taskRoot);
  }

  // Клиентский таймаут одной попытки отправки ответа в Лесенке (мс).
  // Повторы (abort/timeout и TypeError offline) — до RADDLE_MAX_ATTEMPTS: все они
  // несут один client_event_id, и сервер отвечает на повтор уже записанным ходом.
  var RADDLE_FETCH_TIMEOUT_MS = 15000;
  // An answer, a ladder hint or a wall guess blocks its form while in flight
  // (dataset.submitting): a request a bad network never answers must end, or
  // the form ignores every later press until a reload (as in bugs #359, #381).
  // Longer than the ladder's: a timed-out answer the server did take shows up
  // on the next refresh, and a resend may count as another attempt.
  var ANSWER_FETCH_TIMEOUT_MS = 30000;
  var RADDLE_MAX_ATTEMPTS = 3;
  var RADDLE_RETRY_DELAY_MS = 400;
  function fetchWithTimeout(url, options, timeoutMs) {
    options = options || {};
    if (typeof AbortController === 'undefined' || !timeoutMs) {
      return fetch(url, options);
    }
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, timeoutMs);
    var opts = {};
    for (var k in options) { if (options.hasOwnProperty(k)) opts[k] = options[k]; }
    opts.signal = controller.signal;
    return fetch(url, opts).finally(function () { clearTimeout(timer); });
  }

  // Авто-режим (не турнир): нет кнопки, ответ уходит когда набрано нужное число символов.
  function setRaddleInputBusy(input, busy) {
    if (!input) return;
    if (busy) {
      input.setAttribute('data-raddle-busy', '1');
      input.setAttribute('aria-busy', 'true');
    } else {
      input.removeAttribute('data-raddle-busy');
      input.removeAttribute('aria-busy');
    }
  }

  var raddleRestoringDrafts = false;
  // In-flight and "same value already sent" locks live in raddleRequests, not on
  // DOM nodes, so both survive applyNewUiTaskHtml() replacing the task card.
  function raddleFlightKeyFromIds(taskId, wordIdx) {
    return raddleRequests.key(taskId, wordIdx);
  }
  function raddleFlightKey(form, wordIdx) {
    var taskId = form && form.getAttribute && form.getAttribute('data-task-id');
    var idx = wordIdx;
    if (idx === null || idx === undefined || idx === '') {
      idx = form && form.getAttribute ? form.getAttribute('data-word-index') : '';
    }
    return raddleRequests.key(taskId, idx);
  }
  function raddleFlightKeyForInput(input) {
    if (!input) return '';
    var taskRoot = input.closest ? input.closest('.new-raddle-task') : null;
    var row = input.closest ? input.closest('.new-raddle-row[data-word-index]') : null;
    if (!taskRoot || !row) return '';
    return raddleRequests.key(
      taskRoot.getAttribute('data-task-id'),
      row.getAttribute('data-word-index')
    );
  }
  function releaseRaddleSubmitLock(input) {
    raddleRequests.clearSubmitted(raddleFlightKeyForInput(input));
  }

  // Черновики средних слов + struck-метки подсказок (sessionStorage переживает re-render HTML).
  function raddleStorageRevision(taskId) {
    var root = document.querySelector('.new-raddle-task[data-task-id="' + taskId + '"]');
    return root ? (root.getAttribute('data-raddle-storage-revision') || '') : '';
  }
  function raddleDraftsStorageKey(taskId) {
    return 'raddle_drafts_' + taskId + '_' + (raddleStorageRevision(taskId) || 'legacy');
  }
  function raddleClueMarksStorageKey(taskId) {
    return 'raddle_clue_marks_' + taskId + '_' + (raddleStorageRevision(taskId) || 'legacy');
  }
  function readRaddleJsonMap(key) {
    try {
      var raw = sessionStorage.getItem(key);
      if (!raw) return {};
      var o = JSON.parse(raw);
      return o && typeof o === 'object' && !Array.isArray(o) ? o : {};
    } catch (e) {
      return {};
    }
  }
  function writeRaddleJsonMap(key, obj) {
    try {
      sessionStorage.setItem(key, JSON.stringify(obj || {}));
    } catch (e) {}
  }
  function raddleRowWordIndex(row, input) {
    if (row && row.getAttribute) {
      var fromRow = row.getAttribute('data-word-index');
      if (fromRow !== null && fromRow !== '') return String(fromRow);
    }
    if (input && input.getAttribute) {
      var fromInput = input.getAttribute('data-word-index');
      if (fromInput !== null && fromInput !== '') return String(fromInput);
    }
    return '';
  }
  function updateRaddleDraftHourglass(row, letters) {
    if (!row || !row.classList.contains('new-raddle-row--draft')) return;
    var mark = row.querySelector('.new-raddle-draft-mark');
    if (!mark) return;
    if (letters && String(letters).length) {
      mark.removeAttribute('hidden');
    } else {
      mark.setAttribute('hidden', '');
    }
  }
  function saveRaddleDraftLetters(input, letters) {
    if (!input || raddleRestoringDrafts) return;
    var taskRoot = input.closest('.new-raddle-task');
    var row = input.closest('.new-raddle-row');
    if (!taskRoot || !row || row.closest('.new-raddle-sticky-pin')) return;
    var taskId = taskRoot.getAttribute('data-task-id');
    var idx = raddleRowWordIndex(row, input);
    if (!taskId || !idx) return;
    var key = raddleDraftsStorageKey(taskId);
    var drafts = readRaddleJsonMap(key);
    var val = letters || '';
    if (val) {
      drafts[idx] = val;
    } else {
      delete drafts[idx];
    }
    writeRaddleJsonMap(key, drafts);
    updateRaddleDraftHourglass(row, val);
    scheduleRaddleDraftSync(taskId, idx, val);
  }
  function restoreRaddleDrafts(taskRoot) {
    if (!taskRoot) return;
    var taskId = taskRoot.getAttribute('data-task-id');
    if (!taskId) return;
    var key = raddleDraftsStorageKey(taskId);
    var drafts = readRaddleJsonMap(key);
    var keep = {};
    var table = getRaddleLadderTable(taskRoot);
    // Нет таблицы — не трогаем storage (не затираем черновики из-за гонки DOM).
    if (!table) return;
    raddleRestoringDrafts = true;
    try {
      table.querySelectorAll('.new-raddle-row[data-word-index]').forEach(function (row) {
        if (row.classList.contains('new-raddle-row--solved')) return;
        var idx = row.getAttribute('data-word-index');
        var input = row.querySelector('input.new-raddle-input[data-raddle-format]');
        if (!input || !idx) return;
        var current = getRaddleInputLetters(input);
        // Уже заполненное (💡💡 revealed или bind с value) не перезаписываем черновиком.
        // С открытыми буквами поле не бывает пустым: черновик встаёт за ними.
        if (current && !input.hasAttribute('data-raddle-opened')) {
          keep[String(idx)] = current;
          updateRaddleDraftHourglass(row, current);
          return;
        }
        var letters = drafts[String(idx)] || input.getAttribute('data-raddle-server-draft') || '';
        if (letters) {
          keep[String(idx)] = letters;
          softSetRaddleLetters(input, letters);
        }
        updateRaddleDraftHourglass(row, letters);
      });
      writeRaddleJsonMap(key, keep);
    } finally {
      raddleRestoringDrafts = false;
    }
  }
  function setRaddleClueStruck(taskRoot, hintIndex, struck) {
    if (!taskRoot || hintIndex === null || hintIndex === undefined || hintIndex === '') return;
    taskRoot.querySelectorAll(
      '.new-raddle-clues__section--unused .new-raddle-clue[data-hint-index="' + hintIndex + '"]'
    ).forEach(function (li) {
      li.classList.toggle('new-raddle-clue--struck', !!struck);
      var btn = li.querySelector('.new-raddle-clue__mark');
      if (btn) btn.setAttribute('aria-pressed', struck ? 'true' : 'false');
    });
  }
  function restoreRaddleClueMarks(taskRoot) {
    if (!taskRoot) return;
    var taskId = taskRoot.getAttribute('data-task-id');
    if (!taskId) return;
    var key = raddleClueMarksStorageKey(taskId);
    var marks = readRaddleJsonMap(key);
    var keep = {};
    var unused = taskRoot.querySelectorAll(
      '.new-raddle-clues__section--unused .new-raddle-clue[data-hint-index]'
    );
    var present = {};
    unused.forEach(function (li) {
      var hi = String(li.getAttribute('data-hint-index'));
      present[hi] = true;
      if (li.classList.contains('new-raddle-clue--struck')) marks[hi] = true;
    });
    Object.keys(marks).forEach(function (hi) {
      if (!marks[hi] || !present[hi]) return;
      keep[hi] = true;
      setRaddleClueStruck(taskRoot, hi, true);
    });
    writeRaddleJsonMap(key, keep);
  }
  function toggleRaddleClueMark(taskRoot, hintIndex) {
    if (!taskRoot || hintIndex === null || hintIndex === undefined || hintIndex === '') return;
    var taskId = taskRoot.getAttribute('data-task-id');
    if (!taskId) return;
    var key = raddleClueMarksStorageKey(taskId);
    var marks = readRaddleJsonMap(key);
    var hi = String(hintIndex);
    var next = !marks[hi];
    if (next) {
      marks[hi] = true;
    } else {
      delete marks[hi];
    }
    writeRaddleJsonMap(key, marks);
    setRaddleClueStruck(taskRoot, hi, next);
    var patch = {};
    patch[hi] = next;
    postRaddleUi(taskId, null, patch);
  }

  var RADDLE_UI_DEBOUNCE_MS = 200;
  var raddleUiDraftTimers = Object.create(null);
  var raddleUiDraftPending = Object.create(null);
  var raddleUiRevisions = Object.create(null);
  // The server refuses drafts for a finished official game (replay_required):
  // stop autosaving that task instead of sending every keystroke for a 409.
  var raddleUiRefused = Object.create(null);

  function raddleRowIsLocallyEditing(taskRoot, wordIdx) {
    if (!taskRoot || !hasRaddleInputIntent(taskRoot)) return false;
    var active = document.activeElement;
    if (!active || !active.closest) return false;
    var row = active.closest('.new-raddle-row[data-word-index]');
    return !!(row && String(row.getAttribute('data-word-index')) === String(wordIdx));
  }

  function postRaddleUi(taskId, draftsPatch, marksPatch) {
    if (!taskId || raddleUiRefused[taskId]) return Promise.resolve(null);
    if (!draftsPatch && !marksPatch) return Promise.resolve(null);
    var params = new URLSearchParams();
    params.set('game_id', PAGE.gameId);
    if (anonKey) params.set('anon_key', anonKey);
    if (draftsPatch) params.set('drafts', JSON.stringify(draftsPatch));
    if (marksPatch) params.set('clue_marks', JSON.stringify(marksPatch));
    var nextRevision = Number(raddleUiRevisions[taskId] || 0) + 1;
    raddleUiRevisions[taskId] = nextRevision;
    params.set('ui_revision', String(nextRevision));
    if (window.InterovesPageCsrf) window.InterovesPageCsrf.stampParams(params);
    if (window.WordSaladPath && typeof window.WordSaladPath.stampOfferShare === 'function') {
      window.WordSaladPath.stampOfferShare(params);
    }
    var headers = anonFetchHeaders({
      'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
    });
    var context = gameplayContextForTask(taskId);
    if (context) headers['X-Interoves-Gameplay-Context'] = context;
    return fetch('/send_raddle_ui/' + taskId + '/', {
      method: 'POST',
      headers: headers,
      body: params.toString(),
      credentials: 'same-origin',
    }).then(function (r) {
      // Overload and server errors are temporary: null makes the board retry.
      if (r.status >= 500 || r.status === 429) return null;
      return parseFetchJson(r);
    }).then(function (data) {
      if (data && data.context_mismatch) showGameplayContextMismatch(null, data.context_mismatch);
      else if (data && data.error === 'stale_replay') window.location.reload();
      else if (data && data.error === 'replay_required') {
        raddleUiRefused[taskId] = true;
        clearTimeout(raddleUiDraftTimers[taskId]);
        if (typeof window.revealReplayControl === 'function') window.revealReplayControl();
      }
      var payload = data && data.raddle_ui && data.raddle_ui[String(taskId)];
      var serverRevision = payload && Number(payload.revision);
      if (Number.isFinite(serverRevision)) {
        raddleUiRevisions[taskId] = Math.max(
          Number(raddleUiRevisions[taskId] || 0), serverRevision,
        );
      }
      return data;
    }).catch(function () { return null; });
  }

  function scheduleRaddleDraftSync(taskId, wordIdx, letters) {
    if (!taskId || wordIdx === null || wordIdx === undefined || wordIdx === '') return;
    var pending = raddleUiDraftPending[taskId] || {};
    pending[String(wordIdx)] = letters || '';
    raddleUiDraftPending[taskId] = pending;
    clearTimeout(raddleUiDraftTimers[taskId]);
    raddleUiDraftTimers[taskId] = setTimeout(function () {
      var patch = raddleUiDraftPending[taskId];
      raddleUiDraftPending[taskId] = {};
      postRaddleUi(taskId, patch, null);
    }, RADDLE_UI_DEBOUNCE_MS);
  }

  function applyRaddleUiState(uiMap, opts) {
    opts = opts || {};
    var fromRemote = !!opts.fromRemote;
    if (!uiMap) return;
    Object.keys(uiMap).forEach(function (taskId) {
      var payload = uiMap[taskId];
      if (!payload || typeof payload !== 'object') return;
      var remoteRevision = Number(payload.revision);
      if (Number.isFinite(remoteRevision)) {
        raddleUiRevisions[taskId] = Math.max(
          Number(raddleUiRevisions[taskId] || 0), remoteRevision,
        );
      }
      var taskRoot = document.querySelector('.new-raddle-task[data-task-id="' + taskId + '"]');
      if (!taskRoot) return;
      var drafts = payload.drafts && typeof payload.drafts === 'object' ? payload.drafts : {};
      var marks = payload.clue_marks && typeof payload.clue_marks === 'object' ? payload.clue_marks : {};
      var stored = readRaddleJsonMap(raddleDraftsStorageKey(taskId));
      var pending = raddleUiDraftPending[taskId] || {};
      var keep = {};
      function protectLocal(idx) {
        return fromRemote && (
          raddleRowIsLocallyEditing(taskRoot, idx) ||
          Object.prototype.hasOwnProperty.call(pending, String(idx))
        );
      }
      Object.keys(drafts).forEach(function (idx) {
        if (protectLocal(idx)) {
          if (stored[idx]) keep[idx] = stored[idx];
          return;
        }
        var letters = drafts[idx] || '';
        if (letters) keep[idx] = letters;
        var row = taskRoot.querySelector(
          '.new-raddle-ladder .new-raddle-row[data-word-index="' + idx + '"]'
        );
        var input = row && row.querySelector('input.new-raddle-input[data-raddle-format]');
        if (!input) return;
        if (!RaddleCtl.shouldApplyRemoteDraft({
          fromRemote: fromRemote,
          locallyEditing: raddleRowIsLocallyEditing(taskRoot, idx),
          hasPendingLocal: Object.prototype.hasOwnProperty.call(pending, String(idx)),
          rowSolved: !!(row && row.classList.contains('new-raddle-row--solved')),
          currentLetters: getRaddleInputLetters(input),
          remoteLetters: letters,
        })) return;
        raddleRestoringDrafts = true;
        try { softSetRaddleLetters(input, letters); }
        finally { raddleRestoringDrafts = false; }
        syncRaddlePinFromRealInput(input, letters);
        updateRaddleDraftHourglass(row, letters);
      });
      Object.keys(stored).forEach(function (idx) {
        if (Object.prototype.hasOwnProperty.call(keep, idx)) return;
        if (Object.prototype.hasOwnProperty.call(drafts, idx)) return;
        if (protectLocal(idx) && stored[idx]) keep[idx] = stored[idx];
      });
      writeRaddleJsonMap(raddleDraftsStorageKey(taskId), keep);
      var markKeep = {};
      Object.keys(marks).forEach(function (hi) {
        if (marks[hi]) markKeep[hi] = true;
      });
      writeRaddleJsonMap(raddleClueMarksStorageKey(taskId), markKeep);
      taskRoot.querySelectorAll(
        '.new-raddle-clues__section--unused .new-raddle-clue[data-hint-index]'
      ).forEach(function (li) {
        var hi = String(li.getAttribute('data-hint-index'));
        setRaddleClueStruck(taskRoot, hi, !!markKeep[hi]);
      });
    });
  }
  window.applyRaddleUiState = applyRaddleUiState;

  function clearRaddleUiStateForReset() {
    document.querySelectorAll('.new-raddle-task[data-task-id]').forEach(function (taskRoot) {
      var taskId = taskRoot.getAttribute('data-task-id');
      if (!taskId) return;
      clearTimeout(raddleUiDraftTimers[taskId]);
      raddleUiDraftTimers[taskId] = null;
      raddleUiDraftPending[taskId] = {};
      try {
        sessionStorage.removeItem(raddleDraftsStorageKey(taskId));
        sessionStorage.removeItem(raddleClueMarksStorageKey(taskId));
        sessionStorage.removeItem('raddle_drafts_' + taskId);
        sessionStorage.removeItem('raddle_clue_marks_' + taskId);
      } catch (e) {}
      // The kept card still shows the words solved before the reset, and the
      // reset does not change the task revision: on reload the page would play
      // those words back. Queued moves are from before the reset too.
      try {
        if (raddleOfflineStore) raddleOfflineStore.removeItem(RADDLE_OFFLINE_STORE_PREFIX + taskId);
      } catch (e) {}
      if (raddleOutbox) raddleOutbox.clear(taskId);
      delete raddleOfflinePacks[taskId];
    });
  }
  window.clearRaddleUiStateForReset = clearRaddleUiStateForReset;

  function clearWordSaladStateForReset() {
    var taskIds = {};
    document.querySelectorAll('[data-word-salad-root][data-task-id]').forEach(function (root) {
      var taskId = root.getAttribute('data-task-id');
      if (taskId) taskIds[String(taskId)] = true;
    });
    try {
      for (var i = localStorage.length - 1; i >= 0; i--) {
        var key = localStorage.key(i) || '';
        if (key.indexOf('interoves_word_salad_') !== 0) continue;
        Object.keys(taskIds).forEach(function (taskId) {
          if (key.indexOf(':' + taskId + ':') >= 0 || key.slice(-(taskId.length + 1)) === ':' + taskId) {
            localStorage.removeItem(key);
          }
        });
      }
    } catch (e) {}
  }
  window.clearWordSaladStateForReset = clearWordSaladStateForReset;

  // Каскад после продвижения: только обычный режим (data-raddle-auto есть
  // лишь вне турнира). Цепочку начал верный ход игрока, поэтому она идёт до
  // конца, даже если клавиатура закрылась по пути (Android закрывает IME при
  // перерисовке карточки, а локальный шаг ждёт 320 мс). Без сессии ввода шаг
  // только не переносит фокус — это решает focusRaddlePlayableInput.
  // A chain played on the page (offline pack) resolves in milliseconds and
  // turned every word green at once; through the server each step waited for
  // its answer. Locally each next step waits a beat, so the words still go
  // green one after another.
  var RADDLE_CASCADE_STEP_MS = 320;

  function maybeCascadeRaddlePlayable(taskRoot) {
    if (!taskRoot) return;
    var taskId = taskRoot.getAttribute('data-task-id');
    var pack = taskId ? raddleOfflinePacks[taskId] : null;
    if (!pack || !raddlePackFits(pack, taskRoot)) {
      cascadeRaddlePlayableNow(taskRoot);
      return;
    }
    window.setTimeout(function () {
      cascadeRaddlePlayableNow(document.querySelector('.new-raddle-task[data-task-id="' + taskId + '"]'));
    }, RADDLE_CASCADE_STEP_MS);
  }

  function cascadeRaddlePlayableNow(taskRoot) {
    if (!taskRoot) return;
    var focusRow = taskRoot.querySelector(
      '.new-raddle-ladder .new-raddle-row--focus.new-raddle-row--playable'
    );
    if (!focusRow) return;
    var input = focusRow.querySelector('input.new-raddle-input[data-raddle-format]');
    if (!input) return;
    var letters = getRaddleInputLetters(input);
    var fmt = input.getAttribute('data-raddle-format') || '';
    var target = (typeof RaddleMaskedInput !== 'undefined' && RaddleMaskedInput.slotCount)
      ? RaddleMaskedInput.slotCount(fmt) : 0;
    if (!RaddleCtl.shouldCascadeSubmit({
      isTournament: input.getAttribute('data-raddle-auto') !== '1',
      hasAuto: input.getAttribute('data-raddle-auto') === '1',
      filled: !!(target && letters && letters.length === target),
    })) return;
    submitRaddleAuto(input, letters);
  }

  // Raddle auto-submit — контракт: agents/raddle.md, games/raddle_response_contract.py
  //
  // Одна функция синхронизации на все сценарии продвижения. advanceFocus
  // отделён от перерисовки: raddle_stale_ui обновляет HTML, но текущий ввод
  // «продвинутым» не считает и фокус не переносит.
  function syncRaddleUiAfterAdvance(form, data, row, input, wordIdx, advanceFocus) {
    var refRole = row ? (row.getAttribute('data-ref-role') || 'prev') : 'prev';
    var solvedIdx = RaddleCtl.resolveWordIndex(data, wordIdx);
    var taskId = form.getAttribute('data-task-id');
    releaseRaddleSubmitLock(input);
    raddleRequests.clearSubmitted(raddleRequests.key(taskId, wordIdx));
    if (!data.update_task_html_new || typeof applyNewUiTaskHtml !== 'function') {
      window.location.reload();
      return true;
    }
    // До перерисовки: init пересобирает пин и не должен держать его старым hold'ом.
    if (advanceFocus) raddleSession.noteAdvance();
    if (!applyRaddleTaskHtmlOrReload(data, taskId, 'attempt')) return false;
    if (!advanceFocus) return true;
    focusRaddleNext(taskId, solvedIdx, refRole);
    var fresh = document.querySelector('.new-raddle-task[data-task-id="' + taskId + '"]');
    maybeCascadeRaddlePlayable(fresh);
    return true;
  }

  function showRaddleWrongFeedback(row, input, msg, messageText) {
    markRaddleWrong(row, input);
    if (msg) {
      if (messageText) {
        msg.style.display = 'block';
        msg.textContent = messageText;
      } else {
        msg.textContent = '';
        msg.style.display = 'none';
      }
    }
    var taskRoot = row && row.closest ? row.closest('.new-raddle-task') : null;
    if (taskRoot) syncRaddleStickyPinRowState(taskRoot);
  }

  function raddleLiveElements(form, input, row) {
    var liveInput = input;
    if (form && form.id) {
      var q = document.querySelector('input[name="word"][form="' + form.id + '"]');
      if (q) liveInput = q;
    }
    var liveRow = liveInput ? liveInput.closest('.new-raddle-row') : row;
    return { input: liveInput, row: liveRow };
  }

  function raddleVerdictMessage(verdict, data) {
    if (verdict.messageKey === 'duplicate') return raddleStatusText('duplicate');
    if (verdict.messageKey === 'bad_response') return T('Ошибка ответа.');
    if (verdict.messageKey === 'status') return raddleStatusText(data && data.status);
    return '';
  }

  function applyRaddleTaskHtmlOrReload(data, taskId, source) {
    if (!data || !data.update_task_html_new || typeof applyNewUiTaskHtml !== 'function') {
      window.location.reload();
      return false;
    }
    try {
      if (!applyNewUiTaskHtml(data.update_task_html_new)) {
        window.location.reload();
        return false;
      }
      return true;
    } catch (err) {
      // The answer is already committed on the server. Never leave the old
      // DOM looking unsolved because a post-response hook failed.
      try {
        console.error('raddle_html_apply_failed', {
          taskId: taskId,
          wordIndex: data.raddle_word_index,
          source: source || 'unknown',
          error: err,
        });
      } catch (loggingError) {}
      window.location.reload();
      return false;
    }
  }

  // Единственный исполнитель матрицы ответов сервера: решение принимает
  // RaddleState.classifyAttemptResponse, здесь только применяются эффекты.
  function applyRaddleAttemptResponse(form, input, row, data, wordIdx) {
    var live = raddleLiveElements(form, input, row);
    input = live.input;
    row = live.row;
    var msg = document.querySelector('[data-msg-for="' + form.id + '"]');
    if (data && data.context_mismatch) {
      showGameplayContextMismatch(msg, data.context_mismatch);
      return;
    }
    if (data && data.reload_required) {
      if (msg) msg.textContent = T('Сессия устарела. Страница будет обновлена.');
      window.setTimeout(function () { window.location.reload(); }, 250);
      return;
    }
    var verdict = RaddleCtl.classifyAttemptResponse(data);
    if (verdict.releaseSubmitLock) releaseRaddleSubmitLock(input);
    if (verdict.replaceHtml) {
      if (verdict.clearMessage && msg) { msg.textContent = ''; msg.style.display = 'none'; }
      syncRaddleUiAfterAdvance(form, data, row, input, wordIdx, verdict.advanceFocus);
      return;
    }
    if (verdict.markWrong) {
      showRaddleWrongFeedback(row, input, msg, raddleVerdictMessage(verdict, data));
      return;
    }
    if (verdict.messageKey && msg) {
      msg.style.display = 'block';
      msg.textContent = raddleVerdictMessage(verdict, data);
    }
  }

  function liveRaddleForm(form) {
    return (window.InterovesFetchJson && window.InterovesFetchJson.liveElement)
      ? window.InterovesFetchJson.liveElement(form)
      : form;
  }

  function raddleWordAlreadySolved(form, wordIdx) {
    var taskId = form && form.getAttribute && form.getAttribute('data-task-id');
    if (window.InterovesFetchJson && window.InterovesFetchJson.wordRowIsSolved) {
      return window.InterovesFetchJson.wordRowIsSolved(document, taskId, wordIdx);
    }
    return false;
  }

  function postRaddleAutoForm(form, input, submitValue) {
    if (!form) return false;
    var wordIdx = form.getAttribute('data-word-index');
    var flightKey = raddleFlightKey(form, wordIdx);
    if (form.dataset && form.dataset.submitting === '1') return false;
    if (!raddleRequests.begin(flightKey)) return false;
    if (form.dataset) form.dataset.submitting = '1';
    setRaddleInputBusy(input, true);
    var row = input ? input.closest('.new-raddle-row') : null;
    setRaddleRowChecking(row, true);
    // Все автоповторы этой отправки несут один id: на повтор сервер отвечает
    // уже записанным ходом, поэтому повторять после abort/таймаута безопасно.
    var clientEventId = window.InterovesClientEventId.create();

    // На протяжении всех автопопыток вход остаётся busy, а спиннер крутится,
    // чтобы не улетело два параллельных запроса и не мигал крестик.
    function finish() {
      raddleRequests.end(flightKey);
      var currentForm = liveRaddleForm(form) || form;
      var live = raddleLiveElements(currentForm, input, row);
      if (currentForm && currentForm.dataset) currentForm.dataset.submitting = '0';
      if (form && form.dataset && form !== currentForm) form.dataset.submitting = '0';
      setRaddleInputBusy(live.input, false);
      setRaddleInputBusy(input, false);
      setRaddleRowChecking(live.row, false);
      setRaddleRowChecking(row, false);
    }

    function attemptOnce(attempt) {
      var currentForm = liveRaddleForm(form) || form;
      var live = raddleLiveElements(currentForm, input, row);
      if (raddleWordAlreadySolved(currentForm || form, wordIdx)) {
        finish();
        return;
      }
      var requestForm = currentForm;
      var requestInput = live.input || input;
      var body = formPostBody(requestForm);
      // Every delivery of this move (one client_event_id) carries the word
      // the page checked, not whatever the field holds by now.
      if (postedWord != null) body.set('word', postedWord);
      body.set('client_event_id', clientEventId);
      if (clientVerdict) body.set('client_verdict', clientVerdict);
      var pending = fetchWithTimeout(formSubmitUrl(requestForm), {
        method: 'POST',
        headers: anonFetchHeaders(),
        body: body,
        credentials: 'same-origin',
      }, RADDLE_FETCH_TIMEOUT_MS);
      // Блокировка того же значения ставится только теперь, когда fetch реально
      // ушёл: иначе неотправленное слово нельзя было бы отправить повторно.
      if (attempt === 1 && submitValue != null) {
        raddleRequests.markSubmitted(flightKey, submitValue);
      }
      pending
        .then(parseFetchJson)
        .then(function (data) {
          finish();
          try {
            var appliedForm = liveRaddleForm(form) || requestForm;
            var applied = raddleLiveElements(appliedForm, requestInput, row);
            flushAnalyticsEvents(data);
            applyRaddleAttemptResponse(appliedForm, applied.input, applied.row, data, wordIdx);
          } catch (e) {
            var fallbackTaskId = data && (data.task_id || (requestForm && requestForm.getAttribute('data-task-id')));
            applyRaddleTaskHtmlOrReload(data, fallbackTaskId, 'attempt-response-exception');
          }
        })
        .catch(function (err) {
          // Строка уже решена (живой апдейт напарника) — ошибку не показываем.
          if (raddleWordAlreadySolved(form, wordIdx)) {
            finish();
            return;
          }
          var failure = RaddleCtl.classifyRequestFailure(err, attempt, RADDLE_MAX_ATTEMPTS, { idempotent: true });
          if (failure.retry) {
            setTimeout(function () { attemptOnce(attempt + 1); }, RADDLE_RETRY_DELAY_MS);
            return;
          }
          finish();
          if (offlineMove && failure.reason !== 'forbidden') {
            commitRaddleOfflineMove(offlineMove, form, input, row, wordIdx, { offline: true });
            return;
          }
          // Слово не ушло — снимаем блокировку, чтобы «Повторить» и Enter работали.
          raddleRequests.clearSubmitted(flightKey);
          var errForm = liveRaddleForm(form) || form;
          var errLive = raddleLiveElements(errForm, input, row);
          showRaddleRequestError(errForm, errLive.input || input, failure);
        });
    }

    // Неверное по мнению страницы слово краснеет сразу; верное по-прежнему ждёт
    // сервер: перерисовывать лесенку и переносить фокус может только он.
    var clientVerdict = null;
    var postedWord = null;
    var offlineMove = null;
    function readPostedWord() {
      return formPostBody(liveRaddleForm(form) || form).get('word');
    }
    RaddleCtl.settleVerdict(readPostedWord, function (word) {
      return raddleClientVerdict(form, wordIdx, word);
    }).catch(function () {
      // The page check is optional; the move must still reach the server.
      return { word: readPostedWord(), verdict: null };
    }).then(function (settled) {
      var verdict = settled.verdict;
      postedWord = settled.word;
      clientVerdict = verdict;
      offlineMove = prepareRaddleOfflineMove(form, wordIdx, postedWord, verdict, clientEventId);
      // With the pack the move plays at once on the assembled card and reaches
      // the server through the queue, in order, without blocking the input.
      // The server card replaces the local one when it disagrees (see
      // finishRaddleOutboxScope).
      if (offlineMove) {
        finish();
        if (submitValue != null) raddleRequests.markSubmitted(flightKey, submitValue);
        commitRaddleOfflineMove(offlineMove, form, input, row, wordIdx, { offline: navigator.onLine === false });
        return;
      }
      if (verdict === 'Wrong') {
        var live = raddleLiveElements(liveRaddleForm(form) || form, input, row);
        setRaddleRowChecking(live.row, false);
        markRaddleWrong(live.row, live.input);
      }
      attemptOnce(1);
    });
    return true;
  }

  // ── Лесенка без сети (docs/offline-play-plan.md, фаза 2) ─────────────────
  // The page keeps the pack of every reachable card state; a move made without
  // the network is queued (InterovesOutbox) and played on the assembled card.
  // The queue is sent in order once the network is back, then the server card
  // replaces the local one: the server stays authoritative.
  var raddleOfflinePacks = Object.create(null);
  var raddleOfflinePackLoading = Object.create(null);
  var raddleOutbox = window.InterovesOutbox
    ? window.InterovesOutbox.createOutbox({ storage: raddleSafeLocalStorage() || undefined })
    : null;
  var raddleOutboxFlushing = false;
  // An 'online' event during a flush must not wait for the next interval.
  var raddleOutboxFlushAgain = false;
  // A move the server could not take yet (5xx, timeout) is retried sooner
  // than the interval: 2, 4, 8, 16 s.
  var raddleOutboxRetryMs = 2000;

  function raddleSafeLocalStorage() {
    try {
      var storage = window.localStorage;
      storage.setItem('interoves:storage-probe', '1');
      storage.removeItem('interoves:storage-probe');
      return storage;
    } catch (e) {
      return null;
    }
  }

  function raddleTaskRootById(taskId) {
    return document.querySelector('.new-raddle-task[data-task-id="' + taskId + '"]');
  }

  function raddleDailyTimer() {
    var api = window.interovesDailySolveTimer;
    return api && api.current ? api.current : null;
  }

  // The daily timer may claim the offline stretch when the pack allows it.
  function allowRaddleOfflineTiming(pack) {
    var timer = raddleDailyTimer();
    if (timer && typeof timer.allowOfflineCredit === 'function') timer.allowOfflineCredit(!!pack.offline_timing);
  }

  // The timer's claim for the offline stretch must reach the server before a
  // queued move completes the game: completion freezes the time. The timer
  // learns that its lease went stale only after the network is back, so wait
  // until it is confirmed again (a few seconds at most).
  function waitForRaddleTimerClaim() {
    var timer = raddleDailyTimer();
    if (!timer || typeof timer.offlineClaimPending !== 'function') return Promise.resolve();
    var deadline = Date.now() + 10000;
    return new Promise(function (resolve) {
      (function check() {
        if (!timer.offlineClaimPending() || Date.now() >= deadline) {
          resolve();
          return;
        }
        window.setTimeout(check, 250);
      })();
    });
  }

  // The pack and the latest server card survive a reload without the network.
  var RADDLE_OFFLINE_STORE_PREFIX = 'interoves:raddle-offline:';
  var RADDLE_OFFLINE_STORE_LIMIT = 5;
  var raddleOfflineStore = raddleSafeLocalStorage();

  function loadRaddleOffline(taskId) {
    if (!raddleOfflineStore) return null;
    try {
      return JSON.parse(raddleOfflineStore.getItem(RADDLE_OFFLINE_STORE_PREFIX + taskId) || 'null');
    } catch (e) {
      return null;
    }
  }

  function saveRaddleOffline(taskId, patch) {
    if (!raddleOfflineStore) return;
    try {
      var stored = loadRaddleOffline(taskId) || {};
      Object.keys(patch).forEach(function (key) { stored[key] = patch[key]; });
      stored.at = Date.now();
      raddleOfflineStore.setItem(RADDLE_OFFLINE_STORE_PREFIX + taskId, JSON.stringify(stored));
      var keys = [];
      for (var i = 0; i < raddleOfflineStore.length; i++) {
        var key = raddleOfflineStore.key(i);
        if (key && key.indexOf(RADDLE_OFFLINE_STORE_PREFIX) === 0) keys.push(key);
      }
      if (keys.length > RADDLE_OFFLINE_STORE_LIMIT) {
        keys.map(function (key) {
          var at = 0;
          try { at = JSON.parse(raddleOfflineStore.getItem(key)).at || 0; } catch (e) {}
          return { key: key, at: at };
        }).sort(function (a, b) { return a.at - b.at; })
          .slice(0, keys.length - RADDLE_OFFLINE_STORE_LIMIT)
          .forEach(function (old) { raddleOfflineStore.removeItem(old.key); });
      }
    } catch (e) {
      reportRaddleOffline('storage_failed', { error: 'pack' }, true);
    }
  }

  // What went wrong with offline play, for games/gameplay/offline_telemetry.py.
  // Reports wait in localStorage while offline and leave in small batches.
  var RADDLE_TELEMETRY_KEY = 'interoves:offline-telemetry:v1';
  var raddleTelemetryMemory = [];
  var raddleTelemetryTimer = null;
  var raddleTelemetryOnce = Object.create(null);

  function readRaddleTelemetry() {
    if (!raddleOfflineStore) return raddleTelemetryMemory;
    try {
      return JSON.parse(raddleOfflineStore.getItem(RADDLE_TELEMETRY_KEY) || '[]');
    } catch (e) {
      return [];
    }
  }

  function writeRaddleTelemetry(list) {
    if (!raddleOfflineStore) {
      raddleTelemetryMemory = list;
      return;
    }
    try {
      if (list.length) raddleOfflineStore.setItem(RADDLE_TELEMETRY_KEY, JSON.stringify(list));
      else raddleOfflineStore.removeItem(RADDLE_TELEMETRY_KEY);
    } catch (e) {
      raddleTelemetryMemory = list;
    }
  }

  // once: report a kind at most once per page load.
  function reportRaddleOffline(kind, detail, once) {
    if (once) {
      if (raddleTelemetryOnce[kind]) return;
      raddleTelemetryOnce[kind] = true;
    }
    var list = readRaddleTelemetry();
    list.push({ kind: kind, detail: detail || {} });
    writeRaddleTelemetry(list.slice(-30));
    scheduleRaddleTelemetry();
  }

  function scheduleRaddleTelemetry() {
    if (raddleTelemetryTimer) return;
    raddleTelemetryTimer = window.setTimeout(sendRaddleTelemetry, 3000);
  }

  function sendRaddleTelemetry() {
    raddleTelemetryTimer = null;
    var list = readRaddleTelemetry();
    if (!list.length) return;
    var batch = list.slice(0, 20);
    fetch('/offline_telemetry/', {
      method: 'POST',
      headers: anonFetchHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ events: batch }),
      credentials: 'same-origin',
      keepalive: true,
    }).then(function (r) {
      if (!r.ok) return;
      writeRaddleTelemetry(readRaddleTelemetry().slice(batch.length));
      if (readRaddleTelemetry().length) scheduleRaddleTelemetry();
    }).catch(function () {});
  }

  // Keep this page and its static files for opening without the network
  // (static/js/offline_sw.js serves them only when the network fails).
  function rememberRaddlePageForOffline() {
    if (!('serviceWorker' in navigator) || !window.isSecureContext || !window.caches) return;
    var page = location.href.split('#')[0];
    var stage = 'register';
    navigator.serviceWorker.register('/offline-sw.js', { scope: '/' }).then(function () {
      stage = 'cache';
      return caches.open('interoves-offline-pages-v1');
    }).then(function (cache) {
      return cache.match(page).then(function (kept) { return kept || cache.add(page); });
    }).then(function () {
      return caches.open('interoves-offline-static-' + (PAGE.siteDeployVersion || '0'));
    }).then(function (cache) {
      var assets = performance.getEntriesByType('resource').map(function (entry) {
        return entry.name;
      }).filter(function (url) {
        return url.indexOf(location.origin + '/static/') === 0;
      });
      return Promise.all(assets.map(function (url) {
        return cache.match(url).then(function (hit) { return hit || cache.add(url); }).catch(function () {});
      }));
    }).catch(function (err) {
      // The message tells a refused response from a blocked storage.
      var error = err && err.name ? err.name + (err.message ? ': ' + err.message : '') : String(err);
      var env = raddleBrowserEnv();
      if (env) error += ' [' + env + ']';
      // A TypeError from fetching the page is a broken download (the player
      // left, the network blinked), not a refusal; the next visit retries.
      var interrupted = stage === 'cache' && err && err.name === 'TypeError'
        && !/writ|quota|space|storage/i.test(err.message || '');
      reportRaddleOffline(interrupted ? 'sw_interrupted' : 'sw_failed', { status: stage, error: error }, true);
    });
  }

  // In-app browsers often refuse service workers: mark them in failure reports.
  function raddleBrowserEnv() {
    var tags = [];
    var ua = navigator.userAgent || '';
    if (/; wv\)/.test(ua)) tags.push('wv');
    if (window.TelegramWebviewProxy || /Telegram/i.test(ua)) tags.push('tg');
    if (/\bVKAndroidApp|\bvk\.com/i.test(ua)) tags.push('vk');
    if (/Instagram|FBAN|FBAV/.test(ua)) tags.push('meta');
    if (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) tags.push('pwa');
    return tags.join(',');
  }

  // A page opened without the network shows the card it had when it was
  // cached: rebuild the progress from the latest server card and the queue.
  function restoreRaddleOfflineProgress(taskRoot) {
    var taskId = taskRoot.getAttribute('data-task-id');
    var stored = loadRaddleOffline(taskId);
    if (!stored || !stored.pack || !raddleOutbox) return;
    if (!raddlePackFits(stored.pack, taskRoot)) return;
    var pack = stored.pack;
    raddleOfflinePacks[taskId] = pack;
    window.setTimeout(function () { allowRaddleOfflineTiming(pack); }, 0);
    // No navigator.onLine gate: a failed network with onLine still true also
    // gets the kept (possibly first-visit) page from the service worker.
    var domState = raddleStateFromDom(taskRoot);
    var state = raddleOfflineBaseState(taskRoot, pack);
    if (stored.card) {
      var holder = document.createElement('template');
      holder.innerHTML = stored.card;
      var storedRoot = holder.content.querySelector('.new-raddle-task');
      if (storedRoot) state = mergeRaddleStates(state, raddleStateFromDom(storedRoot));
    }
    raddleOutbox.entries(taskId).forEach(function (entry) {
      var fields = {};
      entry.fields.forEach(function (pair) { fields[pair[0]] = pair[1]; });
      var index = Number(fields.word_index);
      if (fields.client_verdict !== 'Ok') return;
      if (window.OfflineRaddleRules.refuseWord(state, pack.rules, index, fields.word) !== null) return;
      state = window.OfflineRaddleRules.advance(state, pack.rules, index);
    });
    if (state.solved_indices.length <= domState.solved_indices.length
        && state.used_hints.length <= domState.used_hints.length) return;
    var html = window.OfflineRaddlePack.assembleCard(pack, state);
    if (!html) {
      reportRaddleOffline('restore_failed', {
        task_id: taskId, error: window.OfflineRaddlePack.lastFailure(), status: raddleOfflineStateSummary(pack, state),
      });
      return;
    }
    var map = {};
    map[taskId] = html;
    applyNewUiTaskHtml(map);
  }

  function raddlePackRequestBody(taskId) {
    var body = new FormData();
    body.set('game_id', PAGE.gameId);
    body.set('anon_key', anonKey || '');
    var context = gameplayContextForTask(taskId);
    if (context) body.set('gameplay_context', context);
    if (window.InterovesPageCsrf) window.InterovesPageCsrf.stampFormData(body);
    // A ladder opened by its share link before its daily number is public
    // is refused as not_published without the share token, as moves are.
    if (window.WordSaladPath && typeof window.WordSaladPath.stampOfferShare === 'function') {
      window.WordSaladPath.stampOfferShare(body);
    }
    return body;
  }

  function fetchRaddleOfflinePack(taskId, url) {
    return fetch(url, {
      method: 'POST',
      headers: anonFetchHeaders(),
      body: raddlePackRequestBody(taskId),
      credentials: 'same-origin',
    }).then(function (r) { return r.ok ? r.json() : null; });
  }

  // A pack belongs to one run: the official game and every replay share the
  // task revision, but a pack built for another run lacks this run's pieces.
  function raddlePackFits(pack, taskRoot) {
    return !!pack
      && pack.revision === taskRoot.getAttribute('data-raddle-storage-revision')
      && pack.run === taskRoot.getAttribute('data-offline-run');
  }

  function loadRaddleOfflinePack(taskRoot) {
    var url = taskRoot.getAttribute('data-offline-pack-url');
    var taskId = taskRoot.getAttribute('data-task-id');
    if (!url || !taskId || !raddleOutbox) return;
    var known = raddleOfflinePacks[taskId];
    if ((known && raddlePackFits(known, taskRoot)) || raddleOfflinePackLoading[taskId]) return;
    raddleOfflinePackLoading[taskId] = true;
    fetchRaddleOfflinePack(taskId, url)
      .then(function (data) {
        if (!data || (data.status !== 'ok' && data.status !== 'disabled')) {
          reportRaddleOffline('pack_failed', { task_id: taskId, status: (data && data.status) || 'http' }, true);
        }
        if (data && data.status === 'ok' && data.pack) {
          raddleOfflinePacks[taskId] = data.pack;
          // A card kept for another run or actor is not this page's progress.
          var kept = loadRaddleOffline(taskId);
          var patch = { pack: data.pack };
          if (kept && kept.card && !(kept.pack && kept.pack.run === data.pack.run)) patch.card = null;
          saveRaddleOffline(taskId, patch);
          allowRaddleOfflineTiming(data.pack);
          rememberRaddlePageForOffline();
        }
      })
      .catch(function () {})
      .then(function () { delete raddleOfflinePackLoading[taskId]; });
  }

  // Word and clue indices only, for failure reports: page state, pack base, tiers.
  function raddleOfflineStateSummary(pack, state) {
    var base = pack.state || {};
    return 's=' + state.solved_indices.join(',') + ' u=' + state.used_hints.join(',')
      + ' base=' + (base.solved_indices || []).join(',') + '/' + (base.used_hints || []).join(',')
      + ' t=' + JSON.stringify(pack.tiers || {});
  }

  // Solved words and used hints only grow within a run, so the union of two
  // snapshots of one run is the later of them.
  function mergeRaddleStates(a, b) {
    var union = function (x, y) {
      var seen = Object.create(null);
      (x || []).concat(y || []).forEach(function (i) { seen[i] = true; });
      return Object.keys(seen).map(Number).sort(function (p, q) { return p - q; });
    };
    return {
      solved_indices: union(a.solved_indices, b.solved_indices),
      used_hints: union(a.used_hints, b.used_hints),
    };
  }

  // The card's state, caught up with the pack's base: a page served from the
  // offline cache may show an older card than the one the pack was built from,
  // and the pack has pieces only for states reachable from its base.
  function raddleOfflineBaseState(taskRoot, pack) {
    return mergeRaddleStates(raddleStateFromDom(taskRoot), pack.state || {});
  }

  // Current ladder state as the card shows it.
  function raddleStateFromDom(taskRoot) {
    var solved = Object.create(null);
    taskRoot.querySelectorAll('.new-raddle-table .new-raddle-row--solved[data-word-index]').forEach(function (row) {
      if (!row.classList.contains('new-raddle-sticky-pin__row')) solved[row.getAttribute('data-word-index')] = true;
    });
    var used = [];
    taskRoot.querySelectorAll('.new-raddle-clues__list--used .new-raddle-clue[data-hint-index]').forEach(function (li) {
      used.push(Number(li.getAttribute('data-hint-index')));
    });
    var byNumber = function (a, b) { return a - b; };
    return {
      solved_indices: Object.keys(solved).map(Number).sort(byNumber),
      used_hints: used.sort(byNumber),
    };
  }

  // The queue entry and the response the server would give, or null when the
  // move cannot be played without the server.
  function prepareRaddleOfflineMove(form, wordIdx, word, verdict, clientEventId) {
    var taskId = form && form.getAttribute('data-task-id');
    var pack = taskId ? raddleOfflinePacks[taskId] : null;
    var taskRoot = taskId ? raddleTaskRootById(taskId) : null;
    if (!pack || !taskRoot || !raddleOutbox || !verdict || !window.OfflineRaddleRules) return null;
    if (!raddlePackFits(pack, taskRoot)) return null;
    var index = Number(wordIdx);
    var data = { status: 'ok', task_id: Number(taskId), raddle_correct: false, raddle_word_index: index };
    if (verdict === 'Ok') {
      var state = raddleOfflineBaseState(taskRoot, pack);
      if (window.OfflineRaddleRules.refuseWord(state, pack.rules, index, word) !== null) return null;
      var next = window.OfflineRaddleRules.advance(state, pack.rules, index);
      var html = window.OfflineRaddlePack.assembleCard(pack, next);
      if (!html) {
        reportRaddleOffline('assemble_failed', {
          task_id: taskId, word_index: index,
          error: window.OfflineRaddlePack.lastFailure(), status: raddleOfflineStateSummary(pack, state),
        });
        return null;
      }
      data.raddle_correct = true;
      data.update_task_html_new = {};
      data.update_task_html_new[taskId] = html;
    }
    var body = formPostBody(liveRaddleForm(form) || form);
    if (word != null) body.set('word', word);
    body.set('client_event_id', clientEventId);
    body.set('client_verdict', verdict);
    return {
      taskId: taskId,
      data: data,
      entry: {
        id: clientEventId,
        scope: taskId,
        url: formSubmitUrl(form),
        fields: window.InterovesOutbox.formFields(body),
        at: Date.now(),
      },
    };
  }

  // opts.offline: the move was made without the network (for telemetry).
  function commitRaddleOfflineMove(move, form, input, row, wordIdx, opts) {
    move.entry.offline = !!(opts && opts.offline);
    if (!raddleOutbox.add(move.entry)) {
      reportRaddleOffline('storage_failed', { error: 'outbox' }, true);
      showRaddleRequestError(liveRaddleForm(form) || form, input, { messageKey: 'network' });
      return;
    }
    var live = raddleLiveElements(liveRaddleForm(form) || form, input, row);
    applyRaddleAttemptResponse(liveRaddleForm(form) || form, live.input, live.row, move.data, wordIdx);
    syncRaddleOfflineNote(raddleTaskRootById(move.taskId));
    window.setTimeout(flushRaddleOutbox, 0);
  }

  // Moves normally leave the queue within a second; the note appears only
  // without the network or when a move has waited longer than that.
  var RADDLE_QUEUE_STUCK_MS = 10000;

  // A 403 to a queued move is almost always this page's CSRF token gone stale
  // (a login or logout elsewhere): no resend from this page can pass, a reload
  // can. The moves stay queued and the page stops sending until then.
  var offlineSendingPaused = false;
  // The last flush left moves unsent: only then is navigator.onLine === false
  // believed (for the note; sending never waits for the flag).
  var raddleOutboxSendFailing = false;
  function pauseOfflineSending(taskId) {
    if (offlineSendingPaused) return;
    offlineSendingPaused = true;
    reportRaddleOffline('queue_blocked', { task_id: taskId, status: 403 });
    syncAllRaddleOfflineNotes();
    if (!ordinaryOutbox) return;
    ordinaryOutbox.entries().forEach(function (entry) {
      var msg = document.querySelector(
        'form.new-attempt-form[data-task-id="' + entry.scope + '"][data-offline-spec] .new-attempt-msg'
      );
      if (msg) msg.textContent = T('Ответ сохранён на этом устройстве, но страница устарела. Обновите её, и он отправится.');
    });
  }

  function syncRaddleOfflineNote(taskRoot) {
    if (!taskRoot) return;
    var entries = raddleOutbox ? raddleOutbox.entries(taskRoot.getAttribute('data-task-id')) : [];
    var waiting = entries.length;
    var stuck = entries.some(function (entry) { return Date.now() - (entry.at || 0) > RADDLE_QUEUE_STUCK_MS; });
    var note = taskRoot.querySelector('.new-raddle-offline-note');
    var offline = navigator.onLine === false && raddleOutboxSendFailing;
    if (!waiting || (!offline && !stuck && !offlineSendingPaused)) {
      if (note) note.parentNode.removeChild(note);
      return;
    }
    if (!note) {
      note = document.createElement('p');
      note.className = 'new-raddle-task__mixed-script new-raddle-offline-note';
      note.setAttribute('role', 'status');
      var layout = taskRoot.querySelector('.new-raddle-layout');
      if (layout) layout.parentNode.insertBefore(note, layout);
    }
    note.textContent = offlineSendingPaused
      ? 'Сервер не принял ходы с этой страницы: она устарела. Ходы сохранены на этом '
        + 'устройстве — обновите страницу, и они отправятся (ждут: ' + waiting + ').'
      : 'Нет связи с сервером. Ходы сохранены на этом устройстве '
        + 'и отправятся сами, когда связь появится (ждут: ' + waiting + ').';
  }

  function sendQueuedRaddleMove(entry) {
    var body = new FormData();
    entry.fields.forEach(function (pair) { body.append(pair[0], pair[1]); });
    // The token from the queue may be older than this page's.
    if (window.InterovesPageCsrf) window.InterovesPageCsrf.stampFormData(body);
    return fetchWithTimeout(entry.url, {
      method: 'POST',
      headers: anonFetchHeaders(),
      body: body,
      credentials: 'same-origin',
    }, RADDLE_FETCH_TIMEOUT_MS).then(function (r) {
      // 409: the move belongs to another account or a stale game context.
      // The card may show it played: let the server's card settle it.
      if (r.status === 409) {
        return droppedMoveError(r).then(function (error) {
          reportRaddleOffline('queue_dropped', { task_id: entry.scope, status: 409, error: error });
          raddleOutcome(entry.scope).diverged = true;
          return 'drop';
        });
      }
      if (r.status === 403) {
        pauseOfflineSending(entry.scope);
        return 'retry';
      }
      if (r.status >= 500 || r.status === 429 || r.status === 408) return 'retry';
      // Any other refusal (404: the task is gone) cannot pass on a resend.
      if (!r.ok) {
        reportRaddleOffline('queue_dropped', { task_id: entry.scope, status: r.status });
        raddleOutcome(entry.scope).diverged = true;
        return 'drop';
      }
      return r.json().then(function (data) {
        flushAnalyticsEvents(data);
        noteRaddleQueuedResponse(entry, data);
        return 'sent';
      }, function () { return 'retry'; });
    }, function () { return 'retry'; });
  }

  // Per task, what the server answered to the queued moves of this flush.
  var raddleFlushOutcome = Object.create(null);
  function raddleOutcome(taskId) {
    return raddleFlushOutcome[taskId] || (raddleFlushOutcome[taskId] = {
      diverged: false, html: null, complete: false, offline: 0,
    });
  }

  // The server's reason for refusing a queued move, for the alert.
  function droppedMoveError(response) {
    return response.json().then(function (data) {
      return data && typeof data.error === 'string' ? data.error : null;
    }, function () { return null; });
  }

  function noteRaddleQueuedResponse(entry, data) {
    var outcome = raddleOutcome(entry.scope);
    if (entry.offline) outcome.offline += 1;
    var html = data && data.update_task_html_new ? data.update_task_html_new[entry.scope] : null;
    if (html) {
      outcome.html = html;
      outcome.complete = html.indexOf('data-raddle-result') !== -1;
      // Kept at once: a reload without the network rebuilds from this card
      // plus the moves still queued (restoreRaddleOfflineProgress).
      saveRaddleOffline(entry.scope, { card: html });
    }
    var verdict = null;
    entry.fields.forEach(function (pair) { if (pair[0] === 'client_verdict') verdict = pair[1]; });
    var status = data && data.status;
    var serverOk = !!(data && (data.raddle_correct === true
      || (status === 'duplicate' && data.raddle_duplicate_solved === true)));
    if ((status !== 'ok' && status !== 'duplicate') || (data && data.raddle_needs_sync)
        || (verdict && (verdict === 'Ok') !== serverOk)) {
      outcome.diverged = true;
    }
  }

  // The queue of taskId is empty: settle the card with the server's view.
  function finishRaddleOutboxScope(taskId) {
    var outcome = raddleFlushOutcome[taskId];
    delete raddleFlushOutcome[taskId];
    if (!outcome) return settleAssembledRaddleResult(taskId);
    if (outcome.offline) reportRaddleOffline('queue_synced', { task_id: taskId, count: outcome.offline });
    // The server disagreed with what the page played: its state wins.
    if (outcome.diverged) return refreshRaddleCardFromServer(taskId);
    if (!outcome.html) return settleAssembledRaddleResult(taskId);
    var taskRoot = raddleTaskRootById(taskId);
    // The local card matches the server; take the server's only when it adds
    // what the pack cannot know (the result with its time), or when the page
    // still shows a server card older than the queued moves.
    if (outcome.complete || !taskRoot || !taskRoot.hasAttribute('data-offline-assembled')) {
      var map = {};
      map[taskId] = outcome.html;
      applyNewUiTaskHtml(map);
    }
    return settleAssembledRaddleResult(taskId);
  }

  // The pack's result card has no solving time: only the server knows it.
  // When the queue is empty yet the page still shows that local card (the
  // finishing move was answered elsewhere: another tab, an earlier flush, a
  // reload), fetch the server's card once.
  var raddleResultSettling = Object.create(null);
  function settleAssembledRaddleResult(taskId) {
    var taskRoot = raddleTaskRootById(taskId);
    if (!taskRoot || !taskRoot.hasAttribute('data-offline-assembled')) return null;
    if (!taskRoot.querySelector('[data-raddle-result]')) return null;
    if (!taskRoot.getAttribute('data-offline-pack-url')) return null;
    if (raddleOutbox && raddleOutbox.size(taskId)) return null;
    if (raddleResultSettling[taskId]) return null;
    raddleResultSettling[taskId] = true;
    var done = function () { delete raddleResultSettling[taskId]; };
    return refreshRaddleCardFromServer(taskId).then(done, done);
  }

  function settleAllAssembledRaddleResults() {
    document.querySelectorAll('.new-raddle-task[data-offline-assembled]').forEach(function (taskRoot) {
      var taskId = taskRoot.getAttribute('data-task-id');
      if (taskId) settleAssembledRaddleResult(taskId);
    });
  }

  // After the queue is sent, the server's card replaces the local one.
  function refreshRaddleCardFromServer(taskId) {
    var taskRoot = raddleTaskRootById(taskId);
    var url = taskRoot ? taskRoot.getAttribute('data-offline-pack-url') : null;
    if (!url) {
      window.location.reload();
      return Promise.resolve();
    }
    return fetchRaddleOfflinePack(taskId, url).then(function (data) {
      if (!data || data.status !== 'ok' || !data.pack) {
        window.location.reload();
        return;
      }
      raddleOfflinePacks[taskId] = data.pack;
      saveRaddleOffline(taskId, { pack: data.pack, card: data.pack.card_html });
      var map = {};
      map[taskId] = data.pack.card_html;
      applyNewUiTaskHtml(map);
    });
  }

  function flushRaddleOutbox() {
    if (raddleOutboxFlushing) {
      raddleOutboxFlushAgain = true;
      return;
    }
    if (!raddleOutbox || offlineSendingPaused) return;
    var scopes = [];
    raddleOutbox.entries().forEach(function (entry) {
      if (scopes.indexOf(String(entry.scope)) === -1) scopes.push(String(entry.scope));
    });
    if (!scopes.length) {
      settleAllAssembledRaddleResults();
      return;
    }
    var oldest = Math.min.apply(null, raddleOutbox.entries().map(function (entry) { return entry.at || Date.now(); }));
    if (Date.now() - oldest > 24 * 3600 * 1000) {
      reportRaddleOffline('queue_stale', {
        age_h: Math.round((Date.now() - oldest) / 3600000),
        count: raddleOutbox.size(),
      }, true);
    }
    raddleOutboxFlushing = true;
    var left = 0;
    var chain = waitForRaddleTimerClaim();
    scopes.forEach(function (taskId) {
      chain = chain.then(function () {
        return window.InterovesOutbox.flush(raddleOutbox, taskId, sendQueuedRaddleMove);
      }).then(function (result) {
        left += result.left;
        syncRaddleOfflineNote(raddleTaskRootById(taskId));
        if (!result.left && raddleOutbox.size(taskId) === 0) return finishRaddleOutboxScope(taskId);
        return null;
      }).catch(function () {});
    });
    chain.then(function () {
      raddleOutboxFlushing = false;
      raddleOutboxSendFailing = !!left;
      if (left) syncAllRaddleOfflineNotes();
      if (raddleOutboxFlushAgain) {
        raddleOutboxFlushAgain = false;
        flushRaddleOutbox();
      } else if (left) {
        window.setTimeout(flushRaddleOutbox, raddleOutboxRetryMs);
        raddleOutboxRetryMs = Math.min(raddleOutboxRetryMs * 2, 16000);
      } else if (!left) {
        raddleOutboxRetryMs = 2000;
      }
    });
  }

  window.addEventListener('online', flushRaddleOutbox);
  function syncAllRaddleOfflineNotes() {
    document.querySelectorAll('.new-raddle-task').forEach(syncRaddleOfflineNote);
  }
  window.addEventListener('offline', syncAllRaddleOfflineNotes);
  window.setInterval(syncAllRaddleOfflineNotes, 5000);
  window.addEventListener('online', scheduleRaddleTelemetry);
  window.setTimeout(scheduleRaddleTelemetry, 5000);
  window.setInterval(flushRaddleOutbox, 20000);

  // Мгновенный вердикт (docs/offline-play-plan.md, фаза 1): слово проверяется
  // по data-offline-spec задания. 'Ok' / 'Wrong', или null, если проверки на
  // странице нет (правило выключено, не https, старая версия spec).
  function raddleClientVerdict(form, wordIdx, word) {
    if (!form || !window.OfflineVerify) return Promise.resolve(null);
    var root = document.querySelector(
      '.new-raddle-task[data-task-id="' + form.getAttribute('data-task-id') + '"]'
    );
    var raw = root ? root.getAttribute('data-offline-spec') : null;
    if (!raw) return Promise.resolve(null);
    try {
      return window.OfflineVerify.verifyWord(JSON.parse(raw), Number(wordIdx), word)
        .then(function (accepted) { return accepted ? 'Ok' : 'Wrong'; })
        .catch(function () { return null; });
    } catch (e) {
      return Promise.resolve(null);
    }
  }

  // Сетевая ошибка/таймаут: сообщение с явной кнопкой «Повторить» (то же слово
  // уже в поле, поле не очищаем). HTML 403 под «Ошибку сети» не маскируем.
  function showRaddleRequestError(form, input, failure) {
    form = liveRaddleForm(form) || form;
    if (!form || !form.id) return;
    var msg = document.querySelector('[data-msg-for="' + form.id + '"]');
    if (!msg) return;
    msg.style.display = 'block';
    if (failure && failure.messageKey === 'stale_session') {
      msg.textContent = T('Сессия устарела. Обновите страницу.');
      return;
    }
    msg.textContent = T('Ошибка сети. ');
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'new-raddle-retry-btn';
    btn.textContent = T('Повторить');
    btn.addEventListener('click', function () {
      var value = getRaddleInputLetters(input) || raddleInputValue(input);
      releaseRaddleSubmitLock(input);
      msg.textContent = '';
      msg.style.display = 'none';
      postRaddleAutoForm(form, input, value);
    });
    msg.appendChild(btn);
  }

  function raddleMaskedHooks() {
    return {
      onChange: function (input, letters) {
        if (!input || raddlePinSyncing || raddleRestoringDrafts) return;
        beginRaddleInputSession(input);
        if (input.getAttribute('data-raddle-pin-proxy') === '1') {
          raddleSession.setOwner('pin');
          var realPin = findRealRaddleInputFromPin(input);
          if (realPin) {
            preservePageScroll(function () {
              softSetRaddleLetters(realPin, letters);
            });
            clearRaddleWrong(realPin.closest('.new-raddle-row'));
            releaseRaddleSubmitLock(realPin);
            saveRaddleDraftLetters(realPin, letters);
          }
          return;
        }
        // Отражаем ввод в sticky-клоне, но сохраняем исходный DOM-фокус.
        // Перевод фокуса на новый input закрывает IME на части Android-устройств.
        syncRaddlePinFromRealInput(input, letters);
        saveRaddleDraftLetters(input, letters);
        if (input.getAttribute('data-raddle-auto') !== '1') return;
        var row = input.closest('.new-raddle-row');
        var fmt = input.getAttribute('data-raddle-format') || '';
        var target = (typeof RaddleMaskedInput !== 'undefined' && RaddleMaskedInput.slotCount)
          ? RaddleMaskedInput.slotCount(fmt) : 0;
        if (!target || letters.length !== target) {
          // Неполная длина: снимаем блокировку значения, чтобы дописанное слово ушло.
          clearRaddleWrong(row);
          releaseRaddleSubmitLock(input);
        }
      },
      onComplete: function (input, letters) {
        if (!input || raddlePinSyncing || raddleRestoringDrafts) return;
        beginRaddleInputSession(input);
        if (input.getAttribute('data-raddle-pin-proxy') === '1') {
          raddleSession.setOwner('pin');
          var realDone = findRealRaddleInputFromPin(input);
          if (realDone) {
            preservePageScroll(function () {
              softSetRaddleLetters(realDone, letters);
            });
            saveRaddleDraftLetters(realDone, letters);
            submitRaddleAuto(realDone, letters);
          }
          return;
        }
        syncRaddlePinFromRealInput(input, letters);
        saveRaddleDraftLetters(input, letters);
        if (input.getAttribute('data-raddle-auto') !== '1') return;
        submitRaddleAuto(input, letters);
      },
    };
  }

  var raddlePinSyncing = false;

  function getRaddleInputLetters(input) {
    if (!input) return '';
    if (typeof RaddleMaskedInput !== 'undefined' && RaddleMaskedInput.getLetters) {
      return RaddleMaskedInput.getLetters(input) || '';
    }
    return input.dataset.raddleLetters || '';
  }

  function softSetRaddleLetters(input, letters) {
    if (!input) return;
    raddlePinSyncing = true;
    try {
      if (typeof RaddleMaskedInput !== 'undefined' && RaddleMaskedInput.setLetters) {
        RaddleMaskedInput.setLetters(input, letters || '');
      } else {
        input.value = letters || '';
        input.dataset.raddleLetters = letters || '';
      }
    } finally {
      raddlePinSyncing = false;
    }
  }

  function syncRaddlePinFromRealInput(realInput, letters) {
    if (!realInput || realInput.getAttribute('data-raddle-pin-proxy') === '1') return false;
    var taskRoot = realInput.closest('.new-raddle-task');
    var pin = getRaddleStickyPin(taskRoot);
    if (pin && !pin.classList.contains('is-active')) pin = null;
    if (!pin) return false;
    var formId = realInput.getAttribute('form');
    if (!formId) return false;
    var proxy = pin.querySelector('input[data-raddle-pin-for="' + formId + '"]');
    if (!proxy) return false;
    var letterVal = letters != null ? letters : getRaddleInputLetters(realInput);
    softSetRaddleLetters(proxy, letterVal);
    return true;
  }

  function focusRaddlePlayableInput(taskRoot, realInput) {
    if (!realInput || !hasRaddleInputIntent(taskRoot)) return;
    updateRaddleStickyPinVisibility(taskRoot);
    var pin = getRaddleStickyPin(taskRoot);
    if (pin && !pin.classList.contains('is-active')) pin = null;
    if (pin) {
      var formId = realInput.getAttribute('form');
      var proxy = formId && pin.querySelector('input[data-raddle-pin-for="' + formId + '"]');
      if (proxy) {
        preservePageScroll(function () {
          softSetRaddleLetters(proxy, getRaddleInputLetters(realInput));
          focusPreventScroll(proxy);
        });
        return;
      }
    }
    // После server re-render старого input уже нет, поэтому фокус нужен заново.
    // Не даём браузеру утащить страницу к настоящему полю под шапкой.
    preservePageScroll(function () {
      focusPreventScroll(realInput);
    });
  }

  function bindRaddleMaskedInputs(root) {
    if (typeof RaddleMaskedInput === 'undefined' || !RaddleMaskedInput.bindAll) return;
    RaddleMaskedInput.bindAll(root || document, raddleMaskedHooks());
  }

  function submitRaddleAuto(input, val) {
    if (!input || input.getAttribute('data-raddle-busy') === '1') return;
    var row = input.closest('.new-raddle-row');
    if (row && !row.classList.contains('new-raddle-row--playable')) {
      // Устаревший DOM (bfcache / смена сессии): не шлём not-playable.
      releaseRaddleSubmitLock(input);
      return;
    }
    var formId = input.getAttribute('form');
    var form = formId ? document.getElementById(formId) : null;
    if (!form) return;
    var flightKey = raddleFlightKey(form, form.getAttribute('data-word-index'));
    // paste + input + complete в одном жесте: то же значение уходит один раз.
    if (raddleRequests.isDuplicateSubmit(flightKey, val)) return;
    if (raddleRequests.isInFlight(flightKey)) {
      raddleRequests.markSubmitted(flightKey, val);
      return;
    }
    postRaddleAutoForm(form, input, val);
  }

  document.addEventListener('submit', function (e) {
    var assistForm = e.target && e.target.closest ? e.target.closest('form.new-raddle-assist-form') : null;
    if (assistForm) {
      if (!assistForm.closest('.new-taskgrid') && !assistForm.closest('.new-proportions-sheet')) return;
      e.preventDefault();
      confirmHintForm(assistForm, function () {
        postRaddleAssistForm(assistForm);
      }, e.submitter);
      return;
    }
    var form = e.target && e.target.closest ? e.target.closest('form.new-attempt-form') : null;
    if (!form) return;
    if (!form.closest('.new-taskgrid') && !form.closest('.new-proportions-sheet')) return;
    e.preventDefault();
    // Авто-форма (не турнир): Enter/сабмит отправляет текущее значение без перерисовки на неверный.
    if (form.classList.contains('new-raddle-auto-form')) {
      var autoInput = document.querySelector('input[name="word"][form="' + form.id + '"]');
      if (autoInput) {
        var av = raddleInputValue(autoInput);
        // Явный Enter — намеренный повтор того же слова.
        if (av) { releaseRaddleSubmitLock(autoInput); submitRaddleAuto(autoInput, av); }
      }
      return;
    }
    if (form.classList.contains('new-replacements-line-form')) {
      if (form.getAttribute('data-repl-line-confirm') !== '1') {
        // Before the dialog: its preview shows the line that will be sent.
        if (!applyReplLineFieldBeforeSend(form)) return;
        var skipConfirm = false;
        try {
          skipConfirm = localStorage.getItem(REPL_LINE_CONFIRM_SKIP_KEY) === '1';
        } catch (err) {}
        if (skipConfirm) {
          form.setAttribute('data-repl-line-confirm', '1');
        } else {
          openReplLineConfirmModal(form);
          return;
        }
      }
      form.removeAttribute('data-repl-line-confirm');
      if (!prepareReplacementsJsonAnswers(form)) return;
    }
    if (form.classList.contains('new-raddle-line-form')) {
      if (!prepareRaddleLineForm(form)) return;
    }
    if (form.getAttribute('data-proportions-form') === '1') {
      var pmsg = form.querySelector('.new-attempt-msg');
      var row = form.querySelector('.new-proportions-answer-row');
      var leftSlot = row && row.querySelector('[data-side="left"]');
      var rightSlot = row && row.querySelector('[data-side="right"]');
      var left = proportionsChipLabel(leftSlot);
      var right = proportionsChipLabel(rightSlot);
      if (!left || !right) {
        if (pmsg) pmsg.textContent = 'Перетащите объекты в оба поля по бокам от «/».';
        return;
      }
      var hidden = form.querySelector('input.new-proportions-text-input');
      if (hidden) hidden.value = left + ' / ' + right;
    }
    if (form.getAttribute('data-html-forms-form') === '1') {
      var htmlFormText = ordinaryAttemptTextValue(form).trim();
      var htmlFormMsg = form.querySelector('.new-attempt-msg');
      if (!htmlFormText) {
        if (htmlFormMsg) htmlFormMsg.textContent = '';
        return;
      }
    }
    postForm(form);
  }, true);

  (function proportionsDragDrop() {
    var pool = document.getElementById('new-proportions-pool');
    if (!pool) return;

    var PROPORTIONS_LS = 'interoves_proportions_slots_v2_';
    var suppressProportionsPersist = false;

    function proportionsLayoutStorageKey() {
      var root = document.querySelector('.new-proportions-sheet[data-proportions-storage]');
      if (!root) return null;
      return root.getAttribute('data-proportions-storage') || null;
    }

    function readProportionsLayout() {
      var sk = proportionsLayoutStorageKey();
      if (!sk) return {};
      try {
        var raw = localStorage.getItem(PROPORTIONS_LS + sk);
        if (!raw) return {};
        var o = JSON.parse(raw);
        return o && typeof o === 'object' ? o : {};
      } catch (e) {
        return {};
      }
    }

    function writeProportionsLayout(layout) {
      var sk = proportionsLayoutStorageKey();
      if (!sk) return;
      try {
        localStorage.setItem(PROPORTIONS_LS + sk, JSON.stringify(layout || {}));
      } catch (e) {}
    }

    function collectProportionsLayout() {
      var out = {};
      document.querySelectorAll('form.new-attempt-form[data-proportions-form="1"]').forEach(function (form) {
        var tid = form.getAttribute('data-task-id');
        if (!tid) return;
        var row = form.querySelector('.new-proportions-answer-row');
        if (!row) return;
        var leftSlot = row.querySelector('[data-side="left"]');
        var rightSlot = row.querySelector('[data-side="right"]');
        var lc = leftSlot && leftSlot.querySelector('.new-proportions-chip');
        var rc = rightSlot && rightSlot.querySelector('.new-proportions-chip');
        out[tid] = {
          left: lc ? lc.getAttribute('data-chip-id') : null,
          right: rc ? rc.getAttribute('data-chip-id') : null,
        };
      });
      return out;
    }

    function persistProportionsLayout() {
      if (suppressProportionsPersist) return;
      var layout = collectProportionsLayout();
      var pruned = {};
      Object.keys(layout).forEach(function (tid) {
        if (document.querySelector('form.new-attempt-form[data-proportions-form="1"][data-task-id="' + tid + '"]')) {
          pruned[tid] = layout[tid];
        }
      });
      writeProportionsLayout(pruned);
    }

    function restoreProportionsLayout() {
      var layout = readProportionsLayout();
      if (!layout || !Object.keys(layout).length) return;
      suppressProportionsPersist = true;
      try {
        Object.keys(layout).forEach(function (tid) {
          var form = document.querySelector('form.new-attempt-form[data-proportions-form="1"][data-task-id="' + tid + '"]');
          if (!form) return;
          var row = form.querySelector('.new-proportions-answer-row');
          if (!row) return;
          var leftSlot = row.querySelector('[data-side="left"]');
          var rightSlot = row.querySelector('[data-side="right"]');
          var spec = layout[tid];
          if (!spec || typeof spec !== 'object') return;
          ['left', 'right'].forEach(function (side) {
            var id = spec[side];
            if (id === undefined || id === null || id === '') return;
            var slot = side === 'left' ? leftSlot : rightSlot;
            if (!slot) return;
            var chip = document.querySelector('.new-proportions-chip[data-chip-id="' + id + '"]');
            if (!chip) return;
            var prev = slot.querySelector('.new-proportions-chip');
            if (prev && prev !== chip) {
              pool.appendChild(prev);
              slot.classList.remove('new-proportions-slot--filled');
            }
            if (chip.parentElement && chip.parentElement.classList && chip.parentElement.classList.contains('new-proportions-slot')) {
              chip.parentElement.classList.remove('new-proportions-slot--filled');
            }
            slot.appendChild(chip);
            slot.classList.add('new-proportions-slot--filled');
          });
        });
      } finally {
        suppressProportionsPersist = false;
        persistProportionsLayout();
      }
    }

    var useTapPlace = false;
    try {
      useTapPlace = window.matchMedia && window.matchMedia('(pointer: coarse)').matches;
    } catch (err) {
      useTapPlace = false;
    }

    var pickedChip = null;
    function pickChip(chip) {
      if (pickedChip) pickedChip.classList.remove('new-proportions-chip--picked');
      pickedChip = chip || null;
      if (pickedChip) pickedChip.classList.add('new-proportions-chip--picked');
    }

    function moveChipToContainer(chip, container) {
      if (!chip || !container) return;
      var prevSlot = chip.parentElement;
      if (prevSlot && prevSlot.classList && prevSlot.classList.contains('new-proportions-slot')) {
        prevSlot.classList.remove('new-proportions-slot--filled');
      }
      container.appendChild(chip);
      if (container.classList && container.classList.contains('new-proportions-slot')) {
        container.classList.add('new-proportions-slot--filled');
      }
      if (pickedChip === chip && container !== pool) pickChip(null);
      refreshAllProportionsSubmits();
      persistProportionsLayout();
    }

    function clearSlotReturnChip(slot) {
      var chip = slot.querySelector('.new-proportions-chip');
      if (chip) moveChipToContainer(chip, pool);
    }

    function returnAllProportionsChipsToPool() {
      document.querySelectorAll('form.new-attempt-form[data-proportions-form="1"] .new-proportions-slot').forEach(function (slot) {
        clearSlotReturnChip(slot);
      });
      pickChip(null);
      refreshAllProportionsSubmits();
      persistProportionsLayout();
    }

    var returnAllBtn = document.querySelector('[data-proportions-return-all]');
    if (returnAllBtn) {
      returnAllBtn.addEventListener('click', function (e) {
        e.preventDefault();
        returnAllProportionsChipsToPool();
      });
    }

    if (useTapPlace) {
      document.querySelectorAll('.new-proportions-chip').forEach(function (c) {
        c.draggable = false;
      });
    }

    pool.addEventListener('dragover', function (e) {
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
    });
    pool.addEventListener('drop', function (e) {
      e.preventDefault();
      var id = e.dataTransfer.getData('text/plain');
      if (!id) return;
      var chip = document.querySelector('.new-proportions-chip[data-chip-id="' + id + '"]');
      if (!chip) return;
      moveChipToContainer(chip, pool);
    });

    document.querySelectorAll('.new-proportions-slot[data-proportions-drop="1"]').forEach(function (slot) {
      slot.addEventListener('dragover', function (e) {
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
      });
      slot.addEventListener('drop', function (e) {
        e.preventDefault();
        var id = e.dataTransfer.getData('text/plain');
        if (!id) return;
        var chip = document.querySelector('.new-proportions-chip[data-chip-id="' + id + '"]');
        if (!chip) return;
        clearSlotReturnChip(slot);
        moveChipToContainer(chip, slot);
      });
    });

    document.addEventListener('dragstart', function (e) {
      var chip = e.target.closest('.new-proportions-chip');
      if (!chip || chip.draggable === false) return;
      try {
        var cid = chip.getAttribute('data-chip-id') || '';
        e.dataTransfer.setData('text/plain', cid);
        e.dataTransfer.setData('application/x-interoves-chip-id', cid);
      } catch (err2) {
        e.dataTransfer.setData('text/plain', chip.getAttribute('data-chip-id') || '');
      }
      e.dataTransfer.effectAllowed = 'move';
    });

    document.addEventListener('dragend', function () {
      refreshAllProportionsSubmits();
    });

    if (useTapPlace) {
      pool.addEventListener('click', function (e) {
        var t = e.target;
        var chip = t.closest ? t.closest('.new-proportions-chip') : null;
        if (chip && pool.contains(chip)) {
          e.preventDefault();
          if (pickedChip === chip) pickChip(null);
          else pickChip(chip);
          return;
        }
        if (pickedChip) {
          e.preventDefault();
          moveChipToContainer(pickedChip, pool);
          pickChip(null);
        }
      });
      document.querySelectorAll('.new-proportions-slot[data-proportions-drop="1"]').forEach(function (slot) {
        slot.addEventListener('click', function (e) {
          var inner = e.target.closest && e.target.closest('.new-proportions-chip');
          if (inner) {
            e.preventDefault();
            if (pickedChip === inner) pickChip(null);
            else pickChip(inner);
            return;
          }
          if (!pickedChip) return;
          e.preventDefault();
          clearSlotReturnChip(slot);
          moveChipToContainer(pickedChip, slot);
          pickChip(null);
        });
      });
    }

    restoreProportionsLayout();
    refreshAllProportionsSubmits();
  })();

  function anchorForPop(pop) {
    if (!pop || !pop.id) return null;
    return document.querySelector('[popovertarget="' + pop.id + '"]');
  }
  var ordinaryWrongFeedbackByTask = {};
  var ordinaryAttemptFeedback = {
    Wrong: { text: T('Неверно.'), css: 'new-attempt-msg--wrong' },
    Partial: { text: T('Частично верно.'), css: 'new-attempt-msg--partial' },
    Pending: { text: T('Отправлено на проверку.'), css: 'new-attempt-msg--pending' },
    // Intermediate answer of the puzzlehunt checker; the server may send its own text.
    KeepGoing: { text: T('Продолжайте!'), css: 'new-attempt-msg--partial' },
  };
  // Мгновенный вердикт обычного задания (docs/offline-play-plan.md, фаза 3):
  // the answer form carries the task's client spec when a rule allows it.
  // Resolves to 'Ok' / 'Partial' / 'Wrong', or null without a usable spec.
  function ordinaryClientVerdict(form, text) {
    var raw = form && form.getAttribute('data-offline-spec');
    if (!raw || !window.OfflineVerify || !String(text || '').trim()) return Promise.resolve(null);
    var spec;
    try { spec = JSON.parse(raw); } catch (e) { return Promise.resolve(null); }
    return window.OfflineVerify.verify(spec, text).catch(function () { return null; });
  }
  // The server's answer still follows and replaces the card or this message.
  function showOrdinaryClientVerdict(msg, verdict) {
    if (!msg) return;
    var display = verdict === 'Ok' ? { text: T('Верно!'), css: '' } : ordinaryAttemptFeedback[verdict];
    if (!display) return;
    msg.classList.remove('new-attempt-msg--wrong', 'new-attempt-msg--partial', 'new-attempt-msg--pending');
    msg.textContent = display.text;
    if (display.css) msg.classList.add(display.css);
  }
  // Офлайн-ответы обычных заданий: with offline attempts on the form, an
  // answer given without the network is kept here and sent when it is back.
  var ORDINARY_OUTBOX_KEY = 'interoves:ordinary-outbox:v1';
  var ordinaryOutbox = window.InterovesOutbox
    ? window.InterovesOutbox.createOutbox({ key: ORDINARY_OUTBOX_KEY, storage: raddleSafeLocalStorage() || undefined })
    : null;
  var ordinaryOutboxFlushing = false;
  var ORDINARY_QUEUED_TEXT = {
    Ok: T('Верно! Ответ засчитается, когда появится связь.'),
    Partial: T('Частично верно. Ответ засчитается, когда появится связь.'),
    Wrong: T('Неверно. Ответ сохранён и отправится, когда появится связь.'),
    unknown: T('Ответ сохранён и проверится, когда появится связь.'),
  };

  function queueOrdinaryAnswer(form, body, verdict) {
    if (!ordinaryOutbox || !form || form.getAttribute('data-offline-attempts') !== '1') return false;
    var id = body.get('client_event_id');
    if (!id) return false;
    var added = ordinaryOutbox.add({
      id: id,
      scope: form.getAttribute('data-task-id'),
      url: formSubmitUrl(form),
      fields: window.InterovesOutbox.formFields(body),
      at: Date.now(),
      verdict: verdict,
    });
    if (!added) {
      reportRaddleOffline('storage_failed', { task_id: form.getAttribute('data-task-id') }, true);
      return false;
    }
    showQueuedOrdinaryAnswer(form, verdict, body.get('text'));
    return true;
  }

  function showQueuedOrdinaryAnswer(form, verdict, text) {
    var msg = form.querySelector('.new-attempt-msg');
    var field = form.querySelector('input[name="text"]:not([type="hidden"]), textarea[name="text"]');
    if (verdict === 'Ok' || verdict === 'Partial') {
      form.setAttribute('data-offline-answered', '1');
      if (field) {
        field.value = text || field.value;
        field.readOnly = true;
      }
      var button = form.querySelector('button[type=submit]');
      if (button) button.disabled = true;
    }
    if (!msg) return;
    msg.classList.remove('new-attempt-msg--wrong', 'new-attempt-msg--partial', 'new-attempt-msg--pending');
    msg.textContent = ORDINARY_QUEUED_TEXT[verdict] || ORDINARY_QUEUED_TEXT.unknown;
    if (verdict === 'Wrong') msg.classList.add('new-attempt-msg--wrong');
    if (verdict === 'Partial') msg.classList.add('new-attempt-msg--partial');
  }

  // A page opened again (from the offline copy too) shows its queued answers.
  function restoreQueuedOrdinaryAnswers() {
    if (!ordinaryOutbox) return;
    ordinaryOutbox.entries().forEach(function (entry) {
      var form = document.querySelector('form.new-attempt-form[data-task-id="' + entry.scope + '"][data-offline-spec]');
      if (!form || form.getAttribute('data-offline-answered') === '1') return;
      var text = '';
      entry.fields.forEach(function (pair) { if (pair[0] === 'text') text = pair[1]; });
      showQueuedOrdinaryAnswer(form, entry.verdict, text);
    });
  }

  // The page showed the answer as given; the server refused it, so the form
  // takes an answer again.
  function releaseDroppedOrdinaryAnswer(entry) {
    var form = document.querySelector('form.new-attempt-form[data-task-id="' + entry.scope + '"][data-offline-spec]');
    if (!form || form.getAttribute('data-offline-answered') !== '1') return;
    form.removeAttribute('data-offline-answered');
    var field = form.querySelector('input[name="text"]:not([type="hidden"]), textarea[name="text"]');
    if (field) field.readOnly = false;
    var button = form.querySelector('button[type=submit]');
    if (button) button.disabled = false;
    var msg = form.querySelector('.new-attempt-msg');
    if (msg) {
      msg.classList.remove('new-attempt-msg--partial', 'new-attempt-msg--pending');
      msg.classList.add('new-attempt-msg--wrong');
      msg.textContent = T('Сохранённый ответ не принят: аккаунт или игра изменились. Отправьте его ещё раз.');
    }
  }

  function sendQueuedOrdinaryAnswer(entry) {
    var body = new FormData();
    entry.fields.forEach(function (pair) { body.append(pair[0], pair[1]); });
    if (window.InterovesPageCsrf) window.InterovesPageCsrf.stampFormData(body);
    return fetchWithTimeout(entry.url, {
      method: 'POST',
      headers: anonFetchHeaders(),
      body: body,
      credentials: 'same-origin',
    }, RADDLE_FETCH_TIMEOUT_MS).then(function (r) {
      if (r.status >= 500 || r.status === 429 || r.status === 408) return 'retry';
      if (r.status === 403) {
        pauseOfflineSending(entry.scope);
        return 'retry';
      }
      if (!r.ok) {
        // 409: another account or a stale game context; it will never be taken.
        return droppedMoveError(r).then(function (error) {
          reportRaddleOffline('queue_dropped', { task_id: entry.scope, status: r.status, error: error });
          releaseDroppedOrdinaryAnswer(entry);
          return 'drop';
        });
      }
      return r.json().then(function (data) {
        flushAnalyticsEvents(data);
        if (data && data.update_task_html_new) applyNewUiTaskHtml(data.update_task_html_new);
        return 'sent';
      }, function () { return 'retry'; });
    }, function () { return 'retry'; });
  }

  function flushOrdinaryOutbox() {
    if (!ordinaryOutbox || ordinaryOutboxFlushing || offlineSendingPaused || !ordinaryOutbox.size()) return;
    ordinaryOutboxFlushing = true;
    window.InterovesOutbox.flush(ordinaryOutbox, null, sendQueuedOrdinaryAnswer).then(function (result) {
      ordinaryOutboxFlushing = false;
      if (result.sent) reportRaddleOffline('queue_synced', { count: result.sent });
      if (result.left) window.setTimeout(flushOrdinaryOutbox, 5000);
    });
  }

  window.addEventListener('online', flushOrdinaryOutbox);
  window.setInterval(flushOrdinaryOutbox, 20000);
  window.setTimeout(function () {
    restoreQueuedOrdinaryAnswers();
    flushOrdinaryOutbox();
    // Keep a page with offline answers for opening without the network.
    if (document.querySelector('form.new-attempt-form[data-offline-attempts="1"]')) {
      rememberRaddlePageForOffline();
    }
  }, 1000);

  function shouldShowOrdinaryAttemptFeedback(status) {
    return !!ordinaryAttemptFeedback[status];
  }
  // Криптик, как Лесенка: неверный ответ виден в строке под полем, список
  // попыток сам не открывается.
  function skipsAttemptsPopover(form) {
    return !!(form && form.getAttribute && form.getAttribute('data-skip-attempts-open') === '1');
  }
  function shouldShowOrdinaryAttemptFeedbackForForm(status, form) {
    if (form && form.getAttribute('data-html-forms-form') === '1') {
      return status === 'Wrong';
    }
    return shouldShowOrdinaryAttemptFeedback(status);
  }
  function ordinaryAttemptTextValue(form) {
    if (!form) return '';
    var field = form.querySelector('[name="text"]');
    return field ? String(field.value || '') : '';
  }
  function ordinaryAttemptFormKey(form) {
    if (!form) return '';
    var field = form.querySelector('[name="form_key"]');
    return field ? String(field.value || '') : '';
  }
  function clearOrdinaryWrongFeedback(taskId) {
    if (taskId === undefined || taskId === null || taskId === '') return;
    var stored = ordinaryWrongFeedbackByTask[String(taskId)];
    var storedMessage = stored && stored.message ? stored.message : '';
    delete ordinaryWrongFeedbackByTask[String(taskId)];
    document.querySelectorAll('form.new-attempt-form[data-task-id="' + taskId + '"]').forEach(function (form) {
      var msg = form.querySelector('.new-attempt-msg');
      if (!msg) return;
      msg.classList.remove(
        'new-attempt-msg--wrong',
        'new-attempt-msg--partial',
        'new-attempt-msg--pending'
      );
      Object.keys(ordinaryAttemptFeedback).forEach(function (status) {
        if (msg.textContent === ordinaryAttemptFeedback[status].text) msg.textContent = '';
      });
      if (storedMessage && msg.textContent === storedMessage) msg.textContent = '';
    });
  }
  function rememberOrdinaryWrongFeedback(taskId, answer, status, formKey, message) {
    if (taskId === undefined || taskId === null || taskId === '') return;
    ordinaryWrongFeedbackByTask[String(taskId)] = {
      answer: String(answer || ''),
      status: shouldShowOrdinaryAttemptFeedback(status) ? status : 'Wrong',
      formKey: String(formKey || ''),
      message: String(message || ''),
    };
  }
  function captureEditedOrdinaryAnswer(taskId) {
    if (taskId === undefined || taskId === null || taskId === '') return;
    var feedback = ordinaryWrongFeedbackByTask[String(taskId)];
    if (!feedback) return;
    var form = null;
    document.querySelectorAll('form.new-attempt-form[data-task-id="' + taskId + '"]').forEach(function (candidate) {
      if (form || isRaddleLineForm(candidate) || candidate.classList.contains('new-replacements-line-form')) return;
      if (!feedback.formKey || ordinaryAttemptFormKey(candidate) === feedback.formKey) form = candidate;
    });
    if (!form || isRaddleLineForm(form) || form.classList.contains('new-replacements-line-form')) return;
    var field = form.querySelector('input[name="text"]:not([type="hidden"]), textarea[name="text"]');
    if (field) feedback.answer = String(field.value || '');
  }
  function restoreOrdinaryWrongFeedback(taskId) {
    if (taskId === undefined || taskId === null || taskId === '') return;
    var feedback = ordinaryWrongFeedbackByTask[String(taskId)];
    if (!feedback) return;
    document.querySelectorAll('form.new-attempt-form[data-task-id="' + taskId + '"]').forEach(function (form) {
      if (isRaddleLineForm(form) || form.classList.contains('new-replacements-line-form')) return;
      if (feedback.formKey && ordinaryAttemptFormKey(form) !== feedback.formKey) return;
      var field = form.querySelector('[name="text"]');
      if (field && String(field.type || '').toLowerCase() !== 'hidden') {
        field.value = feedback.answer;
      }
      var msg = form.querySelector('.new-attempt-msg');
      if (msg) {
        var display = ordinaryAttemptFeedback[feedback.status] || ordinaryAttemptFeedback.Wrong;
        msg.classList.remove(
          'new-attempt-msg--wrong',
          'new-attempt-msg--partial',
          'new-attempt-msg--pending'
        );
        msg.textContent = feedback.message ? T(feedback.message) : display.text;
        msg.classList.add(display.css);
      }
    });
  }
  function openAttemptsPopoverForTask(taskId, attemptId) {
    if (taskId === undefined || taskId === null || taskId === '') return false;
    var pop = document.getElementById('prop-attempts-' + taskId);
    if (!pop || typeof pop.showPopover !== 'function') return false;
    try {
      if (!pop.matches(':popover-open')) pop.showPopover();
      if (typeof pop.__place === 'function') pop.__place(pop, anchorForPop(pop));
      var freshRow = attemptId === undefined || attemptId === null
        ? null
        : pop.querySelector('[data-attempt-id="' + attemptId + '"]');
      if (freshRow) {
        freshRow.classList.remove('new-attempts__row--just-submitted');
        // Restart the highlight even if a WebSocket render replaced the row.
        void freshRow.offsetWidth;
        freshRow.classList.add('new-attempts__row--just-submitted');
        setTimeout(function () {
          if (freshRow && freshRow.classList) {
            freshRow.classList.remove('new-attempts__row--just-submitted');
          }
        }, 4000);
      }
      // Attempts are ordered oldest to newest; make the just-submitted one visible.
      requestAnimationFrame(function () { pop.scrollTop = pop.scrollHeight; });
      return true;
    } catch (err) {
      return false;
    }
  }
  window.openAttemptsPopoverForTask = openAttemptsPopoverForTask;
  var ATTEMPTS_POPOVER_AFTER_RELOAD_KEY = 'interoves_attempts_popover_after_reload';
  function rememberAttemptsPopoverAfterReload(taskId, attemptId, answer, status) {
    if (taskId === undefined || taskId === null || taskId === '') return;
    try {
      sessionStorage.setItem(ATTEMPTS_POPOVER_AFTER_RELOAD_KEY, JSON.stringify({
        taskId: String(taskId),
        attemptId: attemptId,
        answer: String(answer || ''),
        status: status,
      }));
    }
    catch (err) {}
  }
  function initAttemptsPopovers(scope) {
    var root = scope || document;
    function place(pop, anchor) {
      if (!pop || !anchor) return;
      var pad = 8;
      var rect = anchor.getBoundingClientRect();
      var vw = window.innerWidth;
      var vh = window.innerHeight;
      var maxW = Math.min(384, vw - 2 * pad);
      var maxH = Math.min(Math.floor(vh * 0.58), 360);
      pop.style.position = 'fixed';
      pop.style.margin = '0';
      pop.style.inset = 'auto';
      pop.style.right = 'auto';
      pop.style.bottom = 'auto';
      pop.style.maxWidth = maxW + 'px';
      pop.style.maxHeight = maxH + 'px';
      var top = rect.bottom + pad;
      var left = rect.left;
      // Ставим позицию сразу (до первого кадра), чтобы окошко не мелькало в углу.
      pop.style.left = left + 'px';
      pop.style.top = top + 'px';
      function commit() {
        var w = pop.offsetWidth || 300;
        var h = pop.offsetHeight || 200;
        if (left + w > vw - pad) left = vw - w - pad;
        if (left < pad) left = pad;
        if (top + h > vh - pad) top = rect.top - h - pad;
        if (top < pad) top = pad;
        pop.style.left = left + 'px';
        pop.style.top = top + 'px';
      }
      requestAnimationFrame(function () {
        requestAnimationFrame(commit);
      });
    }
    root.querySelectorAll('.new-proportions-attempts-popover').forEach(function (pop) {
      if (pop.dataset.popoverPositioned === '1') return;
      pop.dataset.popoverPositioned = '1';
      pop.__place = place;
      pop.addEventListener('beforetoggle', function (e) {
        if (e.newState === 'open') {
          place(pop, anchorForPop(pop));
          // Attempts are chronological; manual opening should reveal the newest.
          requestAnimationFrame(function () { pop.scrollTop = pop.scrollHeight; });
        }
      });
    });
  }
  window.initAttemptsPopovers = initAttemptsPopovers;
  initAttemptsPopovers(document);
  (function openRememberedAttemptsPopover() {
    var remembered = null;
    try {
      var raw = sessionStorage.getItem(ATTEMPTS_POPOVER_AFTER_RELOAD_KEY) || '';
      sessionStorage.removeItem(ATTEMPTS_POPOVER_AFTER_RELOAD_KEY);
      if (raw) {
        try { remembered = JSON.parse(raw); }
        catch (parseErr) { remembered = { taskId: raw }; }
      }
    } catch (err) {}
    if (remembered && remembered.taskId) {
      rememberOrdinaryWrongFeedback(
        remembered.taskId,
        remembered.answer || '',
        remembered.status || 'Wrong'
      );
      restoreOrdinaryWrongFeedback(remembered.taskId);
      requestAnimationFrame(function () {
        openAttemptsPopoverForTask(remembered.taskId, remembered.attemptId);
      });
    }
  })();
  window.addEventListener('resize', function () {
    document.querySelectorAll('.new-proportions-attempts-popover').forEach(function (pop) {
      try {
        if (pop.matches(':popover-open') && typeof pop.__place === 'function') {
          pop.__place(pop, anchorForPop(pop));
        }
      } catch (err) {}
    });
  });

  function hintFormValue(form, name, fallback) {
    var input = form && form.querySelector('input[name="' + name + '"]');
    return input ? input.value : fallback;
  }

  function hintFormChoice(form) {
    return {
      label: form.getAttribute('data-hint-label') || '',
      penalty: hintFormValue(form, '__ui_hint_penalty', '0'),
      pointsWord: hintFormValue(form, '__ui_hint_points_word', ''),
      onConfirm: function () {
        if (form.classList.contains('new-raddle-assist-form')) {
          postRaddleAssistForm(form);
          return;
        }
        rememberHintDraft(form);
        postForm(form);
      },
    };
  }

  function confirmHintForm(form, onConfirm, trigger) {
    // 💡 with two hints to choose from: this form's and the one it names.
    var otherId = form && form.getAttribute('data-choice-form');
    var other = otherId ? document.getElementById(otherId) : null;
    if (other) {
      hintConfirm.open({
        title: T('Какую подсказку взять?'),
        choices: [hintFormChoice(form), hintFormChoice(other)],
        pointsLeft: form.getAttribute('data-hint-points-left'),
        pointsFor: form.getAttribute('data-hint-points-for'),
        trigger: trigger,
      });
      return;
    }
    var giveUp = form && form.hasAttribute('data-give-up');
    hintConfirm.open({
      penalty: hintFormValue(form, '__ui_hint_penalty', '0'),
      pointsWord: hintFormValue(form, '__ui_hint_points_word', ''),
      title: giveUp ? T('Сдаться?') : '',
      message: giveUp ? form.getAttribute('data-give-up') : '',
      yesLabel: giveUp ? T('Сдаться') : '',
      danger: giveUp,
      pointsLeft: form.getAttribute('data-hint-points-left'),
      pointsFor: form.getAttribute('data-hint-points-for'),
      trigger: trigger || (form && form.querySelector('button[type="submit"], input[type="submit"]')),
      onConfirm: onConfirm,
    });
  }

  document.addEventListener('submit', function (e) {
    var form = e.target && e.target.closest ? e.target.closest('form.new-hint-form') : null;
    // Обычные задания: форма внутри .new-taskcard; пропорции: подсказки в таблице .new-proportions-matrix без .new-taskcard.
    var inNewUi =
      form &&
      (form.closest('.new-taskcard') || form.closest('.new-proportions-matrix'));
    if (!form || !inNewUi) return;
    e.preventDefault();
    confirmHintForm(form, function () {
      rememberHintDraft(form);
      postForm(form);
    }, e.submitter);
  }, true);

  // A hint redraws the card while the answer field has lost focus to the hint
  // button and the confirm dialog: keep the unsent answer for the new card.
  var hintDrafts = {};
  function rememberHintDraft(form) {
    var tid = form.getAttribute('data-task-id') || '';
    var card = tid ? document.getElementById('new-task-' + tid) : null;
    var attemptForm = card ? card.querySelector('form.new-attempt-form') : null;
    var field = attemptForm ? attemptForm.querySelector(ORDINARY_TEXT_FIELD) : null;
    if (!field || !field.value) return;
    hintDrafts[tid] = {
      formKey: ordinaryAttemptFormKey(attemptForm),
      value: String(field.value),
      start: null,
      end: null,
    };
  }
  function takeHintDraft(tid) {
    var saved = hintDrafts[tid] || null;
    delete hintDrafts[tid];
    return saved;
  }

  // Замены: guesses are shared with teammates through /send_replacements_ui/.
  function postReplacementsUi(taskId, changes) {
    var params = new URLSearchParams();
    params.set('game_id', PAGE.gameId);
    if (anonKey) params.set('anon_key', anonKey);
    params.set('changes', JSON.stringify(changes || {}));
    if (window.InterovesPageCsrf) window.InterovesPageCsrf.stampParams(params);
    var headers = anonFetchHeaders({
      'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
    });
    var context = gameplayContextForTask(taskId);
    if (context) headers['X-Interoves-Gameplay-Context'] = context;
    return fetch('/send_replacements_ui/' + taskId + '/', {
      method: 'POST',
      headers: headers,
      body: params.toString(),
      credentials: 'same-origin',
    }).then(function (r) {
      // Overload and server errors are temporary: null makes the board retry.
      if (r.status >= 500 || r.status === 429) return null;
      return parseFetchJson(r);
    }).then(function (data) {
      if (data && data.context_mismatch) showGameplayContextMismatch(null, data.context_mismatch);
      else if (data && data.error === 'stale_replay') window.location.reload();
      else if (data && data.error === 'replay_required' && typeof window.revealReplayControl === 'function') {
        window.revealReplayControl();
      }
      return data;
    }).catch(function () { return null; });
  }
  function initReplacementsLinesStorage(root) {
    if (!window.ReplacementsBoard) return;
    window.ReplacementsBoard.init(root || document, {
      post: postReplacementsUi,
      parseLinePaste: parseReplLinePasteStrict,
      onRender: function (boardRoot) {
        // Before initReplacementsLinesUi restores unsent edits, mirroring
        // would mark them as stale; it mirrors once itself after restoring.
        if (boardRoot.getAttribute('data-repl-ui-bound') === '1') {
          syncReplDraftFieldsFromGuesses(boardRoot, false);
        }
      },
    });
  }
  window.applyReplacementsUiState = function (uiMap) {
    if (window.ReplacementsBoard) window.ReplacementsBoard.applyRemote(uiMap);
  };

  initReplacementsLinesStorage(document);
  initReplacementsLinesUi(document);

  function escapeHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function raddleClueChip(word, kind) {
    var cls = kind === 'next' ? 'new-raddle-clue-next' : 'new-raddle-clue-ref';
    return '<strong class="' + cls + '">' + escapeHtml(word) + '</strong>';
  }

  function raddleRenderClueTemplate(tpl, prevWord, nextWord) {
    return String(tpl || '').split(/(\s+)/).map(function (part) {
      var out = escapeHtml(part);
      var hasReplacement = false;
      if (prevWord && /_{4}/.test(part)) {
        out = out.replace(/_{4}/g, raddleClueChip(prevWord, 'prev'));
        hasReplacement = true;
      }
      if (nextWord && /(?:\.{3}|…)/.test(part)) {
        out = out.replace(/\.{3}|…/g, raddleClueChip(nextWord, 'next'));
        hasReplacement = true;
      }
      return hasReplacement
        ? '<span class="new-raddle-clue__nowrap">' + out + '</span>'
        : out;
    }).join('');
  }

  function raddleRenderTransitionClue(li, focusRefWord, focusRefRole) {
    // Неиспользованные: без спойлера по отгаданным словам.
    // Сосед сверху (prev) → во все ____ (жёлтый);
    // сосед снизу (next) → во все ... / «→» (зелёный).
    var tpl = String(li.getAttribute('data-blank-template') || '');
    var hasNextSlot = li.getAttribute('data-has-next-slot') === '1';
    var word = String(focusRefWord || '').trim();
    if (!word) return escapeHtml(tpl);
    if (focusRefRole === 'next') {
      if (hasNextSlot && /(?:\.{3}|…)/.test(tpl)) {
        return raddleRenderClueTemplate(tpl, '____', word);
      }
      tpl = tpl.replace(/\s+$/, '');
      if (tpl.endsWith('.')) tpl = tpl.slice(0, -1).replace(/\s+$/, '');
      return raddleRenderClueTemplate(tpl, '____', '') + ' → ' + raddleClueChip(word, 'next');
    }
    return raddleRenderClueTemplate(tpl, word, '...');
  }

  // Запрошенная ступенька может быть уже не playable: напарник её взял, или это
  // черновик середины. Берём ближайшую playable в ту сторону, куда шёл
  // пользователь — иначе фокус с низа Лесенки улетает на самый верх.
  function nearestRaddlePlayableRow(table, fromIndex, prefer) {
    var byIndex = Object.create(null);
    var indices = [];
    table.querySelectorAll('.new-raddle-row--playable[data-word-index]').forEach(function (row) {
      var raw = row.getAttribute('data-word-index');
      var idx = parseInt(raw, 10);
      if (isNaN(idx) || byIndex[idx]) return;
      byIndex[idx] = row;
      indices.push(idx);
    });
    var pick = RaddleCtl.pickNearestPlayable(indices, fromIndex, prefer);
    return pick === null ? null : (byIndex[pick] || null);
  }

  // The tutorial popups point at a pair without focusing its input. The
  // anchor follows, so a later focus on that pair is not taken for a steal.
  window.setRaddleFocusForTask = function (taskId, wordIndex) {
    var taskRoot = document.querySelector('.new-raddle-task[data-task-id="' + taskId + '"]');
    if (!taskRoot) return;
    raddleSession.moveAnchor(taskId, wordIndex);
    setRaddleFocus(taskRoot, wordIndex);
  };

  function setRaddleFocus(taskRoot, wordIndex, opts) {
    if (!taskRoot) return;
    var table = getRaddleLadderTable(taskRoot);
    if (!table) return;
    var rows = table.querySelectorAll('.new-raddle-row[data-word-index]');
    var focusRow = null;
    rows.forEach(function (row) {
      row.classList.remove(
        'new-raddle-row--focus', 'new-raddle-row--ref',
        'new-raddle-row--as-prev', 'new-raddle-row--as-next',
        'new-raddle-row--as-before', 'new-raddle-row--as-focus', 'new-raddle-row--as-after'
      );
      if (String(row.getAttribute('data-word-index')) === String(wordIndex)) {
        focusRow = row;
      }
    });
    if (!focusRow || !focusRow.classList.contains('new-raddle-row--playable')) {
      focusRow = nearestRaddlePlayableRow(
        table,
        (opts && opts.from !== undefined) ? opts.from : wordIndex,
        opts && opts.prefer
      );
      if (!focusRow) return;
      wordIndex = focusRow.getAttribute('data-word-index');
    }
    // ref-role=next — ступенька берётся снизу вверх. Направление нужно потом,
    // чтобы перерисовка не увела пару в другой конец Лесенки.
    raddleSession.noteDirection(
      focusRow.getAttribute('data-ref-role') === 'next' ? 'up' : 'down'
    );
    var dualNeighbors = focusRow.getAttribute('data-dual-neighbors') === '1';
    var focusIdx = parseInt(focusRow.getAttribute('data-word-index'), 10);
    if (dualNeighbors && !isNaN(focusIdx)) {
      rows.forEach(function (row) {
        var idx = parseInt(row.getAttribute('data-word-index'), 10);
        if (idx === focusIdx - 1) row.classList.add('new-raddle-row--as-before');
        else if (idx === focusIdx) {
          row.classList.add('new-raddle-row--as-focus', 'new-raddle-row--focus');
        } else if (idx === focusIdx + 1) row.classList.add('new-raddle-row--as-after');
      });
    } else {
      focusRow.classList.add('new-raddle-row--focus');
      var refIdx = focusRow.getAttribute('data-ref-word-index');
      var refRole = focusRow.getAttribute('data-ref-role') || 'prev';
      var focusPairRole = focusRow.getAttribute('data-focus-pair-role') || '';
      var refPairRole = focusRow.getAttribute('data-ref-pair-role') || '';
      if (focusPairRole) focusRow.classList.add('new-raddle-row--as-' + focusPairRole);
      if (refIdx !== null && refIdx !== '') {
        var refRow = table.querySelector('.new-raddle-row[data-word-index="' + refIdx + '"]');
        if (refRow) {
          refRow.classList.add('new-raddle-row--ref');
          if (refPairRole) refRow.classList.add('new-raddle-row--as-' + refPairRole);
        }
      }
      var refWord = focusRow.getAttribute('data-ref-word') || '';
      taskRoot.querySelectorAll('[data-raddle-unused-clues] .new-raddle-clue').forEach(function (li) {
        var textEl = li.querySelector('.new-raddle-clue__text');
        if (textEl) textEl.innerHTML = raddleRenderTransitionClue(li, refWord, refRole);
      });
    }
    // Синяя подсветка «правильной» подсказки — только после взятия 💡 (иначе спойлер)
    var clueIdx = focusRow.getAttribute('data-clue-hint-index');
    var revealed = clueIdx && taskRoot.querySelector(
      '.new-raddle-clue--revealed[data-hint-index="' + clueIdx + '"]'
    );
    // 💡💡 после первой подсказки — значит tip уже взят
    var tipTaken = !!focusRow.querySelector('.new-raddle-assist-btn--answer');
    if (tipTaken || revealed) {
      // revealClue и есть доказательство пользовательского действия: флаг ставят
      // только ветки «нажали 💡». Через raddleEffectSource это не проверить —
      // ответ подсказки приходит асинхронно, источник там уже сброшен.
      highlightRaddleClue(taskRoot, clueIdx, !!(opts && opts.revealClue));
    } else {
      highlightRaddleClue(taskRoot, '');
    }
    updateRaddleStickyPin(taskRoot, opts);
  }

  function getRaddleLadderTable(taskRoot) {
    if (!taskRoot) return null;
    return taskRoot.querySelector('.new-raddle-ladder .new-raddle-table');
  }

  function raddleIsMobileLayout() {
    try {
      if (window.interovesUi && typeof window.interovesUi.isMobileLayout === 'function') {
        return window.interovesUi.isMobileLayout();
      }
      return window.matchMedia('(max-width: 919px)').matches;
    } catch (e) {
      return false;
    }
  }

  // Сколько сверху занято шапкой — в координатах visualViewport.
  //
  // Константу `--new-ui-scroll-margin-top` брать нельзя: `.new-nav` — sticky в
  // layout viewport, и когда клавиатура «панит» страницу, шапка уезжает выше
  // видимой области. Резервируя под неё 3.5rem, пин повисает в воздухе: сверху
  // пустая полоса, а меню там уже нет. Ноль здесь значит «шапки не видно, пин
  // может встать в самый верх экрана».
  function raddleNavOffsetPx() {
    var vv = window.visualViewport;
    var offset = vv ? Math.max(0, vv.offsetTop || 0) : 0;
    var nav = document.querySelector('.new-nav');
    if (nav && typeof nav.getBoundingClientRect === 'function') {
      var rect = nav.getBoundingClientRect();
      if (rect.height > 0) {
        var visible = RaddleCtl.visibleNavOffset(rect.bottom, offset);
        if (visible !== null) return visible;
      }
    }
    var raw = getComputedStyle(document.documentElement)
      .getPropertyValue('--new-ui-scroll-margin-top')
      .trim();
    var px = parseFloat(raw);
    return isNaN(px) ? 56 : px;
  }

  function getRaddleStickySourceRows(taskRoot) {
    var table = getRaddleLadderTable(taskRoot);
    if (!table) return [];
    var out = [];
    table.querySelectorAll('.new-raddle-row').forEach(function (row) {
      if (
        row.classList.contains('new-raddle-row--as-before') ||
        row.classList.contains('new-raddle-row--as-prev') ||
        row.classList.contains('new-raddle-row--as-focus') ||
        row.classList.contains('new-raddle-row--as-next') ||
        row.classList.contains('new-raddle-row--as-after') ||
        row.classList.contains('new-raddle-row--ref') ||
        row.classList.contains('new-raddle-row--focus')
      ) {
        out.push(row);
      }
    });
    return out;
  }

  function restoreRaddleAnchorHighlight(taskRoot, anchor) {
    if (!taskRoot || !anchor) return;
    var row = taskRoot.querySelector(
      '.new-raddle-ladder .new-raddle-row[data-word-index="' + anchor.wordIndex + '"]'
    );
    if (!row || !row.classList.contains('new-raddle-row--playable')) return;
    var focusRow = taskRoot.querySelector('.new-raddle-ladder .new-raddle-row--focus');
    if (focusRow && String(focusRow.getAttribute('data-word-index')) === String(anchor.wordIndex)) {
      return;
    }
    setRaddleFocus(taskRoot, anchor.wordIndex);
  }

  function raddleFocusMoveOpts(input, row, taskRoot) {
    var down = raddleSession.recentPointerDown(700);
    return {
      pointerDownTarget: down && down.target,
      focusInput: input,
      focusRow: row,
      keyboardClosedRecently: raddleSession.keyboardClosedRecently(700),
      // Either the close is already recorded, or Back is stealing focus before
      // visualViewport has reported it (close-detection context still open).
      dismissSessionActive: raddleSession.dismissSessionActive() || !!(
        raddleKeyboardCloseIntent &&
        typeof raddleKeyboardCloseIntent.isActive === 'function' &&
        raddleKeyboardCloseIntent.isActive()
      ),
      anchor: raddleSession.anchor,
      taskId: taskRoot ? String(taskRoot.getAttribute('data-task-id') || '') : '',
      wordIndex: row ? row.getAttribute('data-word-index') : '',
    };
  }

  function shouldKeepRaddleAnchor(input, row, taskRoot) {
    var Dismiss = window.RaddleKeyboardDismiss;
    if (!Dismiss || !Dismiss.shouldBlockFocusMove) return false;
    return Dismiss.shouldBlockFocusMove(raddleFocusMoveOpts(input, row, taskRoot));
  }

  // Back / «свернуть клавиатуру»: сессия ввода закрывается, пара остаётся той
  // же. Ни focus(), ни scroll здесь недопустимы — только снять чужой фокус,
  // который браузер успел украсть на слово выше.
  function onRaddleKeyboardClosed() {
    var anchor = raddleSession.anchor;
    raddleSession.noteKeyboardClosed();
    if (!anchor) return;
    var taskRoot = document.querySelector(
      '.new-raddle-task[data-task-id="' + anchor.taskId + '"]'
    );
    if (!taskRoot) return;
    var active = document.activeElement;
    var stolen = !!(
      active && active.classList &&
      active.classList.contains('new-raddle-input') &&
      window.RaddleKeyboardDismiss &&
      window.RaddleKeyboardDismiss.isStolenFocus({
        anchor: anchor,
        taskId: String(taskRoot.getAttribute('data-task-id') || ''),
        wordIndex: (function () {
          var row = active.closest ? active.closest('.new-raddle-row[data-word-index]') : null;
          return row ? row.getAttribute('data-word-index') : '';
        })(),
      })
    );
    if (stolen && typeof active.blur === 'function') {
      try { active.blur(); } catch (e) {}
    }
    restoreRaddleAnchorHighlight(taskRoot, anchor);
    updateRaddleStickyPinVisibility(taskRoot);
  }

  // Keep the fixed clone outside overflow/scrolling task-card ancestors.
  // Safari can clip a position:fixed descendant of .new-taskcard__text even
  // when its overflow is changed to visible at the mobile breakpoint.
  function getRaddleStickyPin(taskRoot) {
    if (!taskRoot) return null;
    var taskId = String(taskRoot.getAttribute('data-task-id') || '');
    if (!taskId) return null;
    var pins = document.querySelectorAll('.new-raddle-sticky-pin[data-raddle-pin-task-id]');
    for (var i = 0; i < pins.length; i++) {
      if (String(pins[i].getAttribute('data-raddle-pin-task-id') || '') === taskId) {
        return pins[i];
      }
    }
    return null;
  }

  function ensureRaddleStickyPin(taskRoot) {
    var pin = getRaddleStickyPin(taskRoot);
    if (pin) return pin;
    pin = document.createElement('div');
    pin.className = 'new-raddle-sticky-pin';
    pin.setAttribute('data-raddle-pin-task-id', String(taskRoot.getAttribute('data-task-id') || ''));
    pin.setAttribute('hidden', '');
    pin.setAttribute('aria-hidden', 'true');
    // Без класса new-raddle-table — иначе querySelector путает пин с настоящей Лесенкой.
    pin.innerHTML = '<table class="new-raddle-sticky-pin__table" role="presentation"><colgroup><col class="new-raddle-col--word"><col class="new-raddle-col--check"></colgroup><tbody></tbody></table>';
    // Do not append inside .new-taskcard__text: iOS Safari may clip fixed
    // descendants of an overflow container. Body also gives the pin a stable
    // containing block when the task card is re-rendered.
    document.body.appendChild(pin);
    return pin;
  }

  function findRealRaddleInputFromPin(pinInput) {
    var formId = pinInput && pinInput.getAttribute('data-raddle-pin-for');
    if (!formId) return null;
    return document.querySelector('input.new-raddle-input[name="word"][form="' + formId + '"]');
  }

  function buildRaddleStickyPinRow(sourceRow) {
    var tr = sourceRow.cloneNode(true);
    tr.classList.add('new-raddle-sticky-pin__row');
    tr.classList.remove('new-raddle-row--playable');
    // Иначе клон унаследует «содержимое скрыто» от исходной строки.
    tr.classList.remove('is-raddle-pin-source');
    tr.setAttribute('data-raddle-pin-row', '1');
    tr.querySelectorAll('[id]').forEach(function (el) { el.removeAttribute('id'); });
    // Строка сообщения остаётся: её содержимое зеркалит bindRaddlePinMessages.
    // data-msg-for снимаем — по нему ищут настоящее сообщение.
    tr.querySelectorAll('.new-raddle-word-msg').forEach(function (el) {
      el.removeAttribute('data-msg-for');
    });

    tr.querySelectorAll('form').forEach(function (form) {
      if (form.classList.contains('new-raddle-assist-form')) {
        var realBtn = form.querySelector('button[type="submit"]');
        if (!realBtn) { form.remove(); return; }
        var proxy = realBtn.cloneNode(true);
        proxy.removeAttribute('id');
        proxy.setAttribute('type', 'button');
        proxy.setAttribute('tabindex', '-1');
        proxy.addEventListener('click', function (e) {
          e.preventDefault();
          e.stopPropagation();
          var liveBtn = sourceRow.querySelector('form.new-raddle-assist-form button[type="submit"]');
          if (liveBtn) liveBtn.click();
        });
        form.parentNode.replaceChild(proxy, form);
        return;
      }
      form.remove();
    });

    var realInput = sourceRow.querySelector('input.new-raddle-input');
    var pinInput = tr.querySelector('input.new-raddle-input');
    if (pinInput && realInput) {
      pinInput.removeAttribute('id');
      pinInput.removeAttribute('form');
      pinInput.removeAttribute('data-raddle-auto');
      pinInput.removeAttribute('data-raddle-focus-input');
      pinInput.removeAttribute('data-raddle-mask-bound');
      pinInput.setAttribute('name', 'word');
      pinInput.setAttribute('data-raddle-pin-proxy', '1');
      pinInput.setAttribute('tabindex', '-1');
      pinInput.setAttribute('data-raddle-pin-for', realInput.getAttribute('form') || '');
      pinInput.value = realInput.value || '';
      if (realInput.dataset.raddleLetters) {
        pinInput.dataset.raddleLetters = realInput.dataset.raddleLetters;
      }
    }

    tr.addEventListener('click', function (e) {
      if (e.target && e.target.closest && e.target.closest('button, input, a')) return;
      var input = tr.querySelector('input.new-raddle-input');
      if (input) focusPreventScroll(input);
    });
    return tr;
  }

  // Пока пин показывает пару, содержимое исходных строк скрыто: иначе при
  // keyboard pan (пара вернулась в остаток экрана прямо под пином) одна и та же
  // ступенька видна дважды, и непонятно, в какое поле печатать. visibility, а не
  // display — высота строк и рамки таблицы остаются, скролл не дёргается.
  function markRaddlePinnedSourceRows(taskRoot, rows) {
    if (!taskRoot) return;
    var keep = rows || [];
    var active = document.activeElement;
    // Строку со сфокусированным полем скрывать нельзя: браузер снимет фокус, а
    // вернуть его в visibility:hidden элемент потом уже не получится.
    var activeRow = active && active.closest && taskRoot.contains(active)
      ? active.closest('.new-raddle-row')
      : null;
    taskRoot.querySelectorAll('.new-raddle-row.is-raddle-pin-source').forEach(function (row) {
      if (keep.indexOf(row) === -1 || row === activeRow) {
        row.classList.remove('is-raddle-pin-source');
      }
    });
    keep.forEach(function (row) {
      if (row !== activeRow) row.classList.add('is-raddle-pin-source');
    });
  }

  function hideRaddleStickyPin(pin, taskRoot) {
    if (!pin) return;
    pin.classList.remove('is-active');
    pin.setAttribute('hidden', '');
    pin.setAttribute('aria-hidden', 'true');
    markRaddlePinnedSourceRows(taskRoot, []);
  }

  // Только запись: замеры делает updateRaddleStickyPinVisibility заранее, чтобы
  // на каждом scroll не чередовать чтение раскладки с записью стилей.
  function positionRaddleStickyPin(pin, geo) {
    if (!pin || !geo) return;
    pin.style.left = Math.max(0, geo.tableLeft) + 'px';
    pin.style.width = Math.max(0, geo.tableWidth) + 'px';
    // CSS держит top: 0; всю вертикаль считаем здесь. position: fixed отсчитывается
    // от layout viewport, поэтому нужен сдвиг на offsetTop (иначе при открытой
    // клавиатуре пин уезжает выше экрана) плюс реальная видимая часть шапки —
    // так пин всегда стоит максимально высоко, но не залезает под меню. У конца
    // задания его выталкивает вверх, как position: sticky.
    var top = RaddleCtl.stickyPinTop({
      viewportOffsetTop: geo.viewportOffsetTop,
      navTop: geo.navTop,
      pinH: geo.pinH,
      taskBottom: geo.taskBottom,
    });
    pin.style.transform = top ? 'translateY(' + top + 'px)' : '';
  }

  // Сообщение под словом («Ошибка сети. Повторить», повтор неверного слова,
  // «Сессия устарела») пишется в настоящую строку, а она под пином скрыта.
  // Пин показывает копию, кнопки копии жмут настоящие. Заодно строка пина той
  // же высоты, что настоящая, и пин закрывает пару целиком.
  function mirrorRaddlePinMessage(pinMsg, realMsg) {
    pinMsg.style.display = realMsg.style.display;
    pinMsg.textContent = '';
    Array.prototype.forEach.call(realMsg.childNodes, function (node) {
      pinMsg.appendChild(node.cloneNode(true));
    });
    pinMsg.querySelectorAll('[id]').forEach(function (el) { el.removeAttribute('id'); });
    pinMsg.querySelectorAll('button').forEach(function (btn, i) {
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        var live = realMsg.querySelectorAll('button')[i];
        if (live) live.click();
      });
    });
  }

  function bindRaddlePinMessages(pin, rows) {
    if (pin._raddleMsgObserver) {
      pin._raddleMsgObserver.disconnect();
      pin._raddleMsgObserver = null;
    }
    var pairs = [];
    rows.forEach(function (row) {
      var realMsg = row.querySelector('.new-raddle-word-msg');
      var pinMsg = pin.querySelector(
        '.new-raddle-sticky-pin__row[data-word-index="' + row.getAttribute('data-word-index') +
        '"] .new-raddle-word-msg'
      );
      if (!realMsg || !pinMsg) return;
      mirrorRaddlePinMessage(pinMsg, realMsg);
      pairs.push([pinMsg, realMsg]);
    });
    if (!pairs.length || typeof MutationObserver !== 'function') return;
    var observer = new MutationObserver(function () {
      pairs.forEach(function (pair) { mirrorRaddlePinMessage(pair[0], pair[1]); });
    });
    pairs.forEach(function (pair) {
      observer.observe(pair[1], {
        childList: true, characterData: true, subtree: true,
        attributes: true, attributeFilter: ['style'],
      });
    });
    pin._raddleMsgObserver = observer;
  }

  function syncRaddleStickyPinInputsFromReal(taskRoot, pin) {
    if (!pin) return;
    pin.querySelectorAll('input[data-raddle-pin-proxy="1"]').forEach(function (proxy) {
      var real = findRealRaddleInputFromPin(proxy);
      if (!real) return;
      softSetRaddleLetters(proxy, getRaddleInputLetters(real));
    });
  }

  // Пока пин виден, настоящее поле только зеркалит значение: фокус, каретка и
  // IME живут в прокси. Направление перехода решает RaddleState.decideInputTarget.
  function transferRaddleFocusForStickyPin(taskRoot, pin, becomingActive) {
    // Фокус возвращается в настоящее поле — сначала показать его содержимое:
    // сфокусировать visibility:hidden элемент нельзя.
    if (!becomingActive) markRaddlePinnedSourceRows(taskRoot, []);
    var active = document.activeElement;
    if (!active || !active.getAttribute) return;
    var focusInPin = active.getAttribute('data-raddle-pin-proxy') === '1' && pin.contains(active);
    var sessionActive = hasRaddleInputIntent(taskRoot);
    if (becomingActive) {
      if (focusInPin) { raddleSession.setOwner('pin'); return; }
      if (!taskRoot.contains(active)) return;
      if (!active.classList || !active.classList.contains('new-raddle-input')) return;
      if (active.closest('.new-raddle-sticky-pin')) return;
      var formId = active.getAttribute('form');
      if (!formId) return;
      var proxy = pin.querySelector('input[data-raddle-pin-for="' + formId + '"]');
      if (!proxy) return;
      if (RaddleCtl.decideInputTarget({
        pinVisible: true, sessionActive: sessionActive, focusInPin: false,
      }) !== 'pin') return;
      preservePageScroll(function () {
        softSetRaddleLetters(proxy, getRaddleInputLetters(active));
        if (document.activeElement !== proxy) focusPreventScroll(proxy);
      });
      raddleSession.setOwner('pin');
      return;
    }
    if (!focusInPin) return;
    var real = findRealRaddleInputFromPin(active);
    if (!real) return;
    var target = RaddleCtl.decideInputTarget({
      pinVisible: false,
      sessionActive: sessionActive,
      focusInPin: true,
      realVisible: raddleInputVisuallyOnScreen(real),
    });
    preservePageScroll(function () {
      softSetRaddleLetters(real, getRaddleInputLetters(active));
      if (target === 'real') {
        focusPreventScroll(real);
        raddleSession.setOwner('real');
      } else if (target === 'blur' && typeof active.blur === 'function') {
        active.blur();
      }
    });
  }

  function raddleInputVisuallyOnScreen(input) {
    if (!input || typeof input.getBoundingClientRect !== 'function') return false;
    var rect = input.getBoundingClientRect();
    var navTop = raddleNavOffsetPx();
    var vv = window.visualViewport;
    var offset = vv ? (vv.offsetTop || 0) : 0;
    var vh = vv && typeof vv.height === 'number' ? vv.height : window.innerHeight;
    var top = rect.top - offset;
    var bottom = rect.bottom - offset;
    return bottom > navTop + 8 && top < vh - 8;
  }

  // Пин «владеет вводом», только если это подтверждённая сессия ввода. Native
  // focus доказательством не является: Android сохраняет его после Back.
  function raddlePinOwnsInput(taskRoot, pin) {
    if (!pin || !raddleSession.ownsPin()) return false;
    return hasRaddleInputIntent(taskRoot);
  }

  function updateRaddleStickyPinVisibility(taskRoot) {
    var pin = getRaddleStickyPin(taskRoot);
    if (!pin) return;
    if (document.body && document.body.classList.contains('is-daily-solve-paused')) {
      // The pin lives under <body>, so the board overlay cannot cover it.
      // Do not move focus back to the real row while the game is paused.
      var pausedActive = document.activeElement;
      if (pausedActive && pin.contains(pausedActive) && typeof pausedActive.blur === 'function') {
        try { pausedActive.blur(); } catch (e) {}
      }
      hideRaddleStickyPin(pin, taskRoot);
      return;
    }
    if (!raddleIsMobileLayout()) {
      if (pin.classList.contains('is-active')) {
        transferRaddleFocusForStickyPin(taskRoot, pin, false);
      }
      hideRaddleStickyPin(pin, taskRoot);
      return;
    }
    var rows = getRaddleStickySourceRows(taskRoot);
    if (!rows.length) {
      if (pin.classList.contains('is-active')) {
        transferRaddleFocusForStickyPin(taskRoot, pin, false);
      }
      hideRaddleStickyPin(pin, taskRoot);
      return;
    }
    // Сначала все замеры, потом запись (positionRaddleStickyPin).
    var tableRect = getRaddleLadderTable(taskRoot).getBoundingClientRect();
    var navTop = raddleNavOffsetPx();
    var firstRect = rows[0].getBoundingClientRect();
    var firstTop = firstRect.top;
    var firstBottom = firstRect.bottom;
    var taskBottom = taskRoot.getBoundingClientRect().bottom;
    var vv = window.visualViewport;
    var viewportOffsetTop = vv ? (vv.offsetTop || 0) : 0;
    var viewportHeight = vv && typeof vv.height === 'number' ? vv.height : window.innerHeight;
    var pinH = pin.offsetHeight || (rows.length * 48);
    var geo = {
      tableLeft: tableRect.left,
      tableWidth: tableRect.width,
      viewportOffsetTop: viewportOffsetTop,
      navTop: navTop,
      pinH: pinH,
      taskBottom: taskBottom,
    };
    positionRaddleStickyPin(pin, geo);
    var pinOwnsFocus = raddlePinOwnsInput(taskRoot, pin);
    var pinKeepsPan = pinOwnsFocus && raddleSession.pinKeepsPan();
    var Dismiss = window.RaddleKeyboardDismiss;
    var shouldShow = Dismiss && Dismiss.shouldShowStickyPin
      ? Dismiss.shouldShowStickyPin({
          firstTop: firstTop,
          firstBottom: firstBottom,
          taskBottom: taskBottom,
          navTop: navTop,
          pinH: pinH,
          viewportOffsetTop: viewportOffsetTop,
          viewportHeight: viewportHeight,
          pinKeepsPan: pinKeepsPan,
        })
      : (function () {
          var visualTop = firstTop - viewportOffsetTop;
          var visualTaskBottom = taskBottom - viewportOffsetTop;
          if (visualTaskBottom <= navTop + 1) return false;
          if (visualTop >= viewportHeight - 24) return false;
          if (visualTop < navTop - 1) return true;
          return pinKeepsPan;
        })();
    var wasActive = pin.classList.contains('is-active');
    if (shouldShow) {
      pin.classList.add('is-active');
      pin.removeAttribute('hidden');
      pin.setAttribute('aria-hidden', 'false');
      if (!wasActive) {
        // Пока пин был display:none, его высота была оценкой: теперь она настоящая.
        geo.pinH = pin.offsetHeight || geo.pinH;
        positionRaddleStickyPin(pin, geo);
      }
      // Сначала display, потом sync: IMask не рисует value, пока пин display:none.
      // Только при появлении: дальше поля пина держат в курсе onChange/onComplete
      // и применение черновиков, а не каждый scroll.
      if (!wasActive && !pinOwnsFocus) {
        syncRaddleStickyPinInputsFromReal(taskRoot, pin);
        pin.querySelectorAll('input[data-raddle-pin-proxy="1"]').forEach(function (proxy) {
          if (window.RaddleMaskedInput && RaddleMaskedInput.refresh) {
            RaddleMaskedInput.refresh(proxy);
          }
        });
      }
      transferRaddleFocusForStickyPin(taskRoot, pin, true);
      // После переноса фокуса: иначе прячем поле, с которого ещё не ушёл focus.
      markRaddlePinnedSourceRows(taskRoot, rows);
    } else {
      if (wasActive) transferRaddleFocusForStickyPin(taskRoot, pin, false);
      hideRaddleStickyPin(pin, taskRoot);
    }
  }

  // Какие ступеньки и с какими буквами сейчас в пине. Пока подпись не менялась,
  // tbody не пересобираем: каждая пересборка уничтожает сфокусированный
  // proxy-input и на части Android закрывает IME/клавиатуру.
  // Транзиентные --wrong / --checking в подпись не входят: их зеркалит
  // syncRaddleStickyPinRowState, пересобирать из-за них пин нельзя. Так же и
  // is-raddle-pin-source: его ставит сам показ пина, и он не меняет содержимое.
  var RADDLE_PIN_VOLATILE_CLASSES = /\s*(new-raddle-row--(wrong|checking)|is-raddle-pin-source)\b/g;
  function raddleStickyPinSignature(taskRoot, rows) {
    var parts = [];
    rows.forEach(function (row) {
      var input = row.querySelector('input.new-raddle-input');
      parts.push([
        row.getAttribute('data-word-index'),
        String(row.className || '').replace(RADDLE_PIN_VOLATILE_CLASSES, ''),
        input ? (input.getAttribute('form') || '') : '',
      ].join('|'));
    });
    return String(taskRoot.getAttribute('data-task-id') || '') + '#' + parts.join('/');
  }

  function updateRaddleStickyPin(taskRoot, opts) {
    if (!taskRoot) return;
    var pin = ensureRaddleStickyPin(taskRoot);
    var tbody = pin.querySelector('tbody');
    if (!tbody) return;
    var rows = getRaddleStickySourceRows(taskRoot);
    var signature = raddleStickyPinSignature(taskRoot, rows);
    if (
      !(opts && opts.force) &&
      pin.getAttribute('data-raddle-pin-signature') === signature
    ) {
      syncRaddleStickyPinRowState(taskRoot);
      updateRaddleStickyPinVisibility(taskRoot);
      return;
    }
    pin.setAttribute('data-raddle-pin-signature', signature);
    var keepFocus = null;
    var keepFocusWasProxy = false;
    var keepLetters = null;
    var active = document.activeElement;
    if (active && active.getAttribute) {
      if (active.getAttribute('data-raddle-pin-proxy') === '1' && pin.contains(active)) {
        keepFocus = active.getAttribute('data-raddle-pin-for');
        keepFocusWasProxy = true;
        keepLetters = getRaddleInputLetters(active);
      } else if (
        active.classList &&
        active.classList.contains('new-raddle-input') &&
        taskRoot.contains(active) &&
        !active.closest('.new-raddle-sticky-pin')
      ) {
        keepFocus = active.getAttribute('form');
        keepLetters = getRaddleInputLetters(active);
      }
    }
    // Rebuilding destroys the focused proxy, so focus is *restored* (put back
    // where the session already was), never *moved* to a new field.
    var source = (opts && opts.source) || raddleEffectSource;
    var restoreFocus = !!keepFocus && raddleMayApply(source, 'restoreFocus', taskRoot);
    tbody.innerHTML = '';
    rows.forEach(function (row) {
      tbody.appendChild(buildRaddleStickyPinRow(row));
    });
    bindRaddlePinMessages(pin, rows);
    bindRaddleMaskedInputs(pin);
    if (keepFocus) {
      var restore = pin.querySelector('input[data-raddle-pin-for="' + keepFocus + '"]');
      var realRestore = document.querySelector(
        'input.new-raddle-input[name="word"][form="' + keepFocus + '"]'
      );
      preservePageScroll(function () {
        if (restore && keepLetters != null) softSetRaddleLetters(restore, keepLetters);
        if (realRestore && keepLetters != null) softSetRaddleLetters(realRestore, keepLetters);
      });
    }
    updateRaddleStickyPinVisibility(taskRoot);
    if (!restoreFocus) return;
    var pinVisible = pin.classList.contains('is-active');
    var realBack = document.querySelector(
      'input.new-raddle-input[name="word"][form="' + keepFocus + '"]'
    );
    var target = RaddleCtl.decideInputTarget({
      pinVisible: pinVisible,
      sessionActive: hasRaddleInputIntent(taskRoot),
      focusInPin: keepFocusWasProxy,
      realVisible: !!realBack && raddleInputVisuallyOnScreen(realBack),
    });
    if (target === 'pin') {
      var proxyBack = pin.querySelector('input[data-raddle-pin-for="' + keepFocus + '"]');
      if (proxyBack && document.activeElement !== proxyBack) {
        preservePageScroll(function () { focusPreventScroll(proxyBack); });
      }
      raddleSession.setOwner('pin');
      return;
    }
    if (target === 'real' && realBack && document.activeElement !== realBack) {
      preservePageScroll(function () { focusPreventScroll(realBack); });
      raddleSession.setOwner('real');
    }
  }

  // После верной посылки переводим фокус на следующую ступеньку: если решали
  // верхнее поле (известный сосед сверху, ref-role=prev) — вниз (index+1),
  // если нижнее (ref-role=next) — вверх (index-1). Если целевое поле не
  // играбельно, setRaddleFocus сам выберет доступное.
  function focusRaddleNext(taskId, solvedIndex, refRole) {
    if (taskId === null || taskId === undefined) return;
    var fresh = document.querySelector('.new-raddle-task[data-task-id="' + taskId + '"]');
    if (!fresh) return;
    var idx = parseInt(solvedIndex, 10);
    // ref-role=next — пользователь идёт вверх (к нулевому индексу), иначе вниз.
    var prefer = (refRole === 'next') ? 'up' : 'down';
    withRaddleSource('server.advance', function () {
      if (isNaN(idx)) {
        // Индекса решённого слова нет — держимся хотя бы за текущий anchor,
        // чтобы фокус не уехал на первую playable ступеньку Лесенки.
        var anchor = raddleSession.anchor;
        var anchorIndex = anchor && String(anchor.taskId) === String(taskId)
          ? anchor.wordIndex
          : null;
        setRaddleFocus(fresh, null, { prefer: prefer, from: anchorIndex });
        return;
      }
      var target = (refRole === 'next') ? (idx - 1) : (idx + 1);
      setRaddleFocus(fresh, target, { prefer: prefer, from: target });
      var focusRow = fresh.querySelector('.new-raddle-ladder .new-raddle-row--focus');
      // Anchor follows the confirmed advance; it does not re-open a session the
      // user may already have ended by closing the keyboard.
      var anchorRow = focusRow || null;
      if (anchorRow) {
        raddleSession.moveAnchor(taskId, anchorRow.getAttribute('data-word-index'));
      }
      var input = focusRow && focusRow.querySelector('[data-raddle-focus-input]');
      focusRaddlePlayableInput(fresh, input);
    });
  }
  window.focusRaddleNext = focusRaddleNext;

  function initRaddleUi(root) {
    var scope = root || document;
    bindRaddleMaskedInputs(scope);
    // The toggle's own script does not run in swapped-in HTML.
    if (window.interovesClueVotes) window.interovesClueVotes.sync(scope);
    if (window.interovesWordVotes) window.interovesWordVotes.sync(scope);
    scope.querySelectorAll('.new-raddle-task').forEach(function (taskRoot) {
      restoreRaddleDrafts(taskRoot);
      restoreRaddleClueMarks(taskRoot);
      syncRaddleOfflineNote(taskRoot);
      if (!taskRoot.hasAttribute('data-offline-assembled')) {
        window.setTimeout(function () { loadRaddleOfflinePack(taskRoot); }, 1500);
      }
      // data-default-focus — первая playable ступенька сверху. Если пользователь
      // уже работает ниже, перерисовка (live-update напарника, raddle_stale_ui)
      // не имеет права утащить выделенную пару на верх Лесенки: держимся за
      // anchor сессии, он переживает замену HTML.
      var focus = taskRoot.getAttribute('data-default-focus');
      var anchored = raddleAnchoredFocusIndex(taskRoot);
      if (anchored !== null) focus = anchored;
      // A re-rendered card needs its pin rebuilt even when the highlighted pair
      // is unchanged: the rows the pin cloned no longer exist.
      setRaddleFocus(taskRoot, (focus !== null && focus !== '') ? focus : null, {
        force: true,
        prefer: raddleSession.direction,
      });
    });
  }
  window.initRaddleUi = initRaddleUi;
  window.setRaddleFocus = setRaddleFocus;
  withRaddleSource('init', function () { initRaddleUi(document); });
  // The kept offline progress is restored at the end of this file, see there.
  window.setTimeout(flushRaddleOutbox, 1000);

  var raddleStickyResizeTimer = null;
  // Passive viewport/scroll handlers may only reposition and show/hide the fixed
  // clone. They never rebuild it and never call focus(): Android keeps an input
  // focused after Back, and treating that stale focus as intent to type would
  // reopen the keyboard the user just dismissed. RaddleState.SOURCE_EFFECTS
  // encodes the same rule for every nested helper.
  function refreshAllRaddleStickyPins(source) {
    withRaddleSource(source || 'page.scroll', function () {
      document.querySelectorAll('.new-raddle-task').forEach(updateRaddleStickyPinVisibility);
    });
  }
  window.addEventListener('resize', function () {
    if (raddleStickyResizeTimer) clearTimeout(raddleStickyResizeTimer);
    raddleStickyResizeTimer = setTimeout(function () {
      observeRaddleViewport();
      refreshAllRaddleStickyPins('viewport.resize');
    }, 100);
  });
  window.addEventListener('scroll', function () {
    refreshAllRaddleStickyPins('page.scroll');
  }, { passive: true });
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', function () {
      observeRaddleViewport();
      refreshAllRaddleStickyPins('viewport.resize');
    });
    window.visualViewport.addEventListener('scroll', function () {
      refreshAllRaddleStickyPins('viewport.scroll');
    });
  }
  document.addEventListener('interoves:daily-solve-paused', function (e) {
    // The timer is initialised before the sticky pin exists on first load;
    // refresh on resume so its visibility is recalculated from the current UI.
    if (!e.detail || !e.detail.paused) refreshAllRaddleStickyPins('pause');
  });

  document.addEventListener('pointerdown', function (e) {
    raddleSession.notePointerDown(e.target || null);
    var target = e.target && e.target.closest ? e.target : null;
    if (!target) {
      raddleSession.end();
      return;
    }
    var input = target.closest('input.new-raddle-input');
    if (input) {
      beginRaddleInputSession(input);
      return;
    }
    var submit = target.closest('form.new-raddle-line-form button[type="submit"]');
    if (submit) {
      beginRaddleInputSession(submit);
      return;
    }
    var row = target.closest('.new-raddle-row--playable, .new-raddle-row--draft');
    if (row && !target.closest('button, a, select, textarea, label')) {
      beginRaddleInputSession(row);
      return;
    }
    // Тап по пустому месту закрывает клавиатуру, но текущую пару не меняет.
    raddleSession.end();
  }, { passive: true });

  document.addEventListener('beforeinput', function (e) {
    var input = e.target && e.target.closest
      ? e.target.closest('input.new-raddle-input') : null;
    if (!input) return;
    // Реальный ввод — единственное доказательство, что клавиатура открыта.
    beginRaddleInputSession(input);
    raddleSession.noteInput();
  });

  // A deliberate page gesture means that a later async response must not pull
  // the user back into an input. Native focus can remain untouched while the
  // sticky controller stops treating it as permission to call focus() again.
  function onRaddleScrollGesture() {
    raddleSession.noteUserScroll();
  }
  document.addEventListener('touchmove', onRaddleScrollGesture, { passive: true });
  document.addEventListener('wheel', onRaddleScrollGesture, { passive: true });

  document.addEventListener('focusin', function (e) {
    var input = e.target && e.target.closest ? e.target.closest('input.new-raddle-input') : null;
    if (!input) return;
    if (input.getAttribute('data-raddle-pin-proxy') === '1') {
      beginRaddleInputSession(input);
      raddleSession.setOwner('pin');
      return;
    }
    var row = input.closest('.new-raddle-row');
    var taskRoot = input.closest('.new-raddle-task');
    if (!row || !taskRoot) return;
    if (row.getAttribute('data-raddle-pin-row') === '1') return;
    // Ghost-click после Back: браузер отдал фокус слову выше — не принимаем.
    if (shouldKeepRaddleAnchor(input, row, taskRoot)) {
      try { input.blur(); } catch (err) {}
      withRaddleSource('keyboard.closed', function () {
        restoreRaddleAnchorHighlight(taskRoot, raddleSession.anchor);
      });
      return;
    }
    if (input.getAttribute('data-raddle-focus-input') == null) return;
    raddleSession.setOwner('real');
    withRaddleSource('user.pointer', function () {
      setRaddleFocus(taskRoot, row.getAttribute('data-word-index'));
    });
    syncRaddlePinFromRealInput(input);
  });

  function focusRaddleTabTarget(input) {
    if (!input) return;
    beginRaddleInputSession(input);
    preservePageScroll(function () {
      focusPreventScroll(input);
      if (!raddleIsMobileLayout()) {
        try {
          if (typeof input.select === 'function') input.select();
        } catch (err) {}
      }
    });
  }

  document.addEventListener('keydown', function (e) {
    var dest = window.RaddleTabNav && typeof window.RaddleTabNav.tabDestinationFromEvent === 'function'
      ? window.RaddleTabNav.tabDestinationFromEvent(e)
      : null;
    if (dest) {
      e.preventDefault();
      withRaddleSource('user.tab', function () { focusRaddleTabTarget(dest); });
      return;
    }
    var raddleInput = e.target && e.target.closest
      ? e.target.closest('input.new-raddle-input') : null;
    if (raddleInput) beginRaddleInputSession(raddleInput);
    if (e.key !== 'Enter' && e.keyCode !== 13) return;
    var draft = e.target && e.target.closest ? e.target.closest('[data-raddle-draft="1"]') : null;
    if (!draft) return;
    e.preventDefault();
  }, true);

  document.addEventListener('click', function (e) {
    var markBtn = e.target && e.target.closest ? e.target.closest('.new-raddle-clue__mark') : null;
    if (markBtn) {
      e.preventDefault();
      var clueLi = markBtn.closest('.new-raddle-clue');
      var markRoot = markBtn.closest('.new-raddle-task');
      if (clueLi && markRoot) {
        toggleRaddleClueMark(markRoot, clueLi.getAttribute('data-hint-index'));
      }
      return;
    }
  });

  document.addEventListener('click', function (e) {
    if (e.target && e.target.closest && e.target.closest('.new-raddle-sticky-pin')) return;
    var row = e.target && e.target.closest ? e.target.closest('.new-raddle-row--playable') : null;
    if (!row) return;
    if (row.getAttribute('data-raddle-pin-row') === '1') return;
    var taskRoot = row.closest('.new-raddle-task');
    if (!taskRoot) return;
    var input = row.querySelector('[data-raddle-focus-input]');
    if (shouldKeepRaddleAnchor(input || row, row, taskRoot)) return;
    // Тап по полю уже обработан focusin; здесь остаётся только тап по строке
    // мимо инпута, иначе один жест дважды пересобирал бы пин.
    var alreadyFocused = !!input && document.activeElement === input;
    beginRaddleInputSession(row);
    withRaddleSource('user.pointer', function () {
      if (!alreadyFocused) setRaddleFocus(taskRoot, row.getAttribute('data-word-index'));
      if (input && !alreadyFocused) focusPreventScroll(input);
    });
  });

  function openAnswer(html) {
    var answerModal = document.getElementById('new-answer-modal');
    var answerBox = document.getElementById('new-answer-box');
    if (!answerModal || !answerBox) return;
    answerBox.innerHTML = html;
    if (typeof window.initGridPuzzle === 'function') window.initGridPuzzle(answerBox);
    answerModal.removeAttribute('hidden');
    answerModal.classList.add('is-open');
    document.body.style.overflow = 'hidden';
  }
  function closeAnswer() {
    var answerModal = document.getElementById('new-answer-modal');
    if (!answerModal) return;
    answerModal.setAttribute('hidden', '');
    answerModal.classList.remove('is-open');
    document.body.style.overflow = '';
  }
  document.querySelectorAll('[data-answer-close]').forEach(function (el) {
    el.addEventListener('click', closeAnswer);
  });
  document.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest ? e.target.closest('[data-answer-open]') : null;
    if (!btn) return;
    var taskId = btn.getAttribute('data-task-id');
    var url = PAGE_URLS.getAnswer.replace('/0/', '/' + taskId + '/');
    try {
      var u = new URL(url, window.location.origin);
      u.searchParams.set('game_id', PAGE.gameId);
      if (document.body.getAttribute('data-offer-share-hash')) {
        u.searchParams.set('offer_share', document.body.getAttribute('data-offer-share-hash'));
      }
      url = u.toString();
    } catch (e) {}
    fetch(url, {
      method: 'GET',
      headers: anonFetchHeaders(),
      credentials: 'same-origin',
    }).then(function (r) { return r.json(); })
      .then(function (data) { openAnswer(data.html || '<div class=\"new-login-hint\">' + T('Нет ответа.') + '</div>'); })
      .catch(function () { openAnswer('<div class=\"new-login-hint\">' + T('Не удалось получить ответ.') + '</div>'); });
  });

  document.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest ? e.target.closest('[data-repl-answer-open]') : null;
    if (!btn) return;
    var taskId = btn.getAttribute('data-task-id');
    var lineIndex = btn.getAttribute('data-line-index');
    var url = PAGE_URLS.getReplacementsLineAnswer
      .replace('/0/0/', '/' + taskId + '/' + lineIndex + '/');
    try {
      var u = new URL(url, window.location.origin);
      u.searchParams.set('game_id', PAGE.gameId);
      if (document.body.getAttribute('data-offer-share-hash')) {
        u.searchParams.set('offer_share', document.body.getAttribute('data-offer-share-hash'));
      }
      url = u.toString();
    } catch (e) {}
    fetch(url, {
      method: 'GET',
      headers: anonFetchHeaders(),
      credentials: 'same-origin',
    }).then(function (r) { return r.json(); })
      .then(function (data) { openAnswer(data.html || '<div class=\"new-login-hint\">' + T('Нет ответа.') + '</div>'); })
      .catch(function () { openAnswer('<div class=\"new-login-hint\">' + T('Не удалось получить ответ.') + '</div>'); });
  });

  document.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest ? e.target.closest('[data-raddle-answer-open]') : null;
    if (!btn) return;
    var taskId = btn.getAttribute('data-task-id');
    var wordIndex = btn.getAttribute('data-word-index');
    var url = PAGE_URLS.getRaddleWordAnswer
      .replace('/0/word/0/', '/' + taskId + '/word/' + wordIndex + '/');
    try {
      var u = new URL(url, window.location.origin);
      u.searchParams.set('game_id', PAGE.gameId);
      if (document.body.getAttribute('data-offer-share-hash')) {
        u.searchParams.set('offer_share', document.body.getAttribute('data-offer-share-hash'));
      }
      url = u.toString();
    } catch (e) {}
    fetch(url, {
      method: 'GET',
      headers: anonFetchHeaders(),
      credentials: 'same-origin',
    }).then(function (r) { return r.json(); })
      .then(function (data) { openAnswer(data.html || '<div class=\"new-login-hint\">' + T('Нет ответа.') + '</div>'); })
      .catch(function () { openAnswer('<div class=\"new-login-hint\">' + T('Не удалось получить ответ.') + '</div>'); });
  });

  // ▲▼ votes on tasks: static/js/task_votes.js.
  window.InterovesTaskVotes.configure({
    url: PAGE_URLS.likeDislike,
    gameId: PAGE.gameId,
    getAnonKey: function () { return anonKey; },
  });

  // Ladder clue likes post the same form as task votes.
  function csrf() {
    if (window.InterovesPageCsrf) return window.InterovesPageCsrf.pageToken();
    var el = document.querySelector('#interoves-page-csrf input[name=csrfmiddlewaretoken]');
    return el ? el.value : '';
  }
  function postReaction(url, likesDelta, dislikesDelta, extra) {
    var body = new URLSearchParams(extra || {});
    body.set('likes', String(likesDelta));
    body.set('dislikes', String(dislikesDelta));
    body.set('game_id', PAGE.gameId);
    body.set('anon_key', anonKey);
    if (document.body.getAttribute('data-offer-share-hash')) {
      body.set('offer_share', document.body.getAttribute('data-offer-share-hash'));
    }
    return fetch(url, {
      method: 'POST',
      headers: {
        'X-Requested-With': 'XMLHttpRequest',
        'X-CSRFToken': csrf(),
        'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
      },
      body: body.toString(),
      credentials: 'same-origin',
    }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    });
  }
  window.interovesPostReaction = postReaction;  // salad_word_votes.js
  // Лайки подсказок лесенки: та же семантика, что у лайков задания, но на одну подсказку.
  var clueLikesInFlight = Object.create(null);
  function clueReactionButtons(taskId, hintIndex) {
    return document.querySelectorAll(
      '[data-clue-like-btn][data-task-id=\"' + taskId + '\"][data-hint-index=\"' + hintIndex + '\"], ' +
      '[data-clue-dislike-btn][data-task-id=\"' + taskId + '\"][data-hint-index=\"' + hintIndex + '\"]'
    );
  }
  function applyClueLikeUI(taskId, hintIndex, data) {
    clueReactionButtons(taskId, hintIndex).forEach(function (btn) {
      var isLike = btn.hasAttribute('data-clue-like-btn');
      var active = !!(isLike ? data.liked : data.disliked);
      var n = isLike ? data.likes : data.dislikes;
      btn.setAttribute(isLike ? 'data-liked' : 'data-disliked', active ? '1' : '0');
      btn.classList.toggle('is-active', active);
      var count = btn.querySelector(isLike ? '[data-clue-like-count]' : '[data-clue-dislike-count]');
      if (count) {
        count.textContent = String(n || 0);
        if (n) count.removeAttribute('data-zero');
        else count.setAttribute('data-zero', '');
      }
      btn.setAttribute('aria-label', (isLike ? 'Хорошая подсказка, лайков: ' : 'Плохая подсказка, дизлайков: ') + (n || 0));
    });
    if (window.InterovesVoteStack) window.InterovesVoteStack.refresh();
  }
  function submitClueLike(btn, likesDelta, dislikesDelta) {
    var taskId = btn.getAttribute('data-task-id');
    var hintIndex = btn.getAttribute('data-hint-index');
    var key = taskId + ':' + hintIndex;
    if (clueLikesInFlight[key]) return;
    clueLikesInFlight[key] = true;
    clueReactionButtons(taskId, hintIndex).forEach(function (b) { b.disabled = true; });
    var url = PAGE_URLS.raddleClueLike.replace('/0/clue/0/', '/' + taskId + '/clue/' + hintIndex + '/');
    postReaction(url, likesDelta, dislikesDelta).then(function (data) {
      applyClueLikeUI(taskId, hintIndex, data);
    }).catch(function () {
      btn.classList.add('is-failed');
      btn.setAttribute('data-tooltip', 'Не удалось сохранить');
      setTimeout(function () {
        btn.classList.remove('is-failed');
        btn.setAttribute('data-tooltip', btn.hasAttribute('data-clue-like-btn') ? 'Хорошая подсказка' : 'Плохая подсказка');
      }, 2000);
    }).then(function () {
      delete clueLikesInFlight[key];
      clueReactionButtons(taskId, hintIndex).forEach(function (b) { b.disabled = false; });
    });
  }
  document.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest ? e.target.closest('[data-clue-like-btn], [data-clue-dislike-btn]') : null;
    if (!btn) return;
    e.preventDefault();
    if (btn.hasAttribute('data-clue-like-btn')) {
      submitClueLike(btn, btn.getAttribute('data-liked') === '1' ? -1 : 1, 0);
    } else {
      submitClueLike(btn, 0, btn.getAttribute('data-disliked') === '1' ? -1 : 1);
    }
  });

  // Hide solved toggle (persisted across pages).
  // На Лесенках кнопки нет (is_daily_single_task) — режим скрытия сюда не применяем,
  // даже если localStorage включён с другой страницы.
  var HIDE_KEY = 'new_hide_solved';
  var HIDE_SOLVED_ENABLED = !PAGE.isDailySingleTask;
  // Замены: прячем сданные строки, а не всю карточку, пока есть несданные.
  // Лесенка (raddle): отдельные строки не прячем — отгаданные слова нужны как опора.
  function cardLineRows(el) {
    return el.querySelectorAll('tr.new-replacements-row');
  }
  function isLineSolvedRow(row) {
    return row.classList.contains('new-replacements-row--solved');
  }
  function isCardFullySolvedForHide(el) {
    var lines = cardLineRows(el);
    if (lines.length) {
      for (var i = 0; i < lines.length; i++) {
        if (!isLineSolvedRow(lines[i])) return false;
      }
      return true;
    }
    return el.getAttribute('data-solved') === '1';
  }

  function captureActiveRaddleInput(taskId) {
    var active = document.activeElement;
    if (!active || !active.matches || !active.matches('input.new-raddle-input')) return null;
    var realInput = active.getAttribute('data-raddle-pin-proxy') === '1'
      ? findRealRaddleInputFromPin(active) : active;
    var taskRoot = realInput && realInput.closest('.new-raddle-task');
    var row = realInput && realInput.closest('.new-raddle-row[data-word-index]');
    if (
      !taskRoot || !row ||
      String(taskRoot.getAttribute('data-task-id')) !== String(taskId) ||
      !hasRaddleInputIntent(taskRoot)
    ) return null;
    saveRaddleDraftLetters(realInput, getRaddleInputLetters(realInput));
    return {
      wordIndex: row.getAttribute('data-word-index'),
      selectionStart: typeof active.selectionStart === 'number' ? active.selectionStart : null,
      selectionEnd: typeof active.selectionEnd === 'number' ? active.selectionEnd : null,
    };
  }

  // После замены HTML возвращаем каретку туда, где сессия ввода уже была. Это
  // restoreFocus, а не moveFocus: live-update напарника не имеет права уводить
  // фокус на другое слово и не должен открывать клавиатуру заново.
  function restoreActiveRaddleInput(taskId, state) {
    if (!state) return;
    var taskRoot = document.querySelector(
      '.new-raddle-task[data-task-id="' + taskId + '"]'
    );
    if (!taskRoot) return;
    if (!raddleMayApply(raddleEffectSource, 'restoreFocus', taskRoot)) return;
    var row = taskRoot.querySelector(
      '.new-raddle-ladder .new-raddle-row[data-word-index="' + state.wordIndex + '"]'
    );
    var input = row && row.querySelector('input.new-raddle-input[data-raddle-format]');
    if (!input) return;
    if (row.classList.contains('new-raddle-row--playable')) {
      // Re-align the highlighted pair (and therefore the pin's rows) to the word
      // the user is in before restoring focus, otherwise the pin would hold a
      // different pair and focus would land on the real field under the nav.
      var focusRow = taskRoot.querySelector('.new-raddle-ladder .new-raddle-row--focus');
      if (!focusRow || String(focusRow.getAttribute('data-word-index')) !== String(state.wordIndex)) {
        setRaddleFocus(taskRoot, state.wordIndex, { force: true });
      }
      focusRaddlePlayableInput(taskRoot, input);
    } else {
      focusPreventScroll(input);
    }
    var focused = document.activeElement;
    if (
      focused && typeof focused.setSelectionRange === 'function' &&
      state.selectionStart !== null && state.selectionEnd !== null
    ) {
      try { focused.setSelectionRange(state.selectionStart, state.selectionEnd); } catch (e) {}
    }
  }

  function applyHideSolved() {
    var hide = false;
    if (HIDE_SOLVED_ENABLED) {
      try { hide = localStorage.getItem(HIDE_KEY) === '1'; } catch (e) {}
    }
    var grid = document.querySelector('.new-taskgrid');
    var cards = Array.prototype.slice.call(document.querySelectorAll('.new-taskcard'));
    // First pass: hide solved as gaps (ordinary tasks) or hide only solved lines
    // (replacements). Never hide a multi-line replacements card for one solved line.
    // Clear any leftover raddle line-hide from older clients.
    cards.forEach(function (el) {
      el.querySelectorAll('tr.new-raddle-row.is-solved-hidden').forEach(function (row) {
        row.classList.remove('is-solved-hidden');
      });
      var lines = cardLineRows(el);
      el.classList.remove('is-hidden-row');
      if (lines.length) {
        var allLinesSolved = true;
        Array.prototype.forEach.call(lines, function (row) {
          var lineSolved = isLineSolvedRow(row);
          row.classList.toggle('is-solved-hidden', hide && lineSolved);
          if (!lineSolved) allLinesSolved = false;
        });
        el.classList.toggle('is-solved-hidden', false);
        if (hide && allLinesSolved) el.classList.add('is-hidden-row');
      } else {
        var solved = el.getAttribute('data-solved') === '1';
        el.classList.toggle('is-solved-hidden', hide && solved);
      }
    });
    document.querySelectorAll('tr.new-proportions-matrix__meta-row').forEach(function (meta) {
      var tid = meta.getAttribute('data-task-id');
      if (!tid) return;
      var solved = meta.getAttribute('data-solved') === '1';
      var eqRow = document.querySelector('tr.new-proportions-matrix__row[data-task-id="' + tid + '"]');
      [meta, eqRow].forEach(function (tr) {
        if (!tr) return;
        tr.classList.toggle('is-solved-hidden', hide && solved);
        tr.classList.remove('is-hidden-row');
      });
    });
    // Second pass: if a whole visual row is solved, remove it completely.
    if (hide && grid && cards.length) {
      var cols = 1;
      try {
        var gtc = window.getComputedStyle(grid).gridTemplateColumns || '';
        var parts = gtc.split(' ').filter(function (p) { return p && p !== '/'; });
        cols = Math.max(1, parts.length);
      } catch (e) {}
      for (var i = 0; i < cards.length; i += cols) {
        var row = cards.slice(i, i + cols);
        var any = false;
        var allSolved = true;
        row.forEach(function (el) {
          any = true;
          if (!isCardFullySolvedForHide(el)) allSolved = false;
        });
        if (any && allSolved) {
          row.forEach(function (el) {
            el.classList.add('is-hidden-row');
            el.classList.remove('is-solved-hidden');
          });
        }
      }
    }
    var btn = document.querySelector('[data-hide-solved-toggle]');
    if (btn) btn.innerHTML = hide ? '<i class=\"ph ph-eye-slash\" aria-hidden=\"true\"></i>' : '<i class=\"ph ph-eye\" aria-hidden=\"true\"></i>';
  }

  // A delayed HTTP response or a queued live event may contain an older
  // raddle projection than the one already visible in this tab. Never replace
  // a card with a projection that loses solved words: the server state is
  // authoritative, but stale HTML must not make the UI appear to roll back.
  function raddleSolvedIndices(root) {
    var out = {};
    if (!root || !root.querySelectorAll) return out;
    root.querySelectorAll('.new-raddle-row--solved[data-word-index]').forEach(function (row) {
      out[String(row.getAttribute('data-word-index'))] = true;
    });
    return out;
  }

  function saladSolvedWords(root) {
    var out = {};
    if (!root || !root.querySelectorAll) return out;
    root.querySelectorAll('.new-word-salad__word.is-solved[data-word-normalized]').forEach(function (row) {
      var word = row.getAttribute('data-word-normalized');
      if (word) out[word] = true;
    });
    return out;
  }

  // A team-scoped or in-flight recheck card can list the same answers with
  // none of them solved. Keep the words already on screen; a later snapshot
  // that still contains those solves replaces the card as usual.
  function incomingSaladDropsSolved(current, html) {
    if (!current || !html || typeof document === 'undefined') return false;
    var currentRoot = current.querySelector('[data-word-salad-root]');
    if (!currentRoot) return false;
    var holder = document.createElement('div');
    holder.innerHTML = html;
    var incomingRoot = holder.querySelector('[data-word-salad-root]');
    if (!incomingRoot) return false;
    var have = saladSolvedWords(currentRoot);
    var incomingSolved = saladSolvedWords(incomingRoot);
    var incomingListed = {};
    incomingRoot.querySelectorAll('.new-word-salad__word[data-word-normalized]').forEach(function (row) {
      var word = row.getAttribute('data-word-normalized');
      if (word) incomingListed[word] = true;
    });
    return Object.keys(have).some(function (word) {
      return incomingListed[word] && !incomingSolved[word];
    });
  }

  function incomingRaddleIsOlder(current, html) {
    if (!current || !html || typeof document === 'undefined') return false;
    var currentTask = current.querySelector('.new-raddle-task');
    if (!currentTask) return false;
    var holder = document.createElement('div');
    holder.innerHTML = html;
    var incomingTask = holder.querySelector('.new-raddle-task');
    if (!incomingTask) return false;
    var have = raddleSolvedIndices(currentTask);
    var incoming = raddleSolvedIndices(incomingTask);
    return Object.keys(have).some(function (idx) { return !incoming[idx]; });
  }

  // Reveal only the words added by this card update, one after another. This
  // restores the ladder's chain-solve feedback when an offline pack assembles
  // several newly solved rows in a single response.
  function staggerNewlySolvedRaddleRows(current, html) {
    if (!current || !html || typeof document === 'undefined') return html;
    var currentTask = current.querySelector('.new-raddle-task');
    var holder = document.createElement('div');
    holder.innerHTML = html;
    var incomingTask = holder.querySelector('.new-raddle-task');
    if (!currentTask || !incomingTask) return html;
    var before = raddleSolvedIndices(currentTask);
    var added = [];
    incomingTask.querySelectorAll('.new-raddle-table .new-raddle-row--solved[data-word-index]').forEach(function (row) {
      var index = row.getAttribute('data-word-index');
      if (!row.classList.contains('new-raddle-sticky-pin__row') && !before[index]) added.push(row);
    });
    added.forEach(function (row, index) {
      row.classList.add('is-chain-reveal');
      row.style.setProperty('--raddle-chain-delay', Math.min(index * 180, 1080) + 'ms');
    });
    return holder.firstElementChild ? holder.firstElementChild.outerHTML : html;
  }

  // Замены: the card is redrawn after every line sent (and on a teammate's
  // find), which would drop focus from the line's ✓ or a word in the text.
  // Keep it there, so Tab and Shift+Tab go on from the same place.
  function captureActiveReplacements(tid) {
    var active = document.activeElement;
    var card = document.getElementById('new-task-' + tid);
    if (!active || !card || !card.contains(active)) return null;
    var row = active.closest('tr.new-replacements-row');
    if (!row) return null;
    if (active.matches('.new-replacements-check-btn')) {
      return { line: row.getAttribute('data-line-index') };
    }
    if (active.matches('[data-line-paste]')) {
      return { line: row.getAttribute('data-line-index'), paste: true };
    }
    if (active.matches('[data-repl-slot-key]')) {
      return { line: row.getAttribute('data-line-index'), slotKey: active.getAttribute('data-repl-slot-key') };
    }
    return null;
  }
  function isShown(el) {
    return !!el && el.getClientRects().length > 0;
  }
  // Runs after applyHideSolved: a solved line may be hidden by then.
  function restoreActiveReplacements(tid, saved) {
    var card = saved && document.getElementById('new-task-' + tid);
    if (!card) return;
    var active = document.activeElement;
    if (active && active !== document.body) return;
    var rows = Array.prototype.slice.call(card.querySelectorAll('tr.new-replacements-row'));
    var at = -1;
    rows.forEach(function (r, i) {
      if (r.getAttribute('data-line-index') === saved.line) at = i;
    });
    if (at < 0) return;
    var row = rows[at];
    var target = null;
    if (saved.paste) {
      target = row.querySelector('[data-line-paste]');
      if (target && isShown(target)) {
        focusPreventScroll(target);
        var end = target.value.length;
        try { target.setSelectionRange(end, end); } catch (e) {}
        return;
      }
      target = null;
    }
    if (saved.slotKey) {
      row.querySelectorAll('[data-repl-slot-key]').forEach(function (el) {
        if (el.getAttribute('data-repl-slot-key') === saved.slotKey) target = el;
      });
      // A word found right is no longer a button; focus stays on it all the
      // same (Ctrl+Enter from a word), and Tab goes on to the next word.
      if (target && !target.matches('button')) target.setAttribute('tabindex', '-1');
    }
    if (!target && !row.classList.contains('new-replacements-row--solved')) {
      target = row.querySelector('button.new-replacements-check-btn');
    }
    if (!target) {
      // A solved line's ✓ is a mark, not a button: it takes focus only from
      // here, and Tab goes on to the line's «Ответ» or the next line.
      target = row.querySelector('.new-replacements-check-btn--done');
      if (target) target.setAttribute('tabindex', '-1');
    }
    if (!isShown(target)) {
      // The solved line is hidden: the ✓ of the nearest line still open.
      target = null;
      var order = rows.slice(at + 1).concat(rows.slice(0, at).reverse());
      for (var i = 0; i < order.length && !target; i++) {
        var btn = order[i].querySelector('button.new-replacements-check-btn');
        if (isShown(btn)) target = btn;
      }
    }
    if (target && !target.disabled) focusPreventScroll(target);
  }

  function captureActiveOrdinaryInput(tid) {
    var active = document.activeElement;
    var form = ordinaryTextFieldForm(active);
    var card = document.getElementById('new-task-' + tid);
    if (!form || !card || !card.contains(form)) return null;
    if (ordinaryInputIntent && !ordinaryInputIntent.isActive(String(tid))) return null;
    var start = null;
    var end = null;
    try { start = active.selectionStart; end = active.selectionEnd; } catch (e) {}
    var part = active.getAttribute('data-poroshok-part') || '';
    return {
      formKey: ordinaryAttemptFormKey(form),
      part: part,
      value: part ? ordinaryAttemptTextValue(form) : String(active.value || ''),
      start: start,
      end: end,
    };
  }
  // A solved task has no field any more: the keyboard closes, as it should.
  function restoreActiveOrdinaryInput(card, saved) {
    if (!card || !saved) return;
    var field = null;
    card.querySelectorAll('form.new-attempt-form').forEach(function (form) {
      if (field || isRaddleLineForm(form) || form.classList.contains('new-replacements-line-form')) return;
      if (saved.formKey && ordinaryAttemptFormKey(form) !== saved.formKey) return;
      field = form.querySelector(ORDINARY_TEXT_FIELD);
    });
    if (!field || field.disabled || field.readOnly) return;
    field.value = saved.value;
    if (saved.part) {
      // poroshok.js lays the value out over the two fields of the new card.
      if (window.Poroshok && window.Poroshok.decorate) window.Poroshok.decorate(card);
      field = card.querySelector('input[data-poroshok-part="' + saved.part + '"]') || field;
    }
    focusPreventScroll(field);
    if (saved.start !== null && saved.end !== null) {
      try { field.setSelectionRange(saved.start, saved.end); } catch (e) {}
    }
  }

  // Word Salad cards that arrived while the player was tracing a word: only
  // the newest per task is kept, and it goes in once the finger is lifted.
  var deferredSaladCards = {};
  var deferredSaladTimer = 0;
  function deferSaladCard(tid, html) {
    deferredSaladCards[tid] = html;
    if (deferredSaladTimer) return;
    deferredSaladTimer = window.setTimeout(function () {
      deferredSaladTimer = 0;
      var cards = deferredSaladCards;
      deferredSaladCards = {};
      applyNewUiTaskHtml(cards, { remote: true });
    }, 300);
  }

  // opts.remote: a card pushed by the server (a teammate's find, a recheck),
  // not the answer to this page's own request. The player's half-built word
  // then carries over to the new board.
  function applyNewUiTaskHtml(map, opts) {
    if (!map) return 0;
    var remote = !!(opts && opts.remote);
    var handledCount = 0;
    // Replacing a task card removes an open popover from the top layer. Remember
    // it so a near-simultaneous WebSocket refresh does not hide user feedback.
    var reopenAttempts = {};
    var activeRaddleInputs = {};
    var activeOrdinaryInputs = {};
    var activeReplacements = {};
    var openHints = window.InterovesTaskHints
      ? window.InterovesTaskHints.captureOpen(Object.keys(map))
      : {};
    Object.keys(map).forEach(function (tid) {
      // The latest server card of an offline-capable ladder, for a reload
      // without the network (restoreRaddleOfflineProgress).
      var cardHtml = String(map[tid] || '');
      if (cardHtml.indexOf('data-offline-pack-url') !== -1 && cardHtml.indexOf('data-offline-assembled') === -1) {
        saveRaddleOffline(tid, { card: cardHtml });
      }
      // If the player already edited the rejected answer, preserve that draft
      // rather than restoring the originally submitted value after a WS update.
      captureEditedOrdinaryAnswer(tid);
      activeRaddleInputs[tid] = captureActiveRaddleInput(tid);
      activeOrdinaryInputs[tid] = captureActiveOrdinaryInput(tid) || takeHintDraft(tid);
      activeReplacements[tid] = captureActiveReplacements(tid);
      var current = document.getElementById('prop-attempts-' + tid);
      if (!current) return;
      var highlighted = current.querySelector('.new-attempts__row--just-submitted');
      try {
        reopenAttempts[tid] = {
          open: current.matches(':popover-open'),
          attemptId: highlighted ? highlighted.getAttribute('data-attempt-id') : null,
        };
      } catch (err) {
        reopenAttempts[tid] = { open: false, attemptId: null };
      }
    });
    preservePageScroll(function () {
      Object.keys(map).forEach(function (tid) {
        var html = map[tid];
        var el = document.getElementById('new-task-' + tid);
        if (!el || !html) return;
        handledCount += 1;
        if (incomingRaddleIsOlder(el, html) || incomingSaladDropsSolved(el, html)) return;
        var saladRoot = el.querySelector('[data-word-salad-root]');
        if (saladRoot && typeof saladRoot.__isTracingWordSalad === 'function' && saladRoot.__isTracingWordSalad()) {
          deferSaladCard(tid, html);
          return;
        }
        delete deferredSaladCards[tid];
        if (remote && saladRoot && typeof saladRoot.__keepWordSaladSelection === 'function') {
          saladRoot.__keepWordSaladSelection();
        }
        html = staggerNewlySolvedRaddleRows(el, html);
        // A lone card is rendered without its neighbours; keep the board's
        // «starts a new item» mark (the wider gap above it).
        var itemStart = el.classList.contains('new-taskcard--item-start');
        el.outerHTML = html;
        var fresh = document.getElementById('new-task-' + tid);
        if (fresh) {
          if (itemStart) fresh.classList.add('new-taskcard--item-start');
          if (window.InterovesPageCsrf) window.InterovesPageCsrf.stampRoot(fresh);
          initReplacementsLinesStorage(fresh);
          if (typeof initReplacementsLinesUi === 'function') initReplacementsLinesUi(fresh);
          if (typeof initRaddleUi === 'function') initRaddleUi(fresh);
          if (typeof initWordSalad === 'function') initWordSalad(fresh);
          if (typeof window.initGridPuzzle === 'function') window.initGridPuzzle(fresh);
          if (typeof initAttemptsPopovers === 'function') initAttemptsPopovers(fresh);
          restoreOrdinaryWrongFeedback(tid);
          restoreActiveRaddleInput(tid, activeRaddleInputs[tid]);
          restoreActiveOrdinaryInput(fresh, activeOrdinaryInputs[tid]);
          if (reopenAttempts[tid] && reopenAttempts[tid].open) {
            openAttemptsPopoverForTask(tid, reopenAttempts[tid].attemptId);
          }
        }
      });
      if (window.InterovesTaskHints) window.InterovesTaskHints.restoreOpen(openHints);
      document.querySelectorAll('input.new-anon-key-field').forEach(function (inp) {
        inp.value = anonKey;
      });
      applyHideSolved();
      Object.keys(activeReplacements).forEach(function (tid) {
        restoreActiveReplacements(tid, activeReplacements[tid]);
      });
      window.InterovesTaskVotes.sync();
    });
    return handledCount;
  }
  window.applyNewUiTaskHtml = applyNewUiTaskHtml;

  document.querySelectorAll('[data-hide-solved-toggle]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      try {
        var cur = localStorage.getItem(HIDE_KEY) === '1';
        (window.interovesSharedPrefs || localStorage).setItem(HIDE_KEY, cur ? '0' : '1');
      } catch (e) {}
      applyHideSolved();
    });
  });
  applyHideSolved();

  document.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest ? e.target.closest('[data-hints-toggle]') : null;
    if (!btn) return;
    var taskId = btn.getAttribute('data-task-id');
    if (!taskId || !window.InterovesTaskHints) return;
    var opening = !window.InterovesTaskHints.isOpen(taskId);
    window.InterovesTaskHints.setOpen(taskId, opening, { scroll: opening });
  }, true);

  // If we came back after taking a hint, keep that hints section open.
  (function openHintsFromQuery() {
    var taskId = '';
    var hintNumber = '';
    try {
      var u = new URL(window.location.href);
      taskId = u.searchParams.get('hints_open') || '';
      hintNumber = u.searchParams.get('hint_number') || '';
      if (!taskId) return;
      // Clear param for nice URLs
      u.searchParams.delete('hints_open');
      u.searchParams.delete('hint_number');
      window.history.replaceState({}, '', u.toString());
    } catch (e) {}
    if (!taskId || !window.InterovesTaskHints) return;
    window.InterovesTaskHints.setOpen(taskId, true, { scroll: true, hintNumber: hintNumber });
  })();

  // Wall: click tiles & submit explanation forms (no jQuery here)
  function wallCsrf() {
    return csrf();
  }
  function postWall(taskId, params, csrfToken) {
    params.set('anon_key', anonKey);
    params.set('game_id', PAGE.gameId);
    if (window.InterovesPageCsrf) window.InterovesPageCsrf.stampParams(params, csrfToken);
    else if (csrfToken) params.set('csrfmiddlewaretoken', csrfToken);
    var context = gameplayContextForTask(taskId);
    if (context) params.set('gameplay_context', context);
    return fetchWithTimeout('/send_attempt/' + taskId + '/', {
      method: 'POST',
      headers: {
        'X-Requested-With': 'XMLHttpRequest',
        'X-CSRFToken': csrfToken,
        'X-Interoves-Play-Mode': playMode,
        'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
      },
      body: params.toString(),
      credentials: 'same-origin',
    }, ANSWER_FETCH_TIMEOUT_MS).then(parseFetchJson);
  }

  function wallMessage(fromEl) {
    var card = fromEl && fromEl.closest ? fromEl.closest('.new-taskcard') : null;
    return card ? card.querySelector('[data-wall-message]') : null;
  }

  function wallErrorText(data) {
    var status = data && data.status;
    if (status === 'duplicate') return 'Такая попытка уже отправлялась.';
    if (status === 'attempt_limit_exceeded') return T('Попытки закончились.');
    if (status === 'invalid_form') return 'Не удалось отправить: проверьте выбранные слова или объяснение.';
    if (status === 'empty') return 'Введите объяснение категории.';
    if (status === 'no_access') return T('Нет доступа к отправке.');
    if (status === 'no_team') return T('Для командного режима нужна команда.');
    if (status === 'no_profile') return T('Нужно заполнить профиль.');
    if (status === 'no_anon') return T('Не удалось отправить ответ. Обновите страницу и попробуйте ещё раз.');
    return 'Не удалось отправить попытку.';
  }

  function applyWallAttemptResponse(data, taskId, msg) {
    if (!data || data.status !== 'ok') {
      if (msg) msg.textContent = wallErrorText(data);
      if (data && data.status === 'duplicate') {
        openAttemptsPopoverForTask(taskId, data.attempt_id);
      }
      return false;
    }
    flushAnalyticsEvents(data);
    if (data.update_task_html_new && typeof applyNewUiTaskHtml === 'function') {
      if (!applyNewUiTaskHtml(data.update_task_html_new)) {
        window.location.reload();
        return false;
      }
      if (shouldShowOrdinaryAttemptFeedback(data.attempt_status)) {
        openAttemptsPopoverForTask(taskId, data.attempt_id);
      }
    } else {
      if (shouldShowOrdinaryAttemptFeedback(data.attempt_status)) {
        rememberAttemptsPopoverAfterReload(taskId, data.attempt_id, '', data.attempt_status);
      }
      window.location.reload();
    }
    return true;
  }

  document.addEventListener('click', function (e) {
    var tile = e.target && e.target.closest ? e.target.closest('.wall-tile-not-guessed') : null;
    if (!tile) return;
    // Не выделять клетку при клике по мини-плееру / кнопке с аудио внутри плитки
    if (e.target && e.target.closest && e.target.closest('.audio-player-link, [audio-url]')) return;
    var wall = tile.closest('.wall-tiles');
    if (!wall) return;
    var wallRoot = wall.closest('.wall');
    if (wallRoot && wallRoot.dataset.submitting === '1') return;
    if (tile.classList.contains('wall-tile-stop-guessing')) return;
    tile.classList.toggle('wall-tile-selected');

    var taskIdEl = wall.querySelector('.attempt-task-id');
    var nWordsEl = wall.querySelector('.n-words-in-category');
    if (!taskIdEl || !nWordsEl) return;
    var taskId = taskIdEl.value;
    var nWords = parseInt(nWordsEl.value || '0', 10) || 0;

    var selected = wall.querySelectorAll('.wall-tile-selected .wall-tile-text');
    if (selected.length !== nWords) return;

    var words = [];
    selected.forEach(function (inp) { words.push(inp.value); });
    words.sort();
    var params = new URLSearchParams();
    words.forEach(function (w) { params.append('words[]', w); });
    params.set('stage', 'cat_words');
    var msg = wallMessage(wall);
    if (wallRoot) wallRoot.dataset.submitting = '1';
    if (msg) msg.textContent = T('Проверяем…');
    postWall(taskId, params, wallCsrf()).then(function (data) {
      if (wallRoot) wallRoot.dataset.submitting = '0';
      applyWallAttemptResponse(data, taskId, msg);
    }).catch(function (err) {
      if (wallRoot) wallRoot.dataset.submitting = '0';
      if (msg) {
        msg.textContent = (err && err.httpStatus === 403)
          ? T('Сессия устарела. Обновите страницу.')
          : 'Ошибка сети. Выбор сохранён — попробуйте ещё раз.';
      }
    });
  }, true);

  document.addEventListener('submit', function (e) {
    var form = e.target && e.target.closest ? e.target.closest('form.wall-attempt-form') : null;
    if (!form) return;
    e.preventDefault();
    if (form.dataset.submitting === '1') return;
    var taskIdEl = form.querySelector('.attempt-task-id');
    if (!taskIdEl) return;
    var taskId = taskIdEl.value;
    var submit = form.querySelector('[type="submit"]');
    var msg = wallMessage(form);
    form.dataset.submitting = '1';
    if (submit) submit.disabled = true;
    if (msg) msg.textContent = T('Проверяем…');
    postWall(taskId, new URLSearchParams(new FormData(form)), wallCsrf()).then(function (data) {
      form.dataset.submitting = '0';
      if (submit) submit.disabled = false;
      applyWallAttemptResponse(data, taskId, msg);
    }).catch(function (err) {
      form.dataset.submitting = '0';
      if (submit) submit.disabled = false;
      if (msg) {
        msg.textContent = (err && err.httpStatus === 403)
          ? T('Сессия устарела. Обновите страницу.')
          : 'Ошибка сети. Текст сохранён — попробуйте ещё раз.';
      }
    });
  }, true);

  // Last in the file: restoring swaps the card through applyNewUiTaskHtml,
  // which reads values set further down than the Ladder code (from 2026-11-12
  // deferredSaladCards was still undefined there). A throw at that point also
  // skipped every handler bound below it, so a click on a word no longer moved
  // the highlighted pair. A failed restore now leaves the server card in place.
  document.querySelectorAll('.new-raddle-task[data-offline-pack-url]').forEach(function (taskRoot) {
    try {
      withRaddleSource('init', function () { restoreRaddleOfflineProgress(taskRoot); });
    } catch (err) {
      reportRaddleOffline('restore_failed', {
        task_id: taskRoot.getAttribute('data-task-id'), error: String((err && err.message) || err),
      });
    }
  });
})();
