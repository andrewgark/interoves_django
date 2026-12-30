// node static/js/poroshok.test.js
'use strict';
var assert = require('assert');
require('./poroshok.js');
var P = globalThis.Poroshok;

assert.strictEqual(P.syllables('врачи'), 2);
assert.strictEqual(P.syllables('Е Ё'), 2);
assert.strictEqual(P.syllables('льтаплан'), 2);
assert.strictEqual(P.syllableProblem('спортзал', 2), '');
assert.strictEqual(P.syllableProblem('апчхи', 2), '');
assert.strictEqual(P.syllableProblem('больница', 2), 'Нужно два слога, а здесь 3 слога');
assert.strictEqual(P.syllableProblem('гном', 2), 'Нужно два слога, а здесь 1 слог');
assert.strictEqual(P.syllableProblem('электричество', 2), 'Нужно два слога, а здесь 5 слогов');
// Not Russian letters: the server answers as usual.
assert.strictEqual(P.syllableProblem('', 2), '');
assert.strictEqual(P.syllableProblem('123', 2), '');
// Latin ending: English syllables are not counted by vowels.
assert.strictEqual(P.syllableProblem('my love', 2), '');
assert.strictEqual(P.syllableProblem('я ok', 2), '');
console.log('poroshok.test.js: ok');
