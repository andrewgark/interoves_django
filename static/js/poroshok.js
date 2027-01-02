/**
 * Порошки: поле последней строки на странице дня.
 *
 * Форма ответа с data-poroshok-syllables="2" (games.daily.catalog.poroshki,
 * task-default.html) до отправки считает слоги по гласным: если их не два,
 * попытка не уходит, а под полем видно «Нужно два слога, а здесь три».
 * Редактор выключает проверку у дня, где гласных в записи не столько, сколько
 * слогов. Поле получает подсказку «два слога», пока первая подсказка не
 * превратила его в клетки букв (answer_mask.js).
 *
 * Ответ может начинаться в третьей строке (форма new-attempt-form--split): на
 * экране два поля data-poroshok-part — head и tail, а отправляется одно
 * спрятанное поле text со значением «биоло / гия». Остальная страница читает и
 * пишет только его: записанное значение само раскладывается по двум полям.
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

  var NUMBERS = ['ни одного', 'один', 'два', 'три', 'четыре', 'пять', 'шесть', 'семь', 'восемь', 'девять'];

  /** «два слога», «один слог»: словами, как в подписи последней строки. */
  function syllablesText(n) {
    return (NUMBERS[n] || n) + ' ' + syllablesWord(n);
  }

  /** Текст под полем, если ответ отправлять не нужно, иначе ''. */
  function syllableProblem(text, wanted) {
    // Latin endings («ok», «my love») are not counted: English vowels are not syllables.
    if (!/[а-яё]/i.test(String(text || '')) || /[a-z]/i.test(String(text || ''))) return '';
    var n = syllables(text);
    if (n === wanted) return '';
    return 'Нужно два слога, а здесь ' + (NUMBERS[n] || n);
  }

  // --- ответ на две строки ---

  function joinParts(head, tail) {
    head = String(head || '').trim();
    tail = String(tail || '').trim();
    return head || tail ? head + ' / ' + tail : '';
  }

  function splitParts(text) {
    text = String(text || '');
    var at = text.indexOf('/');
    if (at === -1) return [text.trim(), ''];
    return [text.slice(0, at).trim(), text.slice(at + 1).trim()];
  }

  /** Как syllableProblem, но по строкам; headWanted 0 — третью строку не считаем. */
  function splitProblem(head, tail, headWanted, tailWanted) {
    head = String(head || '').trim();
    tail = String(tail || '').trim();
    if (!head && !tail) return '';
    var inHead = syllables(head);
    if (headWanted && !tail && inHead === headWanted + tailWanted) {
      return 'Последние два слога напишите в четвёртой строке';
    }
    if (!head) return 'Напишите конец третьей строки';
    if (!tail) return 'Напишите последнюю строку';
    if (/[a-z]/i.test(head + tail)) return '';
    if (headWanted && inHead !== headWanted) {
      return 'В третьей строке ' + (syllablesWord(headWanted) === 'слог' ? 'нужен ' : 'нужно ') +
        syllablesText(headWanted) + ', а здесь ' + (NUMBERS[inHead] || inHead);
    }
    var inTail = syllables(tail);
    if (tailWanted && inTail !== tailWanted) return 'В последней строке нужно два слога, а здесь ' + (NUMBERS[inTail] || inTail);
    return '';
  }

  function part(form, name) {
    return form.querySelector('input[data-poroshok-part="' + name + '"]');
  }

  function writePart(input, text) {
    var masked = global.RaddleMaskedInput;
    if (input.getAttribute('data-answer-masked') === '1' && masked) masked.setLetters(input, text);
    else input.value = text;
  }

  // The field did not fit into the third line: indent it, or it looks like the fourth.
  function watchWrap(head) {
    var row = head.closest('.poroshok__gap-line');
    var text = row && row.querySelector('.poroshok__gap-text');
    if (!text || !global.ResizeObserver) return;
    var measure = function () {
      row.classList.remove('poroshok__gap-line--wrapped');
      // The field, or the cells around it (answer_mask.js).
      var field = text.nextElementSibling;
      var under = field.getBoundingClientRect().top >= text.getBoundingClientRect().bottom - 2;
      row.classList.toggle('poroshok__gap-line--wrapped', under);
    };
    measure();
    var resize = new global.ResizeObserver(measure);
    resize.observe(row);
    if (global.document.fonts && global.document.fonts.ready) global.document.fonts.ready.then(measure);
    if (typeof global.MutationObserver === 'function') {
      new global.MutationObserver(measure).observe(row, { childList: true });
    }
  }

  function mountSplit(form) {
    var head = part(form, 'head');
    var tail = part(form, 'tail');
    var real = form.querySelector(FIELD);
    if (!head || !tail || !real || real.getAttribute('data-poroshok-real') === '1') return;
    real.setAttribute('data-poroshok-real', '1');
    // Hidden and empty, a required field would block the form silently.
    real.required = false;
    real.setAttribute('tabindex', '-1');
    real.setAttribute('aria-hidden', 'true');
    var native = Object.getOwnPropertyDescriptor(global.HTMLInputElement.prototype, 'value');
    var collect = function () { native.set.call(real, joinParts(head.value, tail.value)); };
    // The page restores an answer by writing into «text»: show it in both lines.
    Object.defineProperty(real, 'value', {
      configurable: true,
      get: function () { return native.get.call(real); },
      set: function (text) {
        var parts = splitParts(text);
        writePart(head, parts[0]);
        writePart(tail, parts[1]);
        collect();
      },
    });
    real.focus = function (options) { (head.value && !tail.value ? tail : head).focus(options); };
    real.select = function () { head.focus(); head.select(); };
    if (native.get.call(real)) real.value = native.get.call(real);

    // Shown even when the day does not check syllables, like «два слога» below.
    var size = parseInt(head.getAttribute('data-poroshok-size') || '0', 10);
    if (!form.hasAttribute('data-answer-format')) {
      head.setAttribute('placeholder', size ? syllablesText(size) : '…');
      tail.setAttribute('placeholder', 'два слога');
    }
    watchWrap(head);
    if (size) {
      head.style.setProperty('--poroshok-syllables', String(size));
      head.setAttribute('aria-label', head.getAttribute('aria-label') + ', ' + syllablesText(size));
    }
    // On the form, not on the fields: the letter mask (IMask) has already
    // dropped extra letters and put the opened ones back.
    form.addEventListener('input', function (event) {
      if (event.target !== head && event.target !== tail) return;
      collect();
      if (event.target !== head) return;
      // All the cells of the third line are filled: on to the last one.
      var masked = global.RaddleMaskedInput;
      if (head.getAttribute('data-answer-masked') !== '1' || !masked) return;
      var full = masked.getLetters(head).length >= masked.slotCount(head.getAttribute('data-raddle-format') || '');
      if (full && head.selectionStart === head.value.length && !masked.getLetters(tail)) tail.focus();
    });
    head.addEventListener('keydown', function (event) {
      if (event.key !== 'Enter' || event.isComposing || tail.value.trim()) return;
      event.preventDefault();
      tail.focus();
    });
    tail.addEventListener('keydown', function (event) {
      if (event.key !== 'Backspace' || tail.value) return;
      event.preventDefault();
      head.focus();
      try { head.setSelectionRange(head.value.length, head.value.length); } catch (e) {}
    });
  }

  function decorate(root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll(FORM + '.new-attempt-form--split').forEach(mountSplit);
    root.querySelectorAll(FORM + ':not(.new-attempt-form--split) ' + FIELD).forEach(function (input) {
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
    var head = part(form, 'head');
    var tail = part(form, 'tail');
    // Half an answer on two lines is never sent, even without the syllable check.
    if (!input || (!wanted && !(head && tail))) return;
    var headWanted = head ? parseInt(head.getAttribute('data-poroshok-vowels') || '0', 10) : 0;
    var problem = head && tail
      ? splitProblem(head.value, tail.value, headWanted, wanted)
      : syllableProblem(input.value, wanted);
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
    if (head && tail) {
      var inTail = head.value.trim() && (!headWanted || syllables(head.value) === headWanted || problem.indexOf('Последние') === 0);
      (inTail ? tail : head).focus();
    } else input.focus();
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

  global.Poroshok = { decorate: decorate, syllables: syllables, syllableProblem: syllableProblem, splitProblem: splitProblem,
    joinParts: joinParts, splitParts: splitParts };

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
