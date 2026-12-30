/**
 * Порошки: поле последней строки на странице дня.
 *
 * Форма ответа с data-poroshok-syllables="2" (games.daily.catalog.poroshki,
 * task-default.html) до отправки считает слоги по гласным: если их не два,
 * попытка не уходит, а под полем видно «Нужно два слога, а здесь 3».
 * Редактор выключает проверку у дня, где гласных в записи не столько, сколько
 * слогов. Поле получает подсказку «два слога», пока первая подсказка не
 * превратила его в клетки букв (answer_mask.js).
 * Локальная проверка: node static/js/poroshok.test.js
 */
(function (global) {
  'use strict';

  var VOWELS = 'аеёиоуыэюя';
  var FORM = 'form.new-attempt-form--poem';
  var FIELD = 'input[name="text"]:not([type="hidden"])';

  function syllables(text) {
    var count = 0;
    var lower = String(text || '').toLowerCase();
    for (var i = 0; i < lower.length; i++) {
      if (VOWELS.indexOf(lower.charAt(i)) !== -1) count++;
    }
    return count;
  }

  function syllablesWord(n) {
    var mod10 = n % 10;
    var mod100 = n % 100;
    if (mod10 === 1 && mod100 !== 11) return 'слог';
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return 'слога';
    return 'слогов';
  }

  /** Текст под полем, если ответ отправлять не нужно, иначе ''. */
  function syllableProblem(text, wanted) {
    // Latin endings («ok», «my love») are not counted: English vowels are not syllables.
    if (!/[а-яё]/i.test(String(text || '')) || /[a-z]/i.test(String(text || ''))) return '';
    var n = syllables(text);
    if (n === wanted) return '';
    return 'Нужно два слога, а здесь ' + n + ' ' + syllablesWord(n);
  }

  function decorate(root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll(FORM + ' ' + FIELD).forEach(function (input) {
      // After «сколько букв» the field is cells (answer_mask.js): its placeholder is the mask.
      if (input.form && input.form.hasAttribute('data-answer-format')) return;
      // Instead of the generic «Ответ»: the fourth line is always two syllables.
      input.setAttribute('placeholder', 'два слога');
      if (!input.getAttribute('aria-label')) input.setAttribute('aria-label', 'Последняя строка, два слога');
    });
  }

  function onSubmit(event) {
    var form = event.target && event.target.closest ? event.target.closest(FORM) : null;
    if (!form) return;
    var wanted = parseInt(form.getAttribute('data-poroshok-syllables') || '0', 10);
    var input = form.querySelector(FIELD);
    if (!wanted || !input) return;
    var problem = syllableProblem(input.value, wanted);
    if (!problem) return;
    // Before task_group_page.js: the attempt is not sent and not counted.
    event.preventDefault();
    event.stopImmediatePropagation();
    var msg = form.querySelector('.new-attempt-msg');
    if (msg) {
      msg.classList.remove('new-attempt-msg--wrong', 'new-attempt-msg--partial', 'new-attempt-msg--pending');
      msg.classList.add('new-attempt-msg--partial');
      msg.textContent = problem;
    }
    input.focus();
  }

  // «Ваша концовка тоже подходит?» после решения: свой вариант уходит админу.
  function onSuggest(event) {
    var form = event.target && event.target.closest ? event.target.closest('form[data-answer-suggest-form]') : null;
    if (!form) return;
    event.preventDefault();
    var msg = form.querySelector('.answer-suggest__msg');
    var button = form.querySelector('button[type="submit"]');
    var field = function (name) {
      var input = form.querySelector('[name="' + name + '"]');
      return input ? input.value : '';
    };
    var csrf = global.InterovesPageCsrf && global.InterovesPageCsrf.pageToken ? global.InterovesPageCsrf.pageToken() : '';
    if (button) button.disabled = true;
    fetch(form.getAttribute('action'), {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf || '' },
      body: JSON.stringify({
        text: field('text'), comment: field('comment'), gameplay_context: field('gameplay_context'),
      }),
    }).then(function (response) {
      return response.json().catch(function () { return { ok: false, error: 'Не получилось, попробуйте ещё раз' }; });
    }).then(function (data) {
      if (msg) msg.textContent = data.ok ? data.message : (data.error || 'Не получилось, попробуйте ещё раз');
      form.classList.toggle('answer-suggest__form--sent', !!data.ok);
      if (data.ok) form.reset();
    }).catch(function () {
      if (msg) msg.textContent = 'Не получилось, попробуйте ещё раз';
    }).then(function () {
      if (button) button.disabled = false;
    });
  }

  global.Poroshok = { syllables: syllables, syllableProblem: syllableProblem };

  if (typeof document === 'undefined') return;
  global.addEventListener('submit', onSubmit, true);
  global.addEventListener('submit', onSuggest);
  function start() {
    decorate(document);
    // Карточка перерисовывается после каждого ответа и подсказки.
    if (global.MutationObserver) {
      new global.MutationObserver(function (records) {
        records.forEach(function (record) {
          record.addedNodes.forEach(function (node) { if (node.nodeType === 1) decorate(node); });
        });
      }).observe(document.body, { childList: true, subtree: true });
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})(typeof window !== 'undefined' ? window : globalThis);
