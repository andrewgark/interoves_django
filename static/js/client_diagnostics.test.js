'use strict';

var assert = require('assert');
var create = require('./client_diagnostics.js');

var listeners = {};
var clock = 1000;
var fakeWindow = {
  addEventListener: function (name, fn) { listeners[name] = fn; },
  performance: { now: function () { return clock; } },
  location: { pathname: '/censorly/77/', hash: '#new-task-8171' },
  innerWidth: 390,
  innerHeight: 664,
  devicePixelRatio: 3,
  scrollY: 1200.4,
  visualViewport: { width: 390, height: 400, offsetTop: 0, scale: 1 },
  matchMedia: function () { return { matches: true }; },
  document: {
    visibilityState: 'visible',
    documentElement: {
      scrollHeight: 25000,
      getAttribute: function () { return '017b1736'; },
    },
  },
};

var api = create(fakeWindow);

// A resource load error has no message: not a JS error.
listeners.error({ target: {} });
assert.strictEqual(api.errors().length, 0);

listeners.error({
  message: 'TypeError: anchor is undefined',
  filename: 'https://interoves.com/static/js/censorly_play.js?v=017b1736',
  lineno: 702,
  colno: 7,
});
listeners.unhandledrejection({ reason: new Error('timeout') });
for (var i = 0; i < 6; i += 1) listeners.error({ message: 'later ' + i });
// Only the last five errors are kept.
assert.deepStrictEqual(api.errors().map(function (e) { return e.message; }),
  ['later 1', 'later 2', 'later 3', 'later 4', 'later 5']);

var fresh = create(fakeWindow);
listeners.error({
  message: 'TypeError: anchor is undefined',
  filename: 'https://interoves.com/static/releases/213cb0b985a1/js/censorly_play.js?v=017b1736',
  lineno: 702,
  colno: 7,
});
listeners.unhandledrejection({ reason: new Error('timeout') });
fresh.register('censorly', function () { return { nodes: 19432 }; });
fresh.register('broken', function () { throw new Error('no board'); });
clock = 42000;
var data = fresh.collect();

assert.deepStrictEqual(data.errors, [
  { kind: 'error', message: 'TypeError: anchor is undefined', ago_s: 41,
    source: '/static/js/censorly_play.js:702:7' },
  { kind: 'rejection', message: 'Error: timeout', ago_s: 41 },
]);
assert.strictEqual(data.page.path, '/censorly/77/#new-task-8171');
assert.deepStrictEqual(data.page.viewport, [390, 664]);
assert.strictEqual(data.page.scroll_y, 1200);
assert.strictEqual(data.page.page_version, '017b1736');
assert.strictEqual(data.page.uptime_s, 42);
assert.deepStrictEqual(data.page.visual_viewport, [390, 400, 0, 1]);
assert.deepStrictEqual(data.censorly, { nodes: 19432 });
// A provider that throws does not stop the report.
assert.deepStrictEqual(data.broken, { provider_error: 'Error: no board' });

console.log('client_diagnostics.test.js: ok');
