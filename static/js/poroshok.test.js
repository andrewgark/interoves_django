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
// Ответ на две строки: «мы узнаем что есть орфоэ / пия».
assert.strictEqual(P.splitProblem('орфоэ', 'пия', 3, 2), '');
assert.strictEqual(P.splitProblem('орфоэп', 'ия', 3, 2), '');
assert.strictEqual(P.splitProblem('орфоэпия', '', 3, 2), 'Последние два слога напишите в четвёртой строке');
assert.strictEqual(P.splitProblem('орфо', 'эпия', 3, 2), 'В третьей строке нужно 3 слога, а здесь 2');
assert.strictEqual(P.splitProblem('орфо', 'пия', 1, 2), 'В третьей строке нужен 1 слог, а здесь 2');
assert.strictEqual(P.splitProblem('орфоэ', 'я', 3, 2), 'В последней строке нужно два слога, а здесь 1');
assert.strictEqual(P.splitProblem('', 'пия', 3, 2), 'Напишите конец третьей строки');
assert.strictEqual(P.splitProblem('орфоэ', '', 3, 2), 'Напишите последнюю строку');
assert.strictEqual(P.splitProblem('my', 'love', 0, 2), '');
assert.strictEqual(P.joinParts(' орфоэ', 'пия '), 'орфоэ / пия');
assert.strictEqual(P.joinParts('', ''), '');
assert.deepStrictEqual(P.splitParts('орфоэ / пия'), ['орфоэ', 'пия']);
assert.deepStrictEqual(P.splitParts('орфоэпия'), ['орфоэпия', '']);
console.log('poroshok.test.js: ok');
