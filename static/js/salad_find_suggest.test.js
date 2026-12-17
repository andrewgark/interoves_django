'use strict';

var assert = require('assert');
var Suggest = require('./salad_find_suggest.js');

(function testOptionsSkipTheCurrentCategory() {
  assert.deepStrictEqual(
    Suggest.optionsFor('rare').map(function (item) { return item.label; }),
    ['Находка не по теме', 'Почти ответ', 'Ответ']
  );
  assert.deepStrictEqual(
    Suggest.optionsFor('').map(function (item) { return item.accusative; }),
    ['Находку не по теме', 'Почти ответ', 'Находку вне зачёта', 'Ответ']
  );
})();

(function testCommentIsOneTrimmedLine() {
  assert.strictEqual(Suggest.cleanComment('  тоже\n по   теме  '), 'тоже по теме');
  assert.strictEqual(Suggest.cleanComment(null), '');
  assert.strictEqual(Suggest.cleanComment('я'.repeat(400)).length, 300);
})();

console.log('salad_find_suggest tests passed');
