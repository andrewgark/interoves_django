'use strict';

var assert = require('assert');
require('./word_salad_grid_editor.js');
var Editor = global.WordSaladGridEditor;

function FakeElement(tagName) {
  this.tagName = tagName;
  this.children = [];
  this.listeners = {};
  this.dataset = {};
  this.classList = {
    add: function () {},
    toggle: function () {}
  };
}
FakeElement.prototype.appendChild = function (child) {
  this.children.push(child);
  return child;
};
FakeElement.prototype.addEventListener = function (name, handler) {
  this.listeners[name] = handler;
};
FakeElement.prototype.removeEventListener = function () {};
FakeElement.prototype.setAttribute = function () {};
FakeElement.prototype.focus = function () {};
FakeElement.prototype.select = function () {};
Object.defineProperty(FakeElement.prototype, 'innerHTML', {
  get: function () { return ''; },
  set: function () { this.children = []; }
});

global.document = {
  createElement: function (tagName) { return new FakeElement(tagName); }
};

var editorHost = new FakeElement('div');
var editorApi = Editor.mount(editorHost, { grid: 'A B C D\nE F G H\nI J K L\nM N O P' });
var editorControls = editorHost.children[1].children;
assert.strictEqual(editorControls.length, 4);
editorControls[0].listeners.click();
assert.strictEqual(editorApi.getGridText(), 'M I E A\nN J F B\nO K G C\nP L H D');
editorApi.setDisabled(true);
assert.ok(editorControls.every(function (button) { return button.disabled; }));
editorApi.destroy();

// Typing into a cell: what was typed replaces the old letter (a phone tap
// leaves the caret after it), several letters spread over the next cells.
assert.deepStrictEqual(Editor.typedLetters('к', 'к'), ['К']);
assert.deepStrictEqual(Editor.typedLetters('Ак', 'к'), ['К'], 'a filled cell takes the new letter');
assert.deepStrictEqual(Editor.typedLetters('кА', 'к'), ['К'], 'caret before the old letter too');
assert.deepStrictEqual(Editor.typedLetters('кот', 'кот'), ['К', 'О', 'Т'], 'a composed word spreads');
assert.deepStrictEqual(Editor.typedLetters('Акот', 'кот'), ['К', 'О', 'Т']);
assert.deepStrictEqual(Editor.typedLetters('', null), [], 'Backspace empties the cell');
assert.deepStrictEqual(Editor.typedLetters('ё', 'ё'), ['Е']);

(function () {
  var host = new FakeElement('div');
  var api = Editor.mount(host, { grid: 'A B C D\nE F G H\nI J K L\nM N O P' });
  var cells = [];
  host.children[0].children.forEach(function (row) { cells = cells.concat(row.children); });
  assert.strictEqual(cells.length, 16);
  // A filled cell gets a new letter typed after the old one.
  cells[0].value = 'AZ';
  cells[0].listeners.input({ target: cells[0], data: 'z', isComposing: false });
  assert.strictEqual(api.getGrid()[0], 'Z');
  // Mid-composition nothing is rewritten; compositionend places the word.
  cells[4].listeners.compositionstart({ target: cells[4] });
  cells[4].value = 'Eкот';
  cells[4].listeners.input({ target: cells[4], data: 'кот', isComposing: true });
  assert.strictEqual(cells[4].value, 'Eкот');
  cells[4].listeners.compositionend({ target: cells[4], data: 'кот' });
  assert.deepStrictEqual(api.getGrid().slice(4, 8), ['К', 'О', 'Т', 'H']);
  // Never past the last cell.
  cells[15].value = 'Pлес';
  cells[15].listeners.input({ target: cells[15], data: 'лес', isComposing: false });
  assert.strictEqual(api.getGrid()[15], 'Л');
  api.destroy();
})();

