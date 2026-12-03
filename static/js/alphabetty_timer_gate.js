/**
 * When a fresh Alphabetty starts its solving clock. DOM-free.
 * Local check: node static/js/alphabetty_timer_gate.test.js
 *
 * An Alphabetty has nothing to read before the first word, so a fresh solve
 * starts its clock with the first submitted word (or a hint), not on page
 * open: typing it, keyboard layout and the alphabet panel are free.
 */
(function (global) {
  'use strict';

  var START_WAIT_MS = 3000;
  var START_POLL_MS = 50;

  // `timing` is the page's daily-timing bootstrap; null when the page has no
  // timer. A solve with guesses, hints or a server clock is already under way.
  function waitsForFirstWord(state, timing) {
    if (!timing) return false;
    state = state || {};
    if (state.won || state.hints) return false;
    if ((state.guesses || []).length) return false;
    return !timing.exists;
  }

  // The first word waits for the server to confirm the start: a guess that
  // got there first and won would finish the solve with no clock at all.
  // `getTimerState` returns the timer's state() or null when there is none.
  function whenStarted(getTimerState, done, options) {
    options = options || {};
    var now = options.now || Date.now;
    var schedule = options.setTimeout || global.setTimeout;
    var deadline = now() + (options.timeoutMs == null ? START_WAIT_MS : options.timeoutMs);
    (function check() {
      var snap = getTimerState();
      if (!snap || snap.exists || now() >= deadline) {
        done();
        return;
      }
      schedule(check, options.pollMs || START_POLL_MS);
    })();
  }

  var api = {
    waitsForFirstWord: waitsForFirstWord,
    whenStarted: whenStarted,
    START_WAIT_MS: START_WAIT_MS,
  };

  global.AlphabettyTimerGate = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
