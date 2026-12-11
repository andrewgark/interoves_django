var assert = require('assert');
var Feedback = require('./censorly_guess_feedback.js');

assert.strictEqual(
  Feedback.feedback({ status: 'duplicate', guess_word: 'кот' }, 'Кот'),
  'Слово «кот» уже вводили'
);
assert.strictEqual(
  Feedback.feedback({ status: 'already_open', guess_word: 'коты' }, 'Коты'),
  'Слово «коты» уже открыто'
);
assert.strictEqual(
  Feedback.feedback({ status: 'initially_open' }, 'и'),
  'Слово «и» уже открыто'
);
assert.strictEqual(
  Feedback.feedback({ status: 'invalid', error: 'Введите одно слово' }, '???'),
  'Введите одно слово'
);

// A rejected word comes back for fixing into an empty field.
['invalid', 'error'].forEach(function (status) {
  assert.strictEqual(Feedback.restoreValue(status, '', 'кот'), 'кот');
});
// Never over what the player typed while the guess was in flight.
assert.strictEqual(Feedback.restoreValue('invalid', 'го', 'кот'), null);
assert.strictEqual(Feedback.restoreValue('error', 'город', 'кот'), null);
// Taken words stay gone.
['hit', 'miss', 'won', 'duplicate', 'initially_open', 'already_open', 'limit'].forEach(function (status) {
  assert.strictEqual(Feedback.restoreValue(status, '', 'кот'), null);
});

assert.strictEqual(Feedback.shouldCloseKeyboard(true, ''), true);
assert.strictEqual(Feedback.shouldCloseKeyboard(true, 'го'), false);
assert.strictEqual(Feedback.shouldCloseKeyboard(false, ''), false);

console.log('censorly guess feedback tests passed');