assert.strictEqual(Editor.normalizeWord('ёлка'), 'ЕЛКА');
assert.strictEqual(Editor.normalizeWord('Ту-154'), 'ТУ154');
var digitsValid = Editor.validateLive(
  '1 2 3 4\n8 7 6 5\n9 0 А Б\nГ В Д Е',
  '1234567890АБВГДЕ'
);
assert.strictEqual(digitsValid.ok, false);
assert.deepStrictEqual(digitsValid.missingWords, ['1234567890АБВГДЕ']);
var digitsGrid = Editor.validateLive(
  '1 2 3 4\n8 7 6 5\n9 0 А Б\nЕ Д Г В',
  '1234567890АБВГДЕ'
);
assert.strictEqual(digitsGrid.ok, true, digitsGrid.errors.join('; '));
assert.deepStrictEqual(
  Editor.parseGrid('B C D E\nI H G F\nJ K L M\nQ P O N'),
  ['B', 'C', 'D', 'E', 'I', 'H', 'G', 'F', 'J', 'K', 'L', 'M', 'Q', 'P', 'O', 'N']
);
assert.strictEqual(
  Editor.formatGridText(['B', 'C', 'D', 'E', 'I', 'H', 'G', 'F', 'J', 'K', 'L', 'M', 'Q', 'P', 'O', 'N']),
  'B C D E\nI H G F\nJ K L M\nQ P O N'
);
assert.strictEqual(
  Editor.formatGridText(Editor.transformGrid('A B C D\nE F G H\nI J K L\nM N O P', 'rotate-clockwise')),
  'M I E A\nN J F B\nO K G C\nP L H D'
);
assert.strictEqual(
  Editor.formatGridText(Editor.transformGrid('A B C D\nE F G H\nI J K L\nM N O P', 'rotate-counterclockwise')),
  'D H L P\nC G K O\nB F J N\nA E I M'
);
assert.strictEqual(
  Editor.formatGridText(Editor.transformGrid('A B C D\nE F G H\nI J K L\nM N O P', 'flip-horizontal')),
  'D C B A\nH G F E\nL K J I\nP O N M'
);
assert.strictEqual(
  Editor.formatGridText(Editor.transformGrid('A B C D\nE F G H\nI J K L\nM N O P', 'flip-vertical')),
  'M N O P\nI J K L\nE F G H\nA B C D'
);

var valid = Editor.validateLive(
  'B C D E\nI H G F\nJ K L M\nQ P O N',
  'BCDEFGHIJKLMNOPQ'
);
assert.strictEqual(valid.ok, true, valid.errors.join('; '));
assert.deepStrictEqual(valid.missingWords, []);
assert.deepStrictEqual(valid.removableCells, []);

var missing = Editor.validateLive(
  'A B C D\nH G F E\nI J K L\nP O N M',
  'XYZ'
);
assert.strictEqual(missing.ok, false);
assert.ok(missing.missingWords.indexOf('XYZ') >= 0);

var removable = Editor.validateLive(
  'A B C D\nH G F E\nI J K L\nP O N M',
  'ABCD'
);
assert.strictEqual(removable.ok, false);
assert.ok(removable.removableCells.length > 0);
assert.ok(removable.errors[0].indexOf('можно убрать') >= 0);

var overlap = Editor.validateLive(
  'A B C D\nH G F E\nI J K L\nP O N M',
  'ABCDEFGHIJKLMNOP',
  'ABCDEFGHIJKLMNOP'
);
assert.strictEqual(overlap.ok, false);
assert.ok(overlap.errors[0].indexOf('совпадать') >= 0);

var rareOk = Editor.validateLive(
  'A B C D\nH G F E\nI J K L\nP O N M',
  'ABCDEFGHIJKLMNOP',
  'ABCD'
);
assert.strictEqual(rareOk.ok, true, rareOk.errors.join('; '));

var nearOk = Editor.validateLive(
  'A B C D\nH G F E\nI J K L\nP O N M',
  'ABCDEFGHIJKLMNOP',
  'ABC',
  'ABCD'
);
assert.strictEqual(nearOk.ok, true, nearOk.errors.join('; '));

var nearOverlap = Editor.validateLive(
  'A B C D\nH G F E\nI J K L\nP O N M',
  'ABCDEFGHIJKLMNOP',
  '',
  'ABCDEFGHIJKLMNOP'
);
assert.ok(nearOverlap.errors[0].indexOf('«Почти ответ» не должно совпадать') >= 0);

var nearAndRare = Editor.validateLive(
  'A B C D\nH G F E\nI J K L\nP O N M',
  'ABCDEFGHIJKLMNOP',
  'ABCD',
  'ABCD'
);
assert.ok(nearAndRare.errors[0].indexOf('одновременно') >= 0);

var nearMissing = Editor.validateLive(
  'A B C D\nH G F E\nI J K L\nP O N M',
  'ABCDEFGHIJKLMNOP',
  '',
  'AP'
);
assert.deepStrictEqual(nearMissing.missingWords, ['AP']);

assert.ok(Editor.findPaths(
  Editor.parseGrid('B C D E\nI H G F\nJ K L M\nQ P O N'),
  'BCDE',
  null,
  1
).length >= 1);

console.log('word_salad_grid_editor.test.js ok');
