'use strict';

var assert = require('assert');
require('./new_tooltips.js');
var tips = global.InterovesTooltips;
var place = tips.computePlacement;

function rect(left, top, width, height) {
  return { left: left, top: top, right: left + width, bottom: top + height };
}
var phone = rect(0, 0, 390, 700);
var icon = rect(170, 300, 32, 32);

// Mouse and keyboard: below, centred on the element.
var p = place(icon, { width: 100, height: 30 }, phone, false);
assert.strictEqual(p.side, 'bottom');
assert.strictEqual(p.top, 342);
assert.strictEqual(p.left, 136);
assert.strictEqual(p.arrowX, 50);

// Touch: above, out from under the finger, and mostly to the left.
p = place(icon, { width: 100, height: 30 }, phone, true);
assert.strictEqual(p.side, 'top');
assert.strictEqual(p.top, 300 - 14 - 30);
assert.strictEqual(p.left, 186 - 70);
assert.strictEqual(p.arrowX, 70);

// Touch near the top edge: no room above, so below.
p = place(rect(350, 10, 32, 32), { width: 80, height: 30 }, phone, true);
assert.strictEqual(p.side, 'bottom');
assert.strictEqual(p.top, 56);
assert.strictEqual(p.left + 80, 390 - 8, 'kept inside the right edge');
assert.ok(p.arrowX > 40 && p.arrowX <= 80 - 12, 'arrow still points at the icon');

// Mouse near the bottom edge: above.
p = place(rect(10, 660, 32, 32), { width: 200, height: 50 }, phone, false);
assert.strictEqual(p.side, 'top');
assert.strictEqual(p.left, 8);
assert.strictEqual(p.arrowX, 18);

// Fits neither side: the roomier side, clamped into the view.
var short = rect(0, 0, 390, 200);
p = place(rect(100, 80, 32, 32), { width: 300, height: 150 }, short, false);
assert.strictEqual(p.side, 'over');
assert.strictEqual(p.top, 200 - 8 - 150);
assert.ok(p.top >= 8);

// Pinch-zoomed page: the visible area is the visual viewport, which may be
// offset; the tooltip stays inside it, not inside the whole layout viewport.
var zoomed = { left: 100, top: 200, right: 296, bottom: 563 };
p = place(rect(180, 300, 16, 16), { width: 180, height: 60 }, zoomed, true);
assert.ok(p.left >= 108 && p.left + 180 <= 288, 'inside horizontally: ' + p.left);
assert.ok(p.top >= 208 && p.top + 60 <= 555, 'inside vertically: ' + p.top);

// Wider than the view: starts at its left margin.
p = place(icon, { width: 500, height: 30 }, phone, false);
assert.strictEqual(p.left, 8);

assert.strictEqual(tips.touchHoldMs('Профиль'), 2500);
assert.strictEqual(tips.touchHoldMs(new Array(61).join('я')), 1500 + 60 * 60);
assert.strictEqual(tips.touchHoldMs(new Array(500).join('я')), 8000);

console.log('new_tooltips tests passed');
