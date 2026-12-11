(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.CensorlyGuessFeedback = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  function wordFrom(data, submittedWord) {
    return (data && data.guess_word) || submittedWord || '';
  }

  function feedback(data, submittedWord) {
    var word = wordFrom(data, submittedWord);
    if (data && data.status === 'duplicate') {
      return 'Слово «' + word + '» уже вводили';
    }
    if (data && (data.status === 'already_open' || data.status === 'initially_open')) {
      return 'Слово «' + word + '» уже открыто';
    }
    return (data && data.error) || 'Не удалось отправить';
  }

  // The field is emptied as the guess is sent, so the player can type the next
  // word while the server checks this one. A word the server did not take (a
  // typo, an error, no network) goes back for fixing, but only into an empty
  // field: whatever the player has typed meanwhile is never replaced.
  function restoreValue(status, currentValue, submittedValue) {
    if (status !== 'invalid' && status !== 'error') return null;
    if (String(currentValue || '') !== '') return null;
    return submittedValue || null;
  }

  // A found word closes the soft keyboard so the opened text is in view, unless
  // the player is already typing the next word.
  function shouldCloseKeyboard(hasRevealToShow, currentValue) {
    return !!hasRevealToShow && String(currentValue || '') === '';
  }

  return {
    feedback: feedback,
    restoreValue: restoreValue,
    shouldCloseKeyboard: shouldCloseKeyboard,
  };
}));
