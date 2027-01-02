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
assert.strictEqual(P.syllableProblem('больница', 2), 'Нужно два слога, а здесь три');
assert.strictEqual(P.syllableProblem('гном', 2), 'Нужно два слога, а здесь один');
assert.strictEqual(P.syllableProblem('электричество', 2), 'Нужно два слога, а здесь пять');
// Not Russian letters: the server answers as usual.
assert.strictEqual(P.syllableProblem('', 2), '');
assert.strictEqual(P.syllableProblem('123', 2), '');
// Latin ending: English syllables are not counted by vowels.
assert.strictEqual(P.syllableProblem('my love', 2), '');
assert.strictEqual(P.syllableProblem('я ok', 2), '');
// Ответ на две строки: «у нас сегодня тут биоло / гия».
assert.strictEqual(P.splitProblem('биоло', 'гия', 3, 2), '');
assert.strictEqual(P.splitProblem('биолог', 'ия', 3, 2), '');
assert.strictEqual(P.splitProblem('биология', '', 3, 2), 'Последние два слога напишите в четвёртой строке');
assert.strictEqual(P.splitProblem('био', 'логия', 3, 2), 'В третьей строке нужно три слога, а здесь два');
assert.strictEqual(P.splitProblem('био', 'гия', 1, 2), 'В третьей строке нужен один слог, а здесь два');
assert.strictEqual(P.splitProblem('биоло', 'я', 3, 2), 'В последней строке нужно два слога, а здесь один');
assert.strictEqual(P.splitProblem('', 'гия', 3, 2), 'Напишите конец третьей строки');
assert.strictEqual(P.splitProblem('биоло', '', 3, 2), 'Напишите последнюю строку');
assert.strictEqual(P.splitProblem('my', 'love', 0, 2), '');
assert.strictEqual(P.joinParts(' биоло', 'гия '), 'биоло / гия');
assert.strictEqual(P.joinParts('', ''), '');
assert.deepStrictEqual(P.splitParts('биоло / гия'), ['биоло', 'гия']);
assert.deepStrictEqual(P.splitParts('биология'), ['биология', '']);
console.log('poroshok.test.js: ok');
