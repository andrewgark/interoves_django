/*
 * Calls back once the daily result card ([data-raddle-result]) is visible.
 *
 * All four daily games render that card, but differently: ladder injects it
 * with the AJAX task HTML, salad swaps HTML, alphabet and censorly unhide it.
 * Watching the DOM covers all of them. Censorly does not forward the
 * game_complete goal to the browser, so the analytics event is not enough.
 *
 * Usage: window.interovesOnDailyResult(function (info) { ... });
 *
 * info.fresh is true when the card appeared after the player typed or
 * clicked on this page: a solve just now, not a reopened solved edition
 * (rendered by the server, or restored by the game script before any input).
 */
(function (global) {
  'use strict';
  if (global.interovesOnDailyResult) return;
  var SELECTOR = '[data-raddle-result]:not([hidden])';
  var callbacks = [];
  var fired = false;
  var observer = null;
  var interacted = false;
  var info = { fresh: false };

  ['pointerdown', 'keydown', 'submit'].forEach(function (type) {
    document.addEventListener(type, function () { interacted = true; }, true);
  });

  function check() {
    if (fired || !document.querySelector(SELECTOR)) return;
    fired = true;
    info.fresh = interacted;
    if (observer) observer.disconnect();
    callbacks.splice(0).forEach(function (cb) {
      try { cb(info); } catch (e) {}
    });
  }

  function start() {
    check();
    if (fired || !global.MutationObserver || !document.body) return;
    observer = new MutationObserver(check);
    observer.observe(document.body, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['hidden'],
    });
  }

  global.interovesOnDailyResult = function (cb) {
    if (fired) {
      try { cb(info); } catch (e) {}
      return;
    }
    callbacks.push(cb);
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }
})(window);
