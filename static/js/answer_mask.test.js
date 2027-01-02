'use strict';

// node static/js/answer_mask.test.js
var assert = require('assert');
require('./imask.min.js');
require('./raddle_masked_input.js');
require('./answer_mask.js');
require('./cryptic_preview_check.js');

var A = global.AnswerMask;
var M = global.RaddleMaskedInput;

function testAFullMaskWaitsForCheck() {
  // A typo in the last letter must not cost an attempt: only «Проверить» or
  // Enter sends the answer, the mask has no auto-check.
  assert.strictEqual(A.autoCheck, undefined);
}

function fakeCheck() {
  return { className: '', innerHTML: '' };
}

function testPreviewCheck() {
  var R = global.CrypticPreviewCheck.render;
  var check = fakeCheck();
  R(check, { empty: true, answer_error: null }, 'пусто');
  assert.strictEqual(check.className, 'cx-check');
  assert.strictEqual(check.innerHTML, 'пусто');

  R(check, { errors: [], warnings: ['w<1>'], answer: 'КЛОП' }, '');
  assert.strictEqual(check.className, 'cx-check cx-check--ok');
  assert.ok(check.innerHTML.indexOf('Формула даёт КЛОП') !== -1);
  assert.ok(check.innerHTML.indexOf('w&lt;1&gt;') !== -1);

  R(check, { errors: ['<b>'], warnings: [] }, '');
  assert.strictEqual(check.className, 'cx-check cx-check--err');
  assert.ok(check.innerHTML.indexOf('&lt;b&gt;') !== -1);

  // A mask that does not fit the answer is an error even with a good breakdown.
  R(check, { errors: [], warnings: [], answer: 'КЛОП', answer_error: 'В маске (5) букв 5, а в ответе 4' }, '');
  assert.strictEqual(check.className, 'cx-check cx-check--err');
  assert.ok(check.innerHTML.indexOf('В маске (5)') !== -1);
  assert.ok(check.innerHTML.indexOf('Формула даёт КЛОП') !== -1);
  R(check, { empty: true, answer_error: 'В ответе могут быть только русские буквы' }, 'пусто');
  assert.strictEqual(check.className, 'cx-check cx-check--err');
}

function testStackedWhenCellsWouldShrinkBelow15px() {
  // Phone row 294px: «Проверить» + 💡 + gaps take 165px.
  assert.strictEqual(A.stacked(294, 165, 10), true);
  assert.strictEqual(A.stacked(294, 120, 10), false);  // only «Проверить»
  assert.strictEqual(A.stacked(294, 165, 5), false);
  assert.strictEqual(A.stacked(0, 165, 5), null);  // not laid out yet
}

function testAnAnswerOnTwoLinesHasTwoMasks() {
  assert.deepStrictEqual(A.splitMask('##### / ###', 'БИОЛОГ'), [
    { format: '#####', letters: 'БИОЛО' }, { format: '###', letters: 'Г' },
  ]);
}

function testOpenedLettersStayInFront() {
  assert.strictEqual(M.keepOpened('', 'КОТ'), 'КОТ');
  assert.strictEqual(M.keepOpened('КА', 'КАРТОН'), 'КАРТОН');
  assert.strictEqual(M.keepOpened('КА', 'КРТОН'), 'КАРТОН');  // А deleted
  assert.strictEqual(M.keepOpened('КА', 'ХКАРТОН'), 'КАРТОН');  // typed before
  assert.strictEqual(M.keepOpened('КА', 'Р'), 'КАР');  // all selected, Р typed
  assert.strictEqual(M.keepOpened('КА', ''), 'КА');
  // The hint corrects only its own cells of the draft.
  assert.strictEqual(M.placeOpened('КА', 'КОРТОН'), 'КАРТОН');
  assert.strictEqual(M.placeOpened('КА', ''), 'КА');
}

function testIncompleteAnswerIsNotSent() {
  assert.strictEqual(A.incompleteProblem(2, 9), 'Не хватает 7 букв');
  assert.strictEqual(A.incompleteProblem(8, 9), 'Не хватает 1 буквы');
  assert.strictEqual(A.incompleteProblem(9, 9), '');
  assert.strictEqual(A.incompleteProblem(0, 9), '');  // the server answers
}

testIncompleteAnswerIsNotSent();
testAnAnswerOnTwoLinesHasTwoMasks();
testOpenedLettersStayInFront();
testStackedWhenCellsWouldShrinkBelow15px();
testAFullMaskWaitsForCheck();
testPreviewCheck();

console.log('answer_mask.test.js: ok');
