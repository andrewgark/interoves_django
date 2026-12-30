/**
 * Confirmation shared by all player hint actions.
 * Russian point forms mirror games.templatetags.filters.ru_points_word.
 * Local check: node static/js/hint_confirm.test.js
 */
(function (global) {
  'use strict';

  function normalizeNumberString(value) {
    var text = String(value == null ? '' : value).trim().replace(',', '.');
    if (!text) return '0';
    if (text.indexOf('.') !== -1) {
      text = text.replace(/0+$/g, '').replace(/\.$/g, '');
    }
    return text || '0';
  }

  function pointsWord(value) {
    var text = normalizeNumberString(value);
    var number = Number(text);
    if (!isFinite(number)) return 'баллов';
    if (!Number.isInteger(number)) return 'балла';
    var absolute = Math.abs(number);
    var mod100 = absolute % 100;
    if (mod100 >= 11 && mod100 <= 14) return 'баллов';
    var mod10 = absolute % 10;
    if (mod10 === 1) return 'балл';
    if (mod10 >= 2 && mod10 <= 4) return 'балла';
    return 'баллов';
  }

  function message(value, explicitWord) {
    var amount = normalizeNumberString(value);
    var word = explicitWord || pointsWord(amount);
    var ui = global.interovesUi;
    if (ui && ui.isEnglish) {
      var penaltyWord = explicitWord || (Number(amount) === 1 ? 'point' : 'points');
      return amount + ' ' + penaltyWord + ' will be deducted. The task score will not drop below zero.';
    }
    return 'Снимется ' + amount + ' ' + word +
      '. Баллы за задание не опустятся ниже нуля.';
  }

  // «−0.5 балла»: the price of one choice.
  function price(value, explicitWord) {
    var amount = normalizeNumberString(value);
    if (Number(amount) === 0) return '0';
    var ui = global.interovesUi;
    var word = ui && ui.isEnglish
      ? (Number(amount) === 1 ? 'point' : 'points')
      : (explicitWord || pointsWord(amount));
    return '−' + amount + ' ' + word;
  }

  function floorNote() {
    var ui = global.interovesUi;
    return ui && ui.isEnglish
      ? 'The task score will not drop below zero.'
      : 'Баллы за задание не опустятся ниже нуля.';
  }

  // «Сейчас за слово 0.8 балла.»: what the word or the task is still worth.
  function pointsLeftNote(value, what) {
    if (value == null || value === '') return '';
    var amount = normalizeNumberString(value);
    var ui = global.interovesUi;
    if (ui && ui.isEnglish) {
      return 'This ' + (what === 'word' ? 'word' : 'task') + ' is worth ' + amount +
        (Number(amount) === 1 ? ' point' : ' points') + ' now. ';
    }
    return 'Сейчас за ' + (what === 'word' ? 'слово' : 'задание') + ' ' + amount + ' ' + pointsWord(amount) + '. ';
  }

  // Nothing left to lose: the hint is free, do not threaten with a penalty.
  function noPointsLeft(value) {
    return value != null && value !== '' && Number(normalizeNumberString(value)) === 0;
  }

  function freeNote() {
    var ui = global.interovesUi;
    return ui && ui.isEnglish
      ? 'No points are left for this task, so the hint costs nothing.'
      : 'Баллов за задание уже не осталось, подсказка ничего не снимет.';
  }

  function create(options) {
    options = options || {};
    var doc = options.document || global.document;
    var modal = doc && doc.getElementById(options.modalId || 'new-hint-confirm-modal');
    var text = doc && doc.getElementById(options.textId || 'new-hint-confirm-text');
    var title = doc && doc.getElementById(options.titleId || 'new-hint-confirm-title');
    var yesButton = modal && modal.querySelector('[data-hint-confirm-yes]');
    var choicesBox = modal && modal.querySelector('[data-hint-confirm-choices]');
    // «Сдаться» opens the same dialog with its own words; a hint restores them.
    var defaultTitle = title ? title.textContent : '';
    var defaultYes = yesButton ? yesButton.textContent : '';
    var pending = null;
    var trigger = null;
    var previousOverflow = '';

    function close(restoreFocus) {
      if (!modal) return;
      modal.setAttribute('hidden', '');
      modal.classList.remove('is-open');
      if (doc.body) doc.body.style.overflow = previousOverflow;
      pending = null;
      if (restoreFocus !== false && trigger && typeof trigger.focus === 'function') {
        try { trigger.focus({ preventScroll: true }); }
        catch (err) { try { trigger.focus(); } catch (ignored) {} }
      }
      trigger = null;
    }

    function confirmPending() {
      var callback = pending;
      close(false);
      if (typeof callback === 'function') callback();
    }

    // One button per hint, with its price; picking one takes it at once.
    function renderChoices(choices) {
      if (!choicesBox) return;
      choicesBox.textContent = '';
      choices.forEach(function (choice) {
        var button = doc.createElement('button');
        button.type = 'button';
        button.className = 'new-btn new-btn--ghost hint-choices__btn';
        var label = doc.createElement('span');
        label.textContent = choice.label;
        var cost = doc.createElement('span');
        cost.className = 'hint-choices__price';
        cost.textContent = price(choice.penalty, choice.pointsWord);
        button.appendChild(label);
        button.appendChild(cost);
        button.addEventListener('click', function () {
          pending = choice.onConfirm;
          confirmPending();
        });
        choicesBox.appendChild(button);
      });
      choicesBox.hidden = !choices.length;
      if (yesButton) yesButton.hidden = !!choices.length;
    }

    if (modal) {
      modal.querySelectorAll('[data-hint-confirm-close]').forEach(function (el) {
        el.addEventListener('click', function () { close(true); });
      });
      var yes = modal.querySelector('[data-hint-confirm-yes]');
      if (yes) yes.addEventListener('click', confirmPending);
      modal.addEventListener('keydown', function (event) {
        if (event.key !== 'Escape') return;
        event.preventDefault();
        close(true);
      });
    }

    return {
      open: function (params) {
        params = params || {};
        // ``choices``: [{label, penalty, pointsWord, onConfirm}], two or more.
        var choices = choicesBox && params.choices && params.choices.length > 1 ? params.choices : [];
        var copy = params.message && !choices.length ? params.message
          : !choices.length && params.pointsFor !== 'word' && noPointsLeft(params.pointsLeft) ? freeNote()
          : pointsLeftNote(params.pointsLeft, params.pointsFor) +
            (choices.length ? floorNote() : message(params.penalty, params.pointsWord));
        if (!modal || !text) {
          if (typeof global.confirm !== 'function' || global.confirm(copy)) {
            if (typeof params.onConfirm === 'function') params.onConfirm();
          }
          return;
        }
        pending = params.onConfirm;
        trigger = params.trigger || null;
        text.textContent = copy;
        if (title) title.textContent = params.title || defaultTitle;
        renderChoices(choices);
        if (yesButton) {
          yesButton.textContent = params.yesLabel || defaultYes;
          yesButton.classList.toggle('new-btn--danger', !!params.danger);
        }
        previousOverflow = doc.body ? doc.body.style.overflow : '';
        modal.removeAttribute('hidden');
        modal.classList.add('is-open');
        if (doc.body) doc.body.style.overflow = 'hidden';
        var first = choices.length ? choicesBox.querySelector('button') : yesButton;
        if (first) first.focus();
      },
      close: close,
    };
  }

  global.InterovesHintConfirm = {
    normalizeNumberString: normalizeNumberString,
    pointsWord: pointsWord,
    message: message,
    price: price,
    pointsLeftNote: pointsLeftNote,
    noPointsLeft: noPointsLeft,
    create: create,
  };
})(typeof window !== 'undefined' ? window : globalThis);
