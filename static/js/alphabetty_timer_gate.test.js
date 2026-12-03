'use strict';

var assert = require('assert');
var Gate = require('./alphabetty_timer_gate.js');

var fresh = { exists: false };

assert.strictEqual(Gate.waitsForFirstWord({ guesses: [] }, fresh), true,
  'a fresh solve waits for the first word');
assert.strictEqual(Gate.waitsForFirstWord({}, fresh), true,
  'missing guesses count as none');
assert.strictEqual(Gate.waitsForFirstWord({ guesses: [] }, { exists: true }), false,
  'a clock the server already keeps (reload, another tab, teammate) runs at once');
assert.strictEqual(Gate.waitsForFirstWord({ guesses: ['ГОД'] }, fresh), false,
  'a legacy solve with guesses but no clock starts at once');
assert.strictEqual(Gate.waitsForFirstWord({ guesses: [], hints: 1 }, fresh), false,
  'a hint already taken means the solve is under way');
assert.strictEqual(Gate.waitsForFirstWord({ guesses: [], won: true }, fresh), false,
  'a won puzzle has nothing to wait for');
assert.strictEqual(Gate.waitsForFirstWord({ guesses: [] }, null), false,
  'a page without a timer binds as before');

// whenStarted with a fake clock and scheduler.
function harness(states) {
  var t = 0;
  var queue = [];
  var calls = 0;
  var doneAt = null;
  var opts = {
    now: function () { return t; },
    setTimeout: function (fn, ms) { queue.push({ fn: fn, at: t + ms }); },
  };
  return {
    run: function (timeoutMs) {
      if (timeoutMs != null) opts.timeoutMs = timeoutMs;
      Gate.whenStarted(function () {
        var s = states[Math.min(calls, states.length - 1)];
        calls += 1;
        return s;
      }, function () { doneAt = t; }, opts);
      while (doneAt === null && queue.length) {
        var next = queue.shift();
        t = next.at;
        next.fn();
      }
      return doneAt;
    },
  };
}

assert.strictEqual(harness([null]).run(), 0,
  'no timer: the word goes at once');
assert.strictEqual(harness([{ exists: true }]).run(), 0,
  'a started clock: the word goes at once');
assert.strictEqual(harness([{ exists: false }, { exists: false }, { exists: true }]).run(), 100,
  'the word goes as soon as the server confirms the start');
assert.strictEqual(harness([{ exists: false }]).run(200), 200,
  'a start that never lands does not hold the word past the deadline');

console.log('alphabetty_timer_gate tests passed');
