const assert = require('assert');
const F = require('./split_answer_form.js');

for (const text of ['сины', 'апель / сины', '-пель / сины', '']) assert.strictEqual(F.join(F.parse(text)), text);
assert.deepStrictEqual(F.parse('-пель/сины'), { split: true, head: 'пель', glued: true, tail: 'сины' });
assert.strictEqual(F.join({ split: true, head: ' апель ', glued: false, tail: ' сины' }), 'апель / сины');
// Галочку сняли: остаётся только последняя строка.
assert.strictEqual(F.join({ split: false, head: 'апель', glued: true, tail: 'сины' }), 'сины');
console.log('split_answer_form: ok');
