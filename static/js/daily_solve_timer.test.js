'use strict';

var assert = require('assert');
require('./client_event_id.js');
var timer = require('./daily_solve_timer.js');

// Async tests stub globals such as setTimeout and navigator, so they must run
// one at a time, after the synchronous ones, before the process exits.
var realSetTimeout = setTimeout;
var asyncTests = [];
function asyncTest(fn) { asyncTests.push(fn); }
// Let queued fetch/json promises settle. setImmediate is never stubbed.
function flush() {
  var chain = Promise.resolve();
  for (var i = 0; i < 5; i += 1) chain = chain.then(function () { return new Promise(function (r) { setImmediate(r); }); });
  return chain;
}

(function testFormatElapsed() {
  assert.strictEqual(timer.formatElapsed(0), '0с');
  assert.strictEqual(timer.formatElapsed(9000), '9с');
  assert.strictEqual(timer.formatElapsed(226000), '3м 46с');
  assert.strictEqual(timer.formatElapsed(5564000), '1ч 32м 44с');
})();

(function testFormatClockForCompactTimerControl() {
  assert.strictEqual(timer.formatClock(0), '00:00');
  assert.strictEqual(timer.formatClock(54000), '00:54');
  assert.strictEqual(timer.formatClock(3661000), '01:01:01');
})();

(function testRetryAfterMinimumJitterAndBounds() {
  assert.strictEqual(timer.parseRetryAfter('2', 1000), 2000);
  assert.strictEqual(timer.parseRetryAfter('Thu, 01 Jan 1970 00:00:05 GMT', 1000), 4000);
  assert.strictEqual(timer.parseRetryAfter('not a date', 1000), 0);
  assert.strictEqual(timer.parseRetryAfter('999999', 1000), 8000);
  assert.strictEqual(timer.retryDelayMs(2000, 0, 0.5), 2125);
  assert.strictEqual(timer.retryDelayMs(99999, 3, 1), 10000);
})();

(function testHoverTooltipUpdatesItsValueWithoutReplacingTheTooltip() {
  var tooltipValue = { textContent: '' };
  var toggleBtn = {
    setAttribute: function () {},
    title: 'must not be rewritten',
  };
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    toggleBtn: toggleBtn,
    tooltipValue: tooltipValue,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 61000, exists: true },
  });
  assert.strictEqual(tooltipValue.textContent, '01:01');
  assert.strictEqual(toggleBtn.title, 'must not be rewritten');
  ctrl.destroy();
})();

(function testShouldRunLocally() {
  assert.strictEqual(timer.shouldRunLocally({
    completed: false,
    manually_paused: false,
    is_authoritative: true,
    status: 'running',
  }, 'visible'), true);
  assert.strictEqual(timer.shouldRunLocally({
    completed: false,
    manually_paused: false,
    is_authoritative: true,
    status: 'running',
  }, 'hidden'), false);
  assert.strictEqual(timer.shouldRunLocally({
    completed: false,
    manually_paused: true,
    is_authoritative: true,
    status: 'manually_paused',
  }, 'visible'), false);
  assert.strictEqual(timer.shouldRunLocally({
    completed: true,
    manually_paused: false,
    is_authoritative: false,
    status: 'completed',
  }, 'visible'), false);
})();

function memoryStorage() {
  var values = Object.create(null);
  return {
    getItem: function (key) { return Object.prototype.hasOwnProperty.call(values, key) ? values[key] : null; },
    setItem: function (key, value) { values[key] = String(value); },
    removeItem: function (key) { delete values[key]; },
  };
}

function fakeClock(start) {
  var t = start || 0;
  return {
    now: function () { return t; },
    advance: function (ms) { t += ms; },
  };
}

(function testLocalTickDoesNotUseWallClockGap() {
  var clock = fakeClock(1000);
  var posts = [];
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return 'csrf'; },
    clock: clock,
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function (url, init) {
      posts.push({ url: url, init: init });
      return Promise.resolve({ json: function () { return Promise.resolve({ ok: true, status: 'running', is_authoritative: true, accumulated_ms: 0, committed_ms: 0, exists: true }); } });
    },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 0, committed_ms: 0, exists: true },
  });
  clock.advance(260000);
  assert.strictEqual(timer.formatElapsed(ctrl.displayedMs()), '4м 20с');
  ctrl.onHidden();
  clock.advance(3 * 3600 * 1000);
  assert.strictEqual(timer.formatElapsed(ctrl.displayedMs()), '4м 20с');
  ctrl.destroy();
})();

(function testManualPauseStopsTickAcrossReloadBootstrap() {
  var clock = fakeClock(0);
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    clock: clock,
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'manually_paused', manually_paused: true, accumulated_ms: 5000, committed_ms: 5000, exists: true, is_authoritative: false },
  });
  clock.advance(60000);
  assert.strictEqual(ctrl.displayedMs(), 5000);
  ctrl.startIfAllowed();
  clock.advance(60000);
  assert.strictEqual(ctrl.displayedMs(), 5000);
  ctrl.destroy();
})();

(function testCompletedDoesNotTick() {
  var clock = fakeClock(0);
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    clock: clock,
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'completed', completed: true, accumulated_ms: 8000, frozen_ms: 8000, exists: true },
    solved: true,
  });
  clock.advance(120000);
  assert.strictEqual(ctrl.displayedMs(), 8000);
  ctrl.destroy();
})();

function hotkeyDoc() {
  var listeners = [];
  var doc = {
    visibilityState: 'visible',
    body: { classList: { toggle: function () {} } },
    activeElement: null,
    owners: [],
    clicks: [],
    addEventListener: function (name, fn, capture) {
      if (name === 'keydown') listeners.push({ fn: fn, capture: !!capture });
      if (name === 'click') doc.clicks.push(fn);
    },
    click: function (target) { doc.clicks.forEach(function (fn) { fn({ target: target }); }); },
    querySelectorAll: function () { return doc.owners; },
    press: function (overrides) {
      var event = { key: 'Escape', defaultPrevented: false };
      Object.keys(overrides || {}).forEach(function (k) { event[k] = overrides[k]; });
      event.preventDefault = function () { event.defaultPrevented = true; };
      listeners.filter(function (l) { return l.capture; }).forEach(function (l) { l.fn(event); });
      // A modal's own handler runs between capture and bubble and closes it.
      if (doc.onTarget) doc.onTarget(event);
      listeners.filter(function (l) { return !l.capture; }).forEach(function (l) { l.fn(event); });
      return event;
    },
  };
  doc.activeElement = doc.body;
  return doc;
}

function focusable(doc) {
  var el = { focused: 0, focus: function () { el.focused += 1; doc.activeElement = el; } };
  return el;
}

function hotkeyTimer(doc, rootEl, extra) {
  var resumeBtn = focusable(doc);
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: doc,
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    root: rootEl,
    resumeBtn: resumeBtn,
    pauseBtn: extra && extra.pauseBtn,
    popover: extra && extra.popover,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 1000, exists: true },
  });
  ctrl.resumeBtn = resumeBtn;
  return ctrl;
}

(function testEscapeTogglesPauseAndRestoresFocus() {
  var doc = hotkeyDoc();
  var input = focusable(doc);
  doc.activeElement = input;
  var ctrl = hotkeyTimer(doc);
  assert.strictEqual(doc.press().defaultPrevented, true);
  assert.strictEqual(ctrl.state().manually_paused, true);
  assert.strictEqual(ctrl.resumeBtn.focused, 1, 'Enter/Space then resume too');
  doc.press();
  assert.strictEqual(ctrl.state().manually_paused, false);
  assert.strictEqual(input.focused, 1, 'back to the answer field');
  doc.press({ repeat: true });
  doc.press({ shiftKey: true });
  doc.press({ key: 'Enter' });
  doc.press({ defaultPrevented: true });
  assert.strictEqual(ctrl.state().manually_paused, false);
  ctrl.destroy();
})();

(function testEscapeAfterMousePauseReturnsFocusToPauseButton() {
  var doc = hotkeyDoc();
  var pauseBtn = focusable(doc);
  pauseBtn.hidden = false;
  pauseBtn.setAttribute = function () {};
  pauseBtn.addEventListener = function (name, fn) { pauseBtn.onclick = fn; };
  var ctrl = hotkeyTimer(doc, null, { pauseBtn: pauseBtn });
  doc.activeElement = doc.body; // Safari does not focus a clicked button
  pauseBtn.onclick();
  assert.strictEqual(ctrl.state().manually_paused, true);
  doc.press();
  assert.strictEqual(ctrl.state().manually_paused, false);
  assert.strictEqual(doc.activeElement, pauseBtn, 'focus is not dropped on <body>');
  ctrl.destroy();
})();

(function testClickOutsideClosesTimePopover() {
  var doc = hotkeyDoc();
  var inside = {};
  var rootEl = {
    hidden: false,
    classList: { toggle: function () {}, contains: function () { return false; } },
    setAttribute: function () {},
    contains: function (el) { return el === inside; },
  };
  var popover = { hidden: false };
  var ctrl = hotkeyTimer(doc, rootEl, { popover: popover });
  doc.click(inside);
  assert.strictEqual(popover.hidden, false);
  doc.click({});
  assert.strictEqual(popover.hidden, true);
  ctrl.destroy();
})();

(function testEscapeClosingAModalDoesNotPause() {
  var doc = hotkeyDoc();
  var modal = { getClientRects: function () { return [1]; } };
  doc.owners = [modal];
  doc.onTarget = function () { doc.owners = []; };
  var ctrl = hotkeyTimer(doc);
  doc.press();
  assert.strictEqual(ctrl.state().manually_paused, false);
  doc.owners = [{ getClientRects: function () { return []; } }];
  doc.onTarget = null;
  doc.press();
  assert.strictEqual(ctrl.state().manually_paused, true, 'a hidden modal does not own Esc');
  ctrl.destroy();
})();

(function testEscapeIgnoredInTournamentQuietMode() {
  var doc = hotkeyDoc();
  var rootEl = {
    hidden: false,
    classList: { toggle: function () {}, contains: function (c) { return c === 'new-daily-timer--quiet'; } },
  };
  var ctrl = hotkeyTimer(doc, rootEl);
  doc.press();
  assert.strictEqual(ctrl.state().manually_paused, false);
  ctrl.destroy();
})();

(function testPauseButtonTogglesAndStaysForResume() {
  var listeners = {};
  function el() {
    var attrs = {};
    return {
      hidden: false,
      className: '',
      textContent: '',
      setAttribute: function (k, v) { attrs[k] = v; },
      getAttribute: function (k) { return attrs[k]; },
      addEventListener: function (name, fn) { listeners[name] = fn; },
    };
  }
  var pauseBtn = el();
  var pauseIcon = el();
  var pauseTip = el();
  var toggleLabel = el();
  var popover = { hidden: false };
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    pauseBtn: pauseBtn,
    pauseIcon: pauseIcon,
    pauseTip: pauseTip,
    toggleLabel: toggleLabel,
    popover: popover,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 1000, exists: true },
  });
  assert.strictEqual(pauseIcon.className, 'ph ph-pause');
  assert.strictEqual(pauseBtn.getAttribute('aria-label'), 'Пауза (Esc)');
  listeners.click();
  assert.strictEqual(ctrl.state().manually_paused, true);
  assert.strictEqual(popover.hidden, true, 'pausing closes the time popover');
  assert.strictEqual(pauseBtn.hidden, false, 'the same button resumes');
  assert.strictEqual(pauseIcon.className, 'ph ph-play');
  assert.strictEqual(pauseTip.textContent, 'Продолжить (Esc)');
  assert.strictEqual(toggleLabel.textContent, 'Продолжить');
  listeners.click();
  assert.strictEqual(ctrl.state().manually_paused, false);
  assert.strictEqual(pauseIcon.className, 'ph ph-pause');
  assert.strictEqual(toggleLabel.textContent, '');
  ctrl.destroy();
})();

(function testCompletedHidesTimerAndPause() {
  var rootEl = { hidden: false, classList: { toggle: function () {} } };
  var pauseBtn = { hidden: false };
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    root: rootEl,
    pauseBtn: pauseBtn,
    bootstrap: { status: 'completed', completed: true, accumulated_ms: 8000, frozen_ms: 8000, exists: true },
    solved: true,
  });
  assert.strictEqual(rootEl.hidden, true);
  assert.strictEqual(pauseBtn.hidden, true);
  ctrl.destroy();
})();

(function testSolvedPageKeepsTimerHiddenIfSnapshotIsStillOpen() {
  var rootEl = { hidden: false, classList: { toggle: function () {} } };
  var pauseBtn = { hidden: false };
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    root: rootEl,
    pauseBtn: pauseBtn,
    solved: true,
    bootstrap: { status: 'auto_paused', completed: false, accumulated_ms: 0, exists: false },
  });
  assert.strictEqual(rootEl.hidden, true);
  assert.strictEqual(pauseBtn.hidden, true);
  ctrl.applySnapshot({
    status: 'auto_paused',
    completed: false,
    accumulated_ms: 0,
    exists: false,
  }, { replace: true });
  assert.strictEqual(ctrl.state().completed, true);
  assert.strictEqual(rootEl.hidden, true);
  assert.strictEqual(pauseBtn.hidden, true);
  ctrl.startIfAllowed();
  assert.strictEqual(ctrl.state().status, 'completed');
  ctrl.destroy();
})();

(function testMarkCompleteHidesTimerAndPause() {
  var rootEl = { hidden: true, classList: { toggle: function () {} } };
  var pauseBtn = { hidden: false };
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    root: rootEl,
    pauseBtn: pauseBtn,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 4000, exists: true },
  });
  assert.strictEqual(rootEl.hidden, false);
  assert.strictEqual(pauseBtn.hidden, false);
  ctrl.markComplete({ status: 'completed', completed: true, accumulated_ms: 4000, frozen_ms: 4000, exists: true });
  assert.strictEqual(rootEl.hidden, true);
  assert.strictEqual(pauseBtn.hidden, true);
  ctrl.destroy();
})();

(function testReloadKeepsSessionSeq() {
  var store = memoryStorage();
  var clock = fakeClock(0);
  var first = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    clock: clock,
    storage: store,
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 0, exists: true },
  });
  first.onHidden();
  first.destroy();
  var second = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    clock: clock,
    storage: store,
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'auto_paused', accumulated_ms: 5000, committed_ms: 5000, exists: true },
  });
  var sessionId = store.getItem('session:/ladder/1/timing/');
  assert.ok(sessionId);
  assert.strictEqual(store.getItem('session-seq:' + sessionId), '1');
  second.destroy();
})();

(function testSeqIsPerSessionAcrossUrlsAndMigratesLegacyKey() {
  // One task group is reachable by number and by share hash. The server
  // checks seq per session, so the counter must not restart per URL.
  var store = memoryStorage();
  var tab = { name: '' };
  function make(url) {
    return timer.create({
      url: url,
      document: { visibilityState: 'visible', addEventListener: function () {} },
      windowIdentity: tab,
      storage: store,
      localStorage: memoryStorage(),
      fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
      listenDocument: false,
      enableHeartbeat: false,
      enableBroadcast: false,
      offline: true,
      bootstrap: { status: 'running', is_authoritative: true, exists: true },
    });
  }
  var byNumber = make('/censorly/7/timing/');
  byNumber.onHidden();
  byNumber.onHidden();
  byNumber.destroy();
  var sessionId = byNumber.state().session_id;
  var afterFirst = Number(store.getItem('session-seq:' + sessionId));
  assert.ok(afterFirst >= 1);
  var byHash = make('/censorly/abc123/timing/');
  assert.strictEqual(byHash.state().session_id, sessionId);
  byHash.pauseManual();
  assert.ok(Number(store.getItem('session-seq:' + sessionId)) > afterFirst);
  byHash.destroy();

  // A tab opened before this change still has its counter under the URL key.
  var legacyStore = memoryStorage();
  var legacyTab = { name: 'interoves-daily-timing:11111111-2222-4333-8444-555555555555' };
  legacyStore.setItem('session:/censorly/8/timing/:seq', '41');
  var legacy = timer.create({
    url: '/censorly/8/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    windowIdentity: legacyTab,
    storage: legacyStore,
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'running', is_authoritative: true, exists: true },
  });
  legacy.pauseManual();
  assert.strictEqual(
    legacyStore.getItem('session-seq:11111111-2222-4333-8444-555555555555'),
    '42'
  );
  legacy.destroy();
})();

(function testPageRestoredFromBackHistoryContinuesSharedSeq() {
  // Prod 2026-11-02: a ladder page restored from bfcache sent start seq 17
  // after another page of the same tab session had reached 21; the server
  // ignored it as stale and the timer never ran.
  var store = memoryStorage();
  var tab = { name: '' };
  function make(url) {
    return timer.create({
      url: url,
      document: { visibilityState: 'visible', addEventListener: function () {} },
      windowIdentity: tab,
      storage: store,
      localStorage: memoryStorage(),
      fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
      listenDocument: false,
      enableHeartbeat: false,
      enableBroadcast: false,
      offline: true,
      bootstrap: { status: 'running', is_authoritative: true, exists: true },
    });
  }
  var older = make('/ladder/118/timing/');
  var sessionId = older.state().session_id;
  older.pauseManual();
  var olderSeq = Number(store.getItem('session-seq:' + sessionId));
  var newer = make('/salad/5/timing/');
  assert.strictEqual(newer.state().session_id, sessionId);
  newer.pauseManual();
  newer.pauseManual();
  newer.pauseManual();
  var newerSeq = Number(store.getItem('session-seq:' + sessionId));
  assert.ok(newerSeq > olderSeq);
  older.resumeManual();
  assert.strictEqual(Number(store.getItem('session-seq:' + sessionId)), newerSeq + 1);
  older.destroy();
  newer.destroy();
})();

(function testMultiTaskGroupWithFirstTaskSolvedStillRunsTimer() {
  function card(solved) {
    return { getAttribute: function () { return solved ? '1' : '0'; } };
  }
  var cards = [card(true), card(false)];
  var doc = {
    visibilityState: 'visible',
    addEventListener: function () {},
    getElementById: function (id) {
      return id === 'daily-timing-bootstrap'
        ? { textContent: '{"status":"auto_paused","exists":true}' }
        : null;
    },
    querySelector: function () { return null; },
    querySelectorAll: function () { return cards; },
  };
  var ctrl = timer.bindFromDocument(doc, { url: '' });
  assert.strictEqual(ctrl.state().completed, false);
  ctrl.destroy();
  cards = [card(true), card(true)];
  var done = timer.bindFromDocument(doc, { url: '' });
  assert.strictEqual(done.state().completed, true);
  done.destroy();
})();

(function testWindowOpenGetsNewSessionDespiteCopiedSessionStorage() {
  var openerStorage = memoryStorage();
  var openerWindow = { name: '' };
  var first = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    windowIdentity: openerWindow,
    storage: openerStorage,
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'auto_paused', exists: false },
  });
  var openerSession = openerStorage.getItem('session:/ladder/1/timing/');
  first.destroy();

  // A real window.open() child may start with a copy of sessionStorage, but
  // it has no copied window.name marker.
  var childStorage = memoryStorage();
  childStorage.setItem('session:/ladder/1/timing/', openerSession);
  var second = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    windowIdentity: { name: '' },
    storage: childStorage,
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'auto_paused', exists: false },
  });
  assert.notStrictEqual(childStorage.getItem('session:/ladder/1/timing/'), openerSession);
  second.destroy();
})();

(function testSessionIdIsUuidAndLegacyNonUuidIdsAreReplaced() {
  // Browsers without crypto.randomUUID used to get "<ms>-<digits>", which the
  // server never accepts as a timer lease (Censorly then rejects every guess).
  var uuidRe = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
  var legacy = '1729000000000-123456789';
  function make(windowIdentity, storage) {
    return timer.create({
      url: '/censorly/1/timing/',
      document: { visibilityState: 'visible', addEventListener: function () {} },
      windowIdentity: windowIdentity,
      storage: storage,
      localStorage: memoryStorage(),
      fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
      listenDocument: false,
      enableHeartbeat: false,
      enableBroadcast: false,
      offline: true,
      bootstrap: { status: 'auto_paused', exists: false },
    });
  }

  var fresh = make({ name: '' }, memoryStorage());
  assert.ok(uuidRe.test(fresh.state().session_id), fresh.state().session_id);
  fresh.destroy();

  var namedWindow = { name: 'interoves-daily-timing:' + legacy };
  var named = make(namedWindow, memoryStorage());
  assert.ok(uuidRe.test(named.state().session_id));
  assert.strictEqual(namedWindow.name, 'interoves-daily-timing:' + named.state().session_id);
  named.destroy();

  var store = memoryStorage();
  store.setItem('session:/censorly/1/timing/', legacy);
  var stored = make({ name: 'unrelated-window-name' }, store);
  assert.ok(uuidRe.test(stored.state().session_id));
  assert.strictEqual(store.getItem('session:/censorly/1/timing/'), stored.state().session_id);
  stored.destroy();
})();

function parsePostBody(init) {
  var type = (init && init.headers && init.headers['Content-Type']) || '';
  if (String(type).indexOf('json') >= 0) return JSON.parse(init.body);
  var out = {};
  new URLSearchParams(init.body).forEach(function (value, key) { out[key] = value; });
  return out;
}

(function testPauseSendsOpenIntervalAndDoesNotJumpDown() {
  var clock = fakeClock(1000);
  var posts = [];
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return 'csrf'; },
    clock: clock,
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function (url, init) {
      posts.push(parsePostBody(init));
      return Promise.resolve({
        json: function () {
          return Promise.resolve({
            ok: true,
            status: 'manually_paused',
            manually_paused: true,
            accumulated_ms: 15000,
            committed_ms: 15000,
            exists: true,
            is_authoritative: false,
          });
        },
      });
    },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 0, committed_ms: 0, exists: true },
  });
  clock.advance(260000);
  ctrl.pauseManual();
  var pause = posts.filter(function (body) { return body.action === 'pause'; })[0];
  assert.ok(pause, 'pause request was sent');
  assert.ok(Number(pause.claimed_ms) >= 250000, pause.claimed_ms);
  assert.ok(Date.parse(pause.client_occurred_at) > 0, pause.client_occurred_at);
  assert.strictEqual(timer.formatElapsed(ctrl.displayedMs()), '4м 20с');
  ctrl.destroy();
})();

(function testHiddenSendsOpenIntervalClaimedMs() {
  var clock = fakeClock(0);
  var posts = [];
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return 'csrf'; },
    clock: clock,
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function (url, init) {
      posts.push(parsePostBody(init));
      return Promise.resolve({
        json: function () {
          return Promise.resolve({
            ok: true,
            status: 'auto_paused',
            accumulated_ms: 15000,
            committed_ms: 15000,
            exists: true,
            is_authoritative: false,
          });
        },
      });
    },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 0, committed_ms: 0, exists: true },
  });
  clock.advance(90000);
  ctrl.onHidden();
  var hidden = posts.filter(function (body) { return body.action === 'auto_pause'; })[0];
  assert.ok(hidden);
  assert.ok(Number(hidden.claimed_ms) >= 80000, hidden.claimed_ms);
  assert.strictEqual(timer.formatElapsed(ctrl.displayedMs()), '1м 30с');
  ctrl.destroy();
})();

(function testManualPauseIgnoresRunningSnapshot() {
  var clock = fakeClock(0);
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    clock: clock,
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 4000, committed_ms: 4000, exists: true },
  });
  ctrl.pauseManual();
  assert.strictEqual(ctrl.state().status, 'manually_paused');
  ctrl.applySnapshot({
    ok: true,
    status: 'running',
    is_authoritative: true,
    accumulated_ms: 20000,
    committed_ms: 20000,
    exists: true,
  }, { replace: true });
  assert.strictEqual(ctrl.state().status, 'manually_paused');
  assert.strictEqual(ctrl.displayedMs(), 4000);
  clock.advance(30000);
  assert.strictEqual(ctrl.displayedMs(), 4000);
  ctrl.destroy();
})();

(function testOlderMutationResponseCannotRollBackNewerTimerState() {
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'auto_paused', is_authoritative: false, accumulated_ms: 4000, exists: true },
  });

  ctrl.applySnapshot({
    status: 'running', is_authoritative: true, accumulated_ms: 6000, exists: true,
  }, { requestSeq: 8 });
  ctrl.applySnapshot({
    status: 'manually_paused', manually_paused: true, accumulated_ms: 5000, exists: true,
  }, { requestSeq: 7 });

  assert.strictEqual(ctrl.state().status, 'running');
  assert.strictEqual(ctrl.state().manually_paused, false);
  assert.strictEqual(ctrl.displayedMs(), 6000);
  ctrl.destroy();
})();

(function testResumeRequiredOverridesStaleRunningAuthority() {
  var clock = fakeClock(0);
  var ctrl = timer.create({
    url: '/censorly/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    clock: clock,
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 1000, exists: true },
  });

  clock.advance(5000);
  ctrl.applySnapshot({
    status: 'running',
    is_authoritative: true,
    resume_required: true,
    accumulated_ms: 5000,
    committed_ms: 1000,
    exists: true,
  }, { replace: true });

  assert.strictEqual(ctrl.state().resume_required, true);
  assert.strictEqual(ctrl.state().is_authoritative, false);
  var pausedAt = ctrl.displayedMs();
  clock.advance(5000);
  assert.strictEqual(ctrl.displayedMs(), pausedAt);
  ctrl.destroy();
})();

(function testAuthoritativeZeroCompletionReplacesLocalDisplay() {
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 7000, exists: true },
  });

  ctrl.applySnapshot({
    status: 'completed', completed: true, frozen_ms: 0, accumulated_ms: 0, exists: true,
  }, { requestSeq: 1 });

  assert.strictEqual(ctrl.displayedMs(), 0);
  ctrl.destroy();
})();

(function testHiddenIgnoresRunningSnapshot() {
  var clock = fakeClock(0);
  var doc = { visibilityState: 'visible', addEventListener: function () {} };
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: doc,
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    clock: clock,
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({ ok: true }); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 1000, exists: true },
  });
  doc.visibilityState = 'hidden';
  ctrl.onHidden();
  ctrl.applySnapshot({
    status: 'running',
    is_authoritative: true,
    accumulated_ms: 8000,
    exists: true,
  }, { replace: true });
  assert.strictEqual(ctrl.state().status, 'auto_paused');
  assert.strictEqual(ctrl.displayedMs(), 1000);
  ctrl.destroy();
})();

asyncTest(async function testFailedResumeRestoresManualPause() {
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () {
      return Promise.resolve({
        status: 409,
        json: function () { return Promise.resolve({ ok: false }); },
      });
    },
    listenDocument: false,
    enableHeartbeat: false,
    bootstrap: {
      status: 'manually_paused',
      manually_paused: true,
      is_authoritative: false,
      accumulated_ms: 4000,
      exists: true,
    },
  });
  await ctrl.resumeManual();
  assert.strictEqual(ctrl.state().status, 'manually_paused');
  assert.strictEqual(ctrl.state().manually_paused, true);
  ctrl.destroy();
});

(function testDestroyedIgnoresSnapshot() {
  var ctrl = timer.create({
    url: '/ladder/1/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 2000, exists: true },
  });
  ctrl.destroy();
  ctrl.applySnapshot({
    status: 'running',
    is_authoritative: true,
    accumulated_ms: 99999,
    exists: true,
  }, { replace: true });
  assert.strictEqual(ctrl.displayedMs(), 2000);
})();

(function testPersonalModeDoesNotUseForeignTabBroadcast() {
  var ctrl = timer.create({
    url: '/ladder/personal/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    bootstrap: { status: 'running', is_authoritative: true, accumulated_ms: 0, exists: true },
  });
  assert.strictEqual(ctrl.state().is_authoritative, true);
  ctrl.destroy();
})();

asyncTest(async function testStartFailureIsVisibleAfterRetriesAndClearsAfterRecovery() {
  var originalSetTimeout = global.setTimeout;
  var originalClearTimeout = global.clearTimeout;
  var pendingTimers = [];
  var fail = true;
  var starts = [];
  var errorEl = { hidden: true, textContent: '' };
  var popover = { hidden: true };
  var recoveryTimers = [];
  global.setTimeout = function (callback, delay) {
    // Start retries are short; the 15 s background recovery is checked
    // separately below.
    (delay >= timer.HEARTBEAT_MS ? recoveryTimers : pendingTimers).push(callback);
    return pendingTimers.length + recoveryTimers.length;
  };
  global.clearTimeout = function () {};
  try {
    var ctrl = timer.create({
      url: '/ladder/retry/timing/',
      document: { visibilityState: 'visible', addEventListener: function () {} },
      getAnonKey: function () { return ''; },
      getCsrf: function () { return ''; },
      storage: memoryStorage(),
      localStorage: memoryStorage(),
      fetch: function (url, init) {
        starts.push(JSON.parse(init.body));
        return Promise.resolve({
          json: function () {
            return Promise.resolve(fail ? {} : { ok: true, status: 'running', exists: true });
          },
        });
      },
      listenDocument: false,
      enableHeartbeat: false,
      enableBroadcast: false,
      errorEl: errorEl,
      popover: popover,
      bootstrap: { status: 'auto_paused', accumulated_ms: 0, exists: false },
    });
    async function settlePost() {
      for (var i = 0; i < 5; i += 1) await new Promise(function (r) { setImmediate(r); });
    }
    ctrl.startIfAllowed();
    await settlePost();
    while (pendingTimers.length) {
      pendingTimers.shift()();
      await settlePost();
    }
    assert.strictEqual(errorEl.hidden, false);
    assert.match(errorEl.textContent, /не записывается/);
    assert.strictEqual(popover.hidden, false);
    assert.strictEqual(recoveryTimers.length, 1);
    var firstStart = starts[0];
    // Instant failures keep retrying for START_RETRY_WINDOW_MS, up to the cap.
    assert.strictEqual(starts.length, 12);
    starts.forEach(function (event) {
      assert.strictEqual(event.event_id, firstStart.event_id);
      assert.strictEqual(event.seq, firstStart.seq);
      assert.strictEqual(event.action, firstStart.action);
      assert.strictEqual(event.client_occurred_at, firstStart.client_occurred_at);
      assert.strictEqual(event.event_protocol, undefined);
    });

    // The background recovery starts a fresh attempt once the server is back.
    fail = false;
    var before = starts.length;
    recoveryTimers.shift()();
    await settlePost();
    assert.strictEqual(starts.length, before + 1);
    assert.strictEqual(starts[starts.length - 1].action, 'start');
    assert.strictEqual(errorEl.hidden, true);
    ctrl.destroy();
  } finally {
    global.setTimeout = originalSetTimeout;
    global.clearTimeout = originalClearTimeout;
  }
});

asyncTest(async function testTiming503RetriesIdenticalEventAndHonorsRetryAfter() {
  var originalSetTimeout = global.setTimeout;
  var originalRandom = Math.random;
  var timers = [];
  var delays = [];
  var sent = [];
  var calls = 0;
  global.setTimeout = function (callback, delay) {
    timers.push(callback);
    delays.push(delay);
    return timers.length;
  };
  Math.random = function () { return 0.5; };
  try {
    var ctrl = timer.create({
      url: '/ladder/retry/timing/',
      document: { visibilityState: 'visible', addEventListener: function () {} },
      getAnonKey: function () { return ''; },
      getCsrf: function () { return ''; },
      storage: memoryStorage(),
      localStorage: memoryStorage(),
      fetch: function (url, init) {
        sent.push(JSON.parse(init.body));
        calls += 1;
        return Promise.resolve(calls <= 2 ? {
          status: 503,
          headers: { get: function () { return '2'; } },
          json: function () { return Promise.resolve({ ok: false, error: 'temporarily_unavailable' }); },
        } : {
          status: 200,
          headers: { get: function () { return null; } },
          json: function () { return Promise.resolve({ ok: true, status: 'manually_paused', exists: true }); },
        });
      },
      listenDocument: false,
      enableHeartbeat: false,
      enableBroadcast: false,
      bootstrap: { status: 'running', is_authoritative: true, exists: true },
    });
    var resultPromise = ctrl.pauseManual();
    await flush();
    assert.strictEqual(timers.length, 1);
    assert.strictEqual(delays[0], 2125);
    timers.shift()();
    await flush();
    assert.strictEqual(timers.length, 1);
    assert.strictEqual(delays[1], 2250);
    timers.shift()();
    await flush();
    var result = await resultPromise;
    assert.strictEqual(result.ok, true);
    assert.strictEqual(sent.length, 3);
    assert.deepStrictEqual(sent[1], sent[0]);
    assert.deepStrictEqual(sent[2], sent[0]);
    ctrl.destroy();
  } finally {
    global.setTimeout = originalSetTimeout;
    Math.random = originalRandom;
  }
});

function rowLostTimer(options) {
  var sent = [];
  var ctrl = timer.create(Object.assign({
    url: '/alphabetty/143/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return 'anon'; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
  }, options, {
    fetch: function (url, init) {
      var body = parsePostBody(init);
      sent.push(body);
      var answer = options.answer(body);
      return Promise.resolve({
        status: answer.status || 200,
        headers: { get: function () { return null; } },
        json: function () { return Promise.resolve(answer.data); },
      });
    },
  }));
  return { ctrl: ctrl, sent: sent };
}

asyncTest(async function testFirstWordStartMarksOnlyStartsBeforeTheServerRow() {
  var originalSetTimeout = global.setTimeout;
  global.setTimeout = function () { return 0; };
  try {
    var t = rowLostTimer({
      firstWordStart: true,
      bootstrap: { status: 'auto_paused', exists: false },
      answer: function (body) {
        return { data: { ok: true, exists: true, status: body.action === 'start' ? 'running' : 'auto_paused', is_authoritative: body.action === 'start', session_seq: 0 } };
      },
    });
    t.ctrl.startIfAllowed();
    await flush();
    assert.strictEqual(t.sent[0].action, 'start');
    assert.strictEqual(t.sent[0].first_word, true);
    t.ctrl.onHidden();
    await flush();
    t.ctrl.onVisible();
    await flush();
    var later = t.sent.slice(1);
    assert.ok(later.length >= 1);
    later.forEach(function (body) { assert.ok(!body.first_word, body.action); });
    t.ctrl.destroy();
  } finally {
    global.setTimeout = originalSetTimeout;
  }
});

asyncTest(async function testRefusedStartOfLostRowStopsTheClockAndTellsThePage() {
  var originalSetTimeout = global.setTimeout;
  global.setTimeout = function () { return 0; };
  try {
    var lost = 0;
    var t = rowLostTimer({
      onRowLost: function () { lost += 1; },
      bootstrap: { status: 'auto_paused', exists: true, accumulated_ms: 30000 },
      answer: function () {
        return { data: { ok: true, exists: false, status: 'auto_paused', accumulated_ms: 0 } };
      },
    });
    t.ctrl.startIfAllowed();
    await flush();
    assert.strictEqual(t.sent.length, 1);
    assert.ok(!t.sent[0].first_word);
    assert.strictEqual(lost, 1);
    t.ctrl.startIfAllowed();
    t.ctrl.onVisible();
    await flush();
    assert.strictEqual(t.sent.length, 1, 'a destroyed clock sends nothing');
  } finally {
    global.setTimeout = originalSetTimeout;
  }
});

asyncTest(async function testMissingRowOnPauseTellsThePage() {
  var originalSetTimeout = global.setTimeout;
  global.setTimeout = function () { return 0; };
  try {
    var lost = 0;
    var t = rowLostTimer({
      onRowLost: function () { lost += 1; },
      bootstrap: { status: 'running', is_authoritative: true, exists: true, accumulated_ms: 30000 },
      answer: function () {
        return { status: 404, data: { ok: false, error: 'missing', exists: false } };
      },
    });
    t.ctrl.onHidden();
    await flush();
    assert.strictEqual(t.sent[0].action, 'auto_pause');
    assert.strictEqual(lost, 1);
    t.ctrl.onVisible();
    await flush();
    assert.strictEqual(t.sent.length, 1);
  } finally {
    global.setTimeout = originalSetTimeout;
  }
});

asyncTest(async function testLostRowWithoutPageHookKeepsRestarting() {
  var originalSetTimeout = global.setTimeout;
  global.setTimeout = function () { return 0; };
  try {
    var t = rowLostTimer({
      bootstrap: { status: 'auto_paused', exists: true },
      answer: function () {
        return { data: { ok: true, exists: true, status: 'running', is_authoritative: true } };
      },
    });
    t.ctrl.applySnapshot({ ok: true, exists: false, status: 'auto_paused' });
    assert.strictEqual(t.ctrl.state().exists, false);
    t.ctrl.startIfAllowed();
    await flush();
    assert.strictEqual(t.sent.length, 1);
    assert.strictEqual(t.ctrl.state().exists, true);
    t.ctrl.destroy();
  } finally {
    global.setTimeout = originalSetTimeout;
  }
});

asyncTest(async function testNewClientRetriesOnlyLegacyBusy409WithoutCapability() {
  var oldSetTimeout = global.setTimeout;
  var oldRandom = Math.random;
  var timers = [];
  var sent = [];
  var calls = 0;
  global.setTimeout = function (callback, delay) {
    timers.push({ callback: callback, delay: delay });
    return timers.length;
  };
  Math.random = function () { return 0.5; };
  try {
    var ctrl = timer.create({
      url: '/ladder/legacy-backend/timing/',
      document: { visibilityState: 'visible', addEventListener: function () {} },
      getAnonKey: function () { return ''; },
      getCsrf: function () { return ''; },
      storage: memoryStorage(),
      localStorage: memoryStorage(),
      fetch: function (url, init) {
        sent.push(JSON.parse(init.body));
        calls += 1;
        return Promise.resolve(calls === 1 ? {
          status: 409,
          headers: { get: function () { return null; } },
          json: function () { return Promise.resolve({ ok: false, error: 'busy' }); },
        } : {
          status: 200,
          headers: { get: function () { return null; } },
          json: function () { return Promise.resolve({ ok: true, status: 'manually_paused', exists: true }); },
        });
      },
      listenDocument: false,
      enableHeartbeat: false,
      enableBroadcast: false,
      bootstrap: { status: 'running', is_authoritative: true, exists: true },
    });
    var pending = ctrl.pauseManual();
    await flush();
    assert.strictEqual(sent.length, 1);
    assert.strictEqual(timers.length, 1);
    timers.shift().callback();
    var result = await pending;
    assert.strictEqual(result.ok, true);
    assert.strictEqual(sent.length, 2);
    assert.deepStrictEqual(sent[1], sent[0]);
    assert.strictEqual(sent[0].event_protocol, undefined);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    Math.random = oldRandom;
  }
});

asyncTest(async function testEventIdConflict409IsNotRetriedOnNewProtocol() {
  var sent = [];
  var ctrl = timer.create({
    url: '/ladder/current-backend/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function (url, init) {
      sent.push(JSON.parse(init.body));
      return Promise.resolve({
        status: 409,
        headers: { get: function () { return null; } },
        json: function () { return Promise.resolve({ ok: false, error: 'event_id_conflict' }); },
      });
    },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    bootstrap: { status: 'running', is_authoritative: true, exists: true, timing_event_capability: 'stable-event-v1' },
  });
  var result = await ctrl.pauseManual();
  assert.strictEqual(result.error, 'event_id_conflict');
  assert.strictEqual(sent.length, 1);
  ctrl.destroy();
});

asyncTest(async function testTimingQueueSerializesResumePauseAndCompletion() {
  var requests = [];
  var resolvers = [];
  var inFlight = 0;
  var maxInFlight = 0;
  var ctrl = timer.create({
    url: '/ladder/queue/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function (url, init) {
      requests.push(JSON.parse(init.body));
      inFlight += 1;
      maxInFlight = Math.max(maxInFlight, inFlight);
      return new Promise(function (resolve) {
        resolvers.push(function () {
          inFlight -= 1;
          resolve({ status: 200, json: function () {
            return Promise.resolve({ ok: true, status: 'running', exists: true });
          } });
        });
      });
    },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    bootstrap: { status: 'manually_paused', manually_paused: true, exists: true },
  });
  async function settle() { for (var i = 0; i < 12; i += 1) await Promise.resolve(); }
  var resume = ctrl.resumeManual();
  var pause = ctrl.pauseManual();
  ctrl.markComplete(null);
  await settle();
  assert.deepStrictEqual(requests.map(function (x) { return x.action; }), ['resume']);
  resolvers.shift()();
  await settle();
  assert.deepStrictEqual(requests.map(function (x) { return x.action; }), ['resume', 'pause']);
  resolvers.shift()();
  await settle();
  assert.deepStrictEqual(requests.map(function (x) { return x.action; }), ['resume', 'pause', 'complete']);
  resolvers.shift()();
  await Promise.all([resume, pause]);
  await settle();
  assert.strictEqual(maxInFlight, 1);
  assert.deepStrictEqual(requests.map(function (x) { return x.seq; }), [1, 2, 3]);
  ctrl.destroy();
});

asyncTest(async function testOfflinePendingEventResumesWithSameEnvelope() {
  var oldNavigator = Object.getOwnPropertyDescriptor(global, 'navigator');
  var oldAddEventListener = global.addEventListener;
  var onlineHandlers = [];
  var sent = [];
  var expiryTimers = [];
  Object.defineProperty(global, 'navigator', { configurable: true, value: { onLine: false } });
  global.addEventListener = function (name, callback) { if (name === 'online') onlineHandlers.push(callback); };
  var oldSetTimeout = global.setTimeout;
  global.setTimeout = function (callback) { expiryTimers.push(callback); return expiryTimers.length; };
  try {
    var ctrl = timer.create({
      url: '/ladder/offline/timing/',
      document: { visibilityState: 'visible', addEventListener: function () {} },
      getAnonKey: function () { return ''; },
      getCsrf: function () { return ''; },
      storage: memoryStorage(),
      localStorage: memoryStorage(),
      fetch: function (url, init) {
        sent.push(JSON.parse(init.body));
        if (!global.navigator.onLine) return Promise.reject(new TypeError('Failed to fetch'));
        return Promise.resolve({ status: 200, json: function () {
          return Promise.resolve({ ok: true, status: 'manually_paused', exists: true });
        } });
      },
      listenDocument: false,
      enableHeartbeat: false,
      enableBroadcast: false,
      bootstrap: { status: 'running', is_authoritative: true, exists: true },
    });
    // Chrome can report onLine === false on a working network. That flag
    // alone must not hold back the start, or Censorly rejects every guess.
    var startSent = [];
    var stuck = timer.create({
      url: '/censorly/7/timing/',
      document: { visibilityState: 'visible', addEventListener: function () {} },
      getAnonKey: function () { return ''; },
      getCsrf: function () { return ''; },
      storage: memoryStorage(),
      localStorage: memoryStorage(),
      fetch: function (url, init) {
        startSent.push(JSON.parse(init.body));
        return Promise.resolve({ status: 200, json: function () {
          return Promise.resolve({ ok: true, status: 'running', is_authoritative: true, exists: true });
        } });
      },
      listenDocument: false,
      enableHeartbeat: false,
      enableBroadcast: false,
      bootstrap: { status: 'auto_paused', exists: false },
    });
    stuck.startIfAllowed();
    for (var s = 0; s < 20 && stuck.state().status !== 'running'; s++) await Promise.resolve();
    assert.strictEqual(startSent.length, 1);
    assert.strictEqual(startSent[0].action, 'start');
    assert.strictEqual(stuck.state().is_authoritative, true);
    stuck.destroy();

    var ack = ctrl.pauseManual();
    for (var i = 0; i < 20; i++) await Promise.resolve();
    // One real attempt failed; the queue now waits for connectivity.
    assert.strictEqual(sent.length, 1);
    global.navigator.onLine = true;
    onlineHandlers.forEach(function (handler) { handler(); });
    var result = await ack;
    assert.strictEqual(result.ok, true);
    assert.strictEqual(sent.length, 2);
    assert.strictEqual(sent[1].action, 'pause');
    assert.strictEqual(sent[1].event_id, sent[0].event_id);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    if (oldAddEventListener) global.addEventListener = oldAddEventListener;
    else delete global.addEventListener;
    if (oldNavigator) Object.defineProperty(global, 'navigator', oldNavigator);
    else delete global.navigator;
    void expiryTimers;
  }
});

asyncTest(async function testQuickTabSwitchRestartsAfterAutoPauseDrains() {
  // Back on the tab while auto_pause is still in flight: the start used to be
  // dropped because the queue was busy, leaving the clock stopped.
  var doc = { visibilityState: 'visible', addEventListener: function () {} };
  var sent = [];
  var release = [];
  var ctrl = timer.create({
    url: '/censorly/7/timing/',
    document: doc,
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function (url, init) {
      var action = init.body.charAt(0) === '{'
        ? JSON.parse(init.body).action
        : new URLSearchParams(init.body).get('action');
      sent.push(action);
      var running = action === 'start';
      return new Promise(function (resolve) {
        release.push(function () {
          resolve({ status: 200, json: function () {
            return Promise.resolve({ ok: true, exists: true, status: running ? 'running' : 'auto_paused', is_authoritative: running });
          } });
        });
      });
    },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    bootstrap: { status: 'running', is_authoritative: true, exists: true },
  });
  doc.visibilityState = 'hidden';
  ctrl.onHidden();
  doc.visibilityState = 'visible';
  ctrl.onVisible();
  for (var i = 0; i < 10; i++) await new Promise(function (r) { setImmediate(r); });
  assert.deepStrictEqual(sent, ['auto_pause']);
  release.shift()();
  for (var j = 0; j < 20 && sent.length < 2; j++) await new Promise(function (r) { setImmediate(r); });
  assert.deepStrictEqual(sent, ['auto_pause', 'start']);
  release.shift()();
  for (var k = 0; k < 20 && ctrl.state().status !== 'running'; k++) await new Promise(function (r) { setImmediate(r); });
  assert.strictEqual(ctrl.state().is_authoritative, true);
  ctrl.destroy();
});

asyncTest(async function testHiddenWhileStartInFlightReleasesTheLease() {
  var doc = { visibilityState: 'visible', addEventListener: function () {} };
  var sent = [];
  var release = [];
  var ctrl = timer.create({
    url: '/censorly/7/timing/',
    document: doc,
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function (url, init) {
      var action = init.body.charAt(0) === '{'
        ? JSON.parse(init.body).action
        : new URLSearchParams(init.body).get('action');
      sent.push(action);
      return new Promise(function (resolve) {
        release.push(function () {
          resolve({ status: 200, json: function () {
            return Promise.resolve({
              ok: true, exists: true,
              status: action === 'start' ? 'running' : 'auto_paused',
              is_authoritative: action === 'start',
            });
          } });
        });
      });
    },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    bootstrap: { status: 'auto_paused', exists: false },
  });
  ctrl.startIfAllowed();
  await flush();
  doc.visibilityState = 'hidden';
  ctrl.onHidden();
  assert.deepStrictEqual(sent, ['start']);
  release.shift()();
  await flush();
  // The server opened a lease for a now-hidden tab: close it right away.
  assert.deepStrictEqual(sent, ['start', 'auto_pause']);
  assert.strictEqual(ctrl.state().is_authoritative, false);
  release.shift()();
  await flush();
  ctrl.destroy();
});

asyncTest(async function testBootIgnoresErrorResponseAsSnapshot() {
  var oldRaf = global.requestAnimationFrame;
  var sent = [];
  var ctrl = timer.create({
    url: '/censorly/7/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function (url, init) {
      if (!init.method) {
        return Promise.resolve({ ok: false, status: 403, json: function () {
          return Promise.resolve({ ok: false, error: 'club_required' });
        } });
      }
      sent.push(JSON.parse(init.body).action);
      return new Promise(function () {});
    },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    bootstrap: { status: 'auto_paused', exists: false },
  });
  ctrl.boot();
  await flush();
  assert.deepStrictEqual(sent, ['start']);
  assert.strictEqual(ctrl.state().exists, false);
  ctrl.destroy();
  assert.strictEqual(global.requestAnimationFrame, oldRaf);
});

asyncTest(async function testBootStartsWhenFramesNeverCome() {
  // Safari on iOS (2026-11-22, /salad/87/): the snapshot answered at once,
  // but the visible page sent no start in 50 s. Frames alone must not gate
  // the first start; it goes out once, whichever comes first.
  var oldRaf = global.requestAnimationFrame;
  var oldSetTimeout = global.setTimeout;
  var frames = [];
  var timers = [];
  var sent = [];
  global.requestAnimationFrame = function (callback) { frames.push(callback); return frames.length; };
  global.setTimeout = function (callback, delay) { timers.push({ callback: callback, delay: delay }); return timers.length; };
  try {
    var ctrl = timer.create({
      url: '/salad/87/timing/',
      document: { visibilityState: 'visible', addEventListener: function () {} },
      getAnonKey: function () { return ''; },
      getCsrf: function () { return ''; },
      storage: memoryStorage(),
      localStorage: memoryStorage(),
      fetch: function (url, init) {
        if (!init.method) {
          return Promise.resolve({ ok: true, status: 200, json: function () {
            return Promise.resolve({ ok: true, status: 'auto_paused', exists: true });
          } });
        }
        sent.push(JSON.parse(init.body).action);
        return new Promise(function () {});
      },
      listenDocument: false,
      enableHeartbeat: false,
      enableBroadcast: false,
      bootstrap: { status: 'auto_paused', exists: false },
    });
    ctrl.boot();
    await flush();
    assert.deepStrictEqual(sent, []);
    assert.strictEqual(frames.length, 1);
    var fallback = timers.filter(function (t) { return t.delay === 1000; });
    assert.strictEqual(fallback.length, 1);
    fallback[0].callback();
    await flush();
    assert.deepStrictEqual(sent, ['start']);
    // Frames arriving late do not send a second start.
    frames.shift()();
    frames.shift()();
    await flush();
    assert.deepStrictEqual(sent, ['start']);
    ctrl.destroy();
  } finally {
    global.requestAnimationFrame = oldRaf;
    global.setTimeout = oldSetTimeout;
  }
});

function lostLeaseHarness() {
  var h = {
    now: 1000000,
    perf: 5000,
    tick: null,
    timers: [],
    sent: [],
    old: {
      setInterval: global.setInterval,
      clearInterval: global.clearInterval,
      setTimeout: global.setTimeout,
      clearTimeout: global.clearTimeout,
      now: Date.now,
    },
  };
  Date.now = function () { return h.now; };
  global.setInterval = function (callback) { h.tick = callback; return 1; };
  global.clearInterval = function () {};
  global.setTimeout = function (callback, delay) { h.timers.push({ callback: callback, delay: delay }); return h.timers.length; };
  global.clearTimeout = function () {};
  h.advance = function (ms) { h.now += ms; h.perf += ms; };
  h.restore = function () {
    Date.now = h.old.now;
    global.setInterval = h.old.setInterval;
    global.clearInterval = h.old.clearInterval;
    global.setTimeout = h.old.setTimeout;
    global.clearTimeout = h.old.clearTimeout;
  };
  h.create = function (doc) {
    return timer.create({
      url: '/censorly/9/timing/',
      document: doc,
      getAnonKey: function () { return ''; },
      getCsrf: function () { return ''; },
      storage: memoryStorage(),
      clock: { now: function () { return h.perf; } },
      fetch: function (url, init) {
        var body = JSON.parse(init.body);
        h.sent.push(body);
        if (h.offline) return Promise.reject(new TypeError('Failed to fetch'));
        // The server let the lease expire: heartbeats did not get through.
        var running = body.action === 'start';
        return Promise.resolve({ status: 200, json: function () {
          return Promise.resolve({
            ok: true, exists: true, accumulated_ms: 0,
            status: running ? 'running' : 'auto_paused', is_authoritative: running,
          });
        } });
      },
      listenDocument: false,
      enableBroadcast: false,
      bootstrap: { status: 'running', is_authoritative: true, exists: true },
    });
  };
  h.runZeroDelayTimers = function () {
    var due = h.timers.filter(function (item) { return item.delay === 0; });
    h.timers = h.timers.filter(function (item) { return item.delay !== 0; });
    due.forEach(function (item) { item.callback(); });
  };
  return h;
}

asyncTest(async function testRestartAfterLostLeaseClaimsUnconfirmedVisibleTime() {
  var h = lostLeaseHarness();
  try {
    var ctrl = h.create({ visibilityState: 'visible', addEventListener: function () {} });
    h.advance(40000);
    h.tick();
    await flush();
    assert.strictEqual(h.sent[0].action, 'heartbeat');
    assert.strictEqual(ctrl.unconfirmedMs(), 40000);

    h.advance(5000);
    h.runZeroDelayTimers();
    await flush();
    var start = h.sent[h.sent.length - 1];
    assert.strictEqual(start.action, 'start');
    assert.strictEqual(start.claimed_ms, 45000);
    // The server confirmed the clock again; nothing left to claim.
    assert.strictEqual(ctrl.unconfirmedMs(), 0);
    ctrl.destroy();
  } finally {
    h.restore();
  }
});

async function lostNetworkThenRestart(allowOffline) {
  var h = lostLeaseHarness();
  try {
    var ctrl = h.create({ visibilityState: 'visible', addEventListener: function () {} });
    ctrl.allowOfflineCredit(allowOffline);
    h.offline = true;
    h.advance(40000);
    h.tick();
    await flush();
    assert.strictEqual(ctrl.offlineClaimPending(), true);
    h.offline = false;
    for (var i = 0; i < 6 && !h.sent.some(function (b) { return b.action === 'start'; }); i++) {
      h.advance(5000);
      var due = h.timers;
      h.timers = [];
      due.forEach(function (item) { item.callback(); });
      h.tick();
      await flush();
    }
    var start = h.sent.filter(function (b) { return b.action === 'start'; }).pop();
    // The authoritative start settled the claim for the offline stretch.
    assert.strictEqual(ctrl.offlineClaimPending(), false);
    ctrl.destroy();
    return start;
  } finally {
    h.restore();
  }
}

asyncTest(async function testStartAfterNetworkLossIsMarkedOfflineOnlyWhenAllowed() {
  var allowed = await lostNetworkThenRestart(true);
  assert.ok(allowed, 'a start followed the network loss');
  assert.strictEqual(allowed.offline, true);
  assert.ok(allowed.claimed_ms > 40000, allowed.claimed_ms);
  var plain = await lostNetworkThenRestart(false);
  assert.ok(plain, 'a start followed the network loss');
  assert.strictEqual(plain.offline, undefined);
});

asyncTest(async function testHiddenTimeIsNeverClaimed() {
  var h = lostLeaseHarness();
  try {
    var doc = { visibilityState: 'visible', addEventListener: function () {} };
    var ctrl = h.create(doc);
    h.advance(40000);
    h.tick();
    await flush();
    assert.strictEqual(ctrl.unconfirmedMs(), 40000);

    doc.visibilityState = 'hidden';
    ctrl.onHidden();
    await flush();
    assert.strictEqual(ctrl.unconfirmedMs(), 0);
    h.advance(600000);
    doc.visibilityState = 'visible';
    h.timers = [];
    ctrl.onVisible();
    await flush();
    var start = h.sent[h.sent.length - 1];
    assert.strictEqual(start.action, 'start');
    assert.strictEqual(start.claimed_ms, 0);
    ctrl.destroy();
  } finally {
    h.restore();
  }
});

asyncTest(async function testUnconfirmedTimeStopsAtTheIdleLimit() {
  var h = lostLeaseHarness();
  try {
    var ctrl = h.create({ visibilityState: 'visible', addEventListener: function () {} });
    h.advance(30000);
    h.tick();
    await flush();
    h.advance(3600000);
    assert.strictEqual(ctrl.unconfirmedMs(), timer.IDLE_MS);
    ctrl.destroy();
  } finally {
    h.restore();
  }
});

asyncTest(async function testIdleVisibleTabPausesAndActivityRestarts() {
  var oldSetInterval = global.setInterval;
  var oldClearInterval = global.clearInterval;
  var oldNow = Date.now;
  var now = 1000000;
  var tick = null;
  var sent = [];
  Date.now = function () { return now; };
  global.setInterval = function (callback) { tick = callback; return 1; };
  global.clearInterval = function () {};
  try {
    var ctrl = timer.create({
      url: '/censorly/7/timing/',
      document: { visibilityState: 'visible', addEventListener: function () {} },
      getAnonKey: function () { return ''; },
      getCsrf: function () { return ''; },
      storage: memoryStorage(),
      idleMs: 60000,
      fetch: function (url, init) {
        var action = JSON.parse(init.body).action;
        sent.push(action);
        var running = action !== 'auto_pause';
        return Promise.resolve({ status: 200, json: function () {
          return Promise.resolve({ ok: true, exists: true, status: running ? 'running' : 'auto_paused', is_authoritative: running });
        } });
      },
      listenDocument: false,
      enableBroadcast: false,
      bootstrap: { status: 'running', is_authoritative: true, exists: true },
    });
    now += 30000;
    tick();
    await flush();
    assert.deepStrictEqual(sent, ['heartbeat']);

    now += 61000;
    tick();
    await flush();
    assert.deepStrictEqual(sent, ['heartbeat', 'auto_pause']);
    assert.strictEqual(ctrl.state().status, 'auto_paused');
    // Idle never locks the board.
    assert.strictEqual(ctrl.state().resume_required, false);
    // Background recovery must not restart an idle tab.
    ctrl.startIfAllowed();
    await flush();
    assert.deepStrictEqual(sent, ['heartbeat', 'auto_pause']);

    now += 5000;
    ctrl.noteActivity();
    await flush();
    assert.deepStrictEqual(sent, ['heartbeat', 'auto_pause', 'start']);
    assert.strictEqual(ctrl.state().status, 'running');
    ctrl.destroy();
  } finally {
    Date.now = oldNow;
    global.setInterval = oldSetInterval;
    global.clearInterval = oldClearInterval;
  }
});

function reportingTimer(fetchImpl, extra) {
  var options = {
    url: '/censorly/7/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return 'csrf'; },
    storage: memoryStorage(),
    fetch: fetchImpl,
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    reportProblems: true,
    bootstrap: { status: 'auto_paused', exists: false },
  };
  Object.keys(extra || {}).forEach(function (key) { options[key] = extra[key]; });
  return timer.create(options);
}

function bodyOf(init) {
  if (!init || !init.body) return {};
  if (init.body.charAt(0) === '{') return JSON.parse(init.body);
  // Keepalive start retries are form-encoded.
  var out = {};
  new URLSearchParams(init.body).forEach(function (value, key) { out[key] = value; });
  return out;
}

asyncTest(async function testStartFailureIsReportedOnceWithDiagnostics() {
  var oldSetTimeout = global.setTimeout;
  var retries = [];
  var recoveries = [];
  var reports = [];
  global.setTimeout = function (callback, delay) {
    (delay < timer.HEARTBEAT_MS ? retries : recoveries).push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push({ body: body, init: init });
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      return Promise.resolve({ status: 403, json: function () {
        return Promise.resolve({ ok: false, error: 'club_required' });
      } });
    });
    ctrl.startIfAllowed();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    // The recovery round may still heal a short outage: no alert yet.
    assert.strictEqual(reports.length, 0);
    recoveries.shift()();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    assert.strictEqual(reports.length, 1);
    var report = reports[0].body;
    assert.strictEqual(report.reason, 'start_failed');
    assert.strictEqual(report.details.last_status, 403);
    assert.strictEqual(report.details.last_error, 'club_required');
    assert.strictEqual(report.details.start_attempts, 12);
    assert.strictEqual(report.details.failed_start_rounds, 2);
    // A 403 is an answer: the connection worked.
    assert.ok(report.details.last_ok_age_s < 5);
    assert.strictEqual(reports[0].init.keepalive, true);
    assert.strictEqual(reports[0].init.headers['X-CSRFToken'], 'csrf');
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
  }
});

asyncTest(async function testSafariAbortAtTheDeadlineCountsAsATimeout() {
  // iOS Safari (2026-12-14, /ladder/160/) rejects with AbortError when
  // AbortSignal.timeout fires. Taken as some other failure, the timeout
  // never grew: still 10 s after twelve failed starts.
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 5000000;
  var retries = [];
  var recoveries = [];
  var reports = [];
  Date.now = function () { return now; };
  global.setTimeout = function (callback, delay) {
    (delay < timer.HEARTBEAT_MS ? retries : recoveries).push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      now += 30000;
      var err = new Error('The operation was aborted.');
      err.name = 'AbortError';
      return Promise.reject(err);
    });
    ctrl.startIfAllowed();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    recoveries.shift()();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    assert.strictEqual(reports.length, 1);
    assert.strictEqual(reports[0].details.last_error_name, 'TimeoutError');
    assert.strictEqual(reports[0].details.request_timeout_s, 30);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    Date.now = oldNow;
  }
});

asyncTest(async function testReportIsDatedOnTheServerClock() {
  // The browser can hold the report itself until the link is back; dated on
  // the server clock, the server sees how late it arrived.
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 6000000;
  var retries = [];
  var recoveries = [];
  var reports = [];
  Date.now = function () { return now; };
  global.setTimeout = function (callback, delay) {
    (delay < timer.HEARTBEAT_MS ? retries : recoveries).push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      return Promise.resolve({ status: 403, json: function () {
        return Promise.resolve({ ok: false, error: 'club_required', server_ms: now + 7000 });
      } });
    });
    ctrl.startIfAllowed();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    recoveries.shift()();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    assert.strictEqual(reports.length, 1);
    assert.strictEqual(reports[0].details.built_at_server_ms, now + 7000);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    Date.now = oldNow;
  }
});

asyncTest(async function testStartFailureReportTellsHowLongTheServerWasSilent() {
  // iOS Brave, 2026-11-21: the phone lost its connection for 3.5 min. Every
  // start failed with TypeError and the report arrived once the link was
  // back, so it has to say how long nothing had answered.
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 7000000;
  var retries = [];
  var recoveries = [];
  var reports = [];
  var probes = 0;
  Date.now = function () { return now; };
  global.setTimeout = function (callback, delay) {
    (delay < timer.HEARTBEAT_MS ? retries : recoveries).push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      if (url === '/meta/deploy-version/') probes += 1;
      else now += 10000;
      return Promise.reject(new TypeError('Load failed'));
    }, { probeUrl: '/meta/deploy-version/' });
    ctrl.startIfAllowed();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    recoveries.shift()();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    assert.strictEqual(reports.length, 1);
    assert.strictEqual(reports[0].details.last_network, true);
    assert.strictEqual(reports[0].details.last_error_name, 'TypeError');
    assert.ok(reports[0].details.last_ok_age_s >= 90, reports[0].details.last_ok_age_s);
    // The rest of the site did not answer either: the player was offline.
    assert.ok(probes >= 2, probes);
    assert.ok(reports[0].details.site_ok_age_s >= 90, reports[0].details.site_ok_age_s);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    Date.now = oldNow;
  }
});

asyncTest(async function testStartFailureReportTellsTheSiteStillAnswered() {
  // Only the timer endpoint fails while the rest of the site answers: that
  // is a timer bug, and the report must not look like the player was offline.
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 9000000;
  var retries = [];
  var recoveries = [];
  var reports = [];
  Date.now = function () { return now; };
  global.setTimeout = function (callback, delay) {
    (delay < timer.HEARTBEAT_MS ? retries : recoveries).push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      if (url === '/meta/deploy-version/') {
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ version: 'x' }); } });
      }
      now += 10000;
      return Promise.reject(new TypeError('Load failed'));
    }, { probeUrl: '/meta/deploy-version/' });
    ctrl.startIfAllowed();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    recoveries.shift()();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    assert.strictEqual(reports.length, 1);
    assert.ok(reports[0].details.last_ok_age_s >= 90, reports[0].details.last_ok_age_s);
    assert.ok(reports[0].details.site_ok_age_s < 30, reports[0].details.site_ok_age_s);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    Date.now = oldNow;
  }
});

asyncTest(async function testHealWaitsForStartRetryAndKeepaliveTakesOver() {
  // iOS Safari 18: plain timing fetches hung until our 10 s abort while the
  // keepalive report got through. Every start retry is scheduled a few
  // hundred ms after the failure, and the active player's next tap healed
  // in that gap: the round restarted at attempt 1, so the keepalive attempt
  // was never sent and the clock stayed stopped (5 failures, 0 keepalive).
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 5000000;
  var retries = [];
  var sends = [];
  var reports = [];
  Date.now = function () { return now; };
  global.setTimeout = function (callback, delay) {
    if (delay < timer.HEARTBEAT_MS) retries.push(callback);
    return retries.length + 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      sends.push({ action: body.action, keepalive: init.keepalive, event_id: body.event_id });
      if (!init.keepalive) {
        now += 10000;
        var err = new Error('Fetch is aborted');
        err.name = 'AbortError';
        return Promise.reject(err);
      }
      return Promise.resolve({ status: 200, json: function () {
        return Promise.resolve({ ok: true, status: 'running', is_authoritative: true, exists: true });
      } });
    }, { bootstrap: { status: 'running', is_authoritative: true, exists: true } });
    ctrl.applySnapshot({ status: 'auto_paused', is_authoritative: false, exists: true });
    ctrl.noteActivity();
    now += 11000;
    ctrl.noteActivity();
    await flush();
    assert.strictEqual(sends.length, 1);
    assert.strictEqual(retries.length, 1);

    // Taps during the retry gap, even a minute into the stop, leave the
    // round alone and do not alert.
    now += 50000;
    ctrl.noteActivity();
    await flush();
    assert.strictEqual(sends.length, 1);
    assert.deepStrictEqual(reports, []);

    retries.shift()();
    await flush();
    assert.deepStrictEqual(sends.map(function (s) { return s.keepalive; }), [false, true]);
    assert.strictEqual(sends[1].action, 'start');
    assert.strictEqual(ctrl.state().status, 'running');

    // Plain requests would hang again: later events stay on keepalive.
    ctrl.pauseManual();
    await flush();
    assert.strictEqual(sends[2].action, 'pause');
    assert.strictEqual(sends[2].keepalive, true);
    ctrl.destroy();
  } finally {
    Date.now = oldNow;
    global.setTimeout = oldSetTimeout;
  }
});

asyncTest(async function testVisibilityDuringStartInFlightKeepsItsEvent() {
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 7000000;
  var retries = [];
  var starts = [];
  var hanging = null;
  Date.now = function () { return now; };
  global.setTimeout = function (callback, delay) {
    if (delay < timer.HEARTBEAT_MS) retries.push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      starts.push(body.event_id);
      if (starts.length === 1) return Promise.reject(new TypeError('Failed to fetch'));
      return new Promise(function (resolve, reject) { hanging = reject; });
    });
    ctrl.startIfAllowed();
    await flush();
    assert.strictEqual(starts.length, 1);
    retries.shift()();
    await flush();
    assert.strictEqual(starts.length, 2);

    // E.g. a tab switch back while the retry is still waiting for the server.
    ctrl.onVisible();
    await flush();
    retries.length = 0;
    hanging(new TypeError('Failed to fetch'));
    await flush();
    assert.strictEqual(starts.length, 2, 'no extra start bypassing the backoff');
    assert.strictEqual(retries.length, 1);
    retries.shift()();
    await flush();
    assert.strictEqual(starts.length, 3);
    assert.strictEqual(starts[2], starts[1], 'the retry reuses the in-flight event');
    ctrl.destroy();
  } finally {
    Date.now = oldNow;
    global.setTimeout = oldSetTimeout;
  }
});

asyncTest(async function testHangingStartUsesAllAttemptsWithFreshEvents() {
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 1000000;
  var retries = [];
  var recoveries = [];
  var reports = [];
  var startIds = [];
  Date.now = function () { return now; };
  global.setTimeout = function (callback, delay) {
    (delay < timer.HEARTBEAT_MS ? retries : recoveries).push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      startIds.push(body.event_id);
      // Each request hangs until REQUEST_TIMEOUT_MS aborts it (iOS Safari
      // on a dead connection).
      now += 10000;
      return Promise.reject(new TypeError('Load failed'));
    });
    ctrl.startIfAllowed();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    // Six hanging attempts already outlast the retry window.
    assert.strictEqual(startIds.length, 6);
    assert.ok(new Set(startIds).size > 1);
    assert.strictEqual(reports.length, 0);
    recoveries.shift()();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    assert.strictEqual(startIds.length, 12);
    assert.strictEqual(reports.length, 1);
    assert.strictEqual(reports[0].reason, 'start_failed');
    assert.strictEqual(reports[0].details.start_attempts, 6);
    assert.strictEqual(reports[0].details.last_network, true);
    assert.strictEqual(reports[0].details.last_error_name, 'TypeError');
    assert.strictEqual(reports[0].details.last_failure_age_s, 0);
    assert.strictEqual(reports[0].details.start_failures, 12);
    ctrl.destroy();
  } finally {
    Date.now = oldNow;
    global.setTimeout = oldSetTimeout;
  }
});

asyncTest(async function testStartRetriesAlternateKeepaliveAfterNetworkErrors() {
  var oldSetTimeout = global.setTimeout;
  var retries = [];
  var sends = [];
  global.setTimeout = function (callback, delay) {
    if (delay < timer.HEARTBEAT_MS) retries.push(callback);
    return 1;
  };
  try {
    // Safari on macOS rejected plain start fetches at once, while the
    // keepalive report to the same URL went through.
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      sends.push({ keepalive: init.keepalive, body: body });
      if (!init.keepalive) return Promise.reject(new TypeError('Load failed'));
      return Promise.resolve({ status: 200, json: function () {
        return Promise.resolve({ ok: true, status: 'running', is_authoritative: true, exists: true });
      } });
    });
    ctrl.startIfAllowed();
    await flush();
    while (retries.length) {
      retries.shift()();
      await flush();
    }
    assert.deepStrictEqual(sends.map(function (s) { return s.keepalive; }), [false, true]);
    assert.strictEqual(sends[1].body.event_id, sends[0].body.event_id);
    assert.strictEqual(sends[1].body.action, 'start');
    assert.strictEqual(ctrl.state().status, 'running');
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
  }
});

function queueTimer(fetchImpl, doc) {
  return timer.create({
    url: '/censorly/7/timing/',
    document: doc || { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return 'csrf'; },
    storage: memoryStorage(),
    fetch: fetchImpl,
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    bootstrap: { status: 'running', is_authoritative: true, exists: true },
  });
}

function eventBodyOf(init) {
  return init.body.charAt(0) === '{'
    ? JSON.parse(init.body)
    : Object.fromEntries(new URLSearchParams(init.body));
}

asyncTest(async function testEventTooOldToSendIsFailedNotSpunOn() {
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 1000000;
  var nowCalls = 0;
  var sent = [];
  // The bug was a synchronous endless loop; a throwing clock ends it.
  Date.now = function () {
    nowCalls += 1;
    if (nowCalls > 10000) throw new Error('spin');
    return now;
  };
  global.setTimeout = function (callback) { Promise.resolve().then(callback); return 1; };
  try {
    var pauses = 0;
    var ctrl = queueTimer(function (url, init) {
      var body = eventBodyOf(init);
      sent.push(body.action);
      if (body.action === 'pause' && (pauses += 1) === 1) {
        return Promise.resolve().then(function () {
          now += 15000;
          throw new TypeError('Load failed');
        });
      }
      now += 9000;
      return Promise.resolve({ status: 200, json: function () {
        return Promise.resolve({ ok: true, exists: true, status: 'manually_paused', manually_paused: true });
      } });
    });
    ctrl.pauseManual();
    // Queued behind a pause that needs 24 s to get through.
    var resumed = ctrl.resumeManual();
    await resumed;
    assert.ok(nowCalls < 10000);
    assert.deepStrictEqual(sent, ['pause', 'pause']);
    // The deliberate pause stays until a resume gets through.
    assert.strictEqual(ctrl.state().manually_paused, true);
    ctrl.destroy();
  } finally {
    Date.now = oldNow;
    global.setTimeout = oldSetTimeout;
  }
});

asyncTest(async function testRejectedEventDoesNotBlockQueueWhileOnLineIsStuck() {
  var oldNavigator = Object.getOwnPropertyDescriptor(global, 'navigator');
  var oldSetTimeout = global.setTimeout;
  Object.defineProperty(global, 'navigator', { configurable: true, value: { onLine: false } });
  global.setTimeout = function () { return 1; };
  var sent = [];
  try {
    var ctrl = queueTimer(function (url, init) {
      var body = eventBodyOf(init);
      sent.push(body.action);
      if (body.action === 'pause') {
        return Promise.resolve({ status: 403, json: function () {
          return Promise.resolve({ ok: false, error: 'club_required' });
        } });
      }
      return Promise.resolve({ status: 200, json: function () {
        return Promise.resolve({ ok: true, exists: true, status: 'running', is_authoritative: true });
      } });
    });
    var paused = await ctrl.pauseManual();
    assert.strictEqual(paused.error, 'club_required');
    await ctrl.resumeManual();
    assert.deepStrictEqual(sent, ['pause', 'resume']);
    assert.strictEqual(ctrl.state().status, 'running');
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    if (oldNavigator) Object.defineProperty(global, 'navigator', oldNavigator);
    else delete global.navigator;
  }
});

asyncTest(async function testStartFailingWhileHiddenIsRetriedOnVisible() {
  var oldSetTimeout = global.setTimeout;
  var reports = [];
  var starts = 0;
  global.setTimeout = function () { return 1; };
  var doc = { visibilityState: 'visible', addEventListener: function () {} };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      starts += 1;
      if (starts === 1) {
        // The player switches away while the start is in flight.
        doc.visibilityState = 'hidden';
        return Promise.reject(new TypeError('Load failed'));
      }
      return Promise.resolve({ status: 200, json: function () {
        return Promise.resolve({ ok: true, exists: true, status: 'running', is_authoritative: true });
      } });
    }, { document: doc });
    ctrl.startIfAllowed();
    await flush();
    assert.strictEqual(reports.length, 0);
    doc.visibilityState = 'visible';
    ctrl.onVisible();
    await flush();
    assert.strictEqual(starts, 2);
    assert.strictEqual(ctrl.state().status, 'running');
    assert.strictEqual(reports.length, 0);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
  }
});

asyncTest(async function testReloadRequiredReloadsOnceThenStopsAndAsksForReload() {
  var oldSetTimeout = global.setTimeout;
  var timers = [];
  var reports = [];
  var starts = 0;
  var reloads = 0;
  global.setTimeout = function (callback) { timers.push(callback); return timers.length; };
  // sessionStorage survives the reload, so both page loads share it.
  var storage = memoryStorage();
  function finishedGameFetch(url, init) {
    var body = bodyOf(init);
    if (body.action === 'client_report') {
      reports.push(body);
      return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
    }
    starts += 1;
    // The page was rendered as an official play of an already finished game.
    return Promise.resolve({ status: 409, json: function () {
      return Promise.resolve({ ok: false, error: 'replay_required', reload_required: true });
    } });
  }
  function load(extra) {
    var options = { storage: storage, reload: function () { reloads += 1; } };
    Object.keys(extra || {}).forEach(function (key) { options[key] = extra[key]; });
    return reportingTimer(finishedGameFetch, options);
  }
  try {
    // E.g. a tab restored from the HTTP cache with pre-finish HTML.
    var stale = load();
    stale.startIfAllowed();
    await flush();
    assert.strictEqual(reloads, 1);
    stale.destroy();

    // The reloaded page still disagrees with the server: no reload loop.
    var errorEl = { hidden: true, textContent: '' };
    var popover = { hidden: true };
    var ctrl = load({ errorEl: errorEl, popover: popover });
    ctrl.startIfAllowed();
    await flush();
    for (var i = 0; i < 5 && timers.length; i++) {
      timers.splice(0).forEach(function (callback) { callback(); });
      ctrl.onVisible();
      ctrl.noteActivity();
      await flush();
    }
    assert.strictEqual(reloads, 1);
    assert.strictEqual(starts, 2);
    assert.strictEqual(reports.length, 0);
    assert.strictEqual(errorEl.hidden, false);
    assert.ok(errorEl.textContent.indexOf('Обновите') >= 0);
    assert.strictEqual(popover.hidden, false);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
  }
});

asyncTest(async function testTimerUnavailableStopsAtOnceAndReportsOnce() {
  // Криптик in the Abyss (2026-12-17): the server had no timer for the page,
  // and every client retried the 404 dozens of times before reporting it.
  var oldSetTimeout = global.setTimeout;
  var timers = [];
  var reports = [];
  var starts = 0;
  var reloads = 0;
  global.setTimeout = function (callback) { timers.push(callback); return timers.length; };
  function missingFetch(url, init) {
    var body = bodyOf(init);
    if (body.action === 'client_report') {
      reports.push(body);
      return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
    }
    starts += 1;
    return Promise.resolve({ status: 404, json: function () {
      return Promise.resolve({ ok: false, error: 'missing', timer_unavailable: true });
    } });
  }
  var errorEl = { hidden: true, textContent: '' };
  var popover = { hidden: true };
  var ctrl = reportingTimer(missingFetch, {
    errorEl: errorEl, popover: popover, reload: function () { reloads += 1; },
  });
  try {
    ctrl.startIfAllowed();
    await flush();
    for (var i = 0; i < 5 && timers.length; i++) {
      timers.splice(0).forEach(function (callback) { callback(); });
      ctrl.onVisible();
      ctrl.noteActivity();
      await flush();
    }
    assert.strictEqual(starts, 1);
    assert.strictEqual(reloads, 0);
    assert.strictEqual(reports.length, 1);
    assert.strictEqual(reports[0].reason, 'timer_unavailable');
    assert.strictEqual(reports[0].details.last_error, 'missing');
    assert.strictEqual(reports[0].details.last_status, 404);
    assert.strictEqual(errorEl.hidden, false);
    assert.ok(errorEl.textContent.indexOf('нет таймера') >= 0);
    assert.strictEqual(popover.hidden, false);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
  }
});

asyncTest(async function testAcceptedButStoppedStartIsReported() {
  var reports = [];
  var ctrl = reportingTimer(function (url, init) {
    var body = bodyOf(init);
    if (body.action === 'client_report') {
      reports.push(body);
      return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
    }
    // E.g. the server ignored a start whose seq it considered stale.
    return Promise.resolve({ status: 200, json: function () {
      return Promise.resolve({ ok: true, exists: true, status: 'auto_paused', is_authoritative: false });
    } });
  });
  ctrl.startIfAllowed();
  await flush();
  assert.strictEqual(reports.length, 1);
  assert.strictEqual(reports[0].reason, 'start_not_running');
  assert.strictEqual(reports[0].details.response_status, 'auto_paused');
  ctrl.destroy();
});

asyncTest(async function testStartIgnoredAsStaleIsResentAboveServerSeq() {
  // Firefox on Android restored a tab whose stored seq was behind the server.
  var reports = [];
  var starts = [];
  var serverSeq = 101;
  var ctrl = reportingTimer(function (url, init) {
    var body = bodyOf(init);
    if (body.action === 'client_report') {
      reports.push(body);
      return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
    }
    var seq = Number(body.seq);
    starts.push(seq);
    var stale = seq <= serverSeq;
    if (!stale) serverSeq = seq;
    return Promise.resolve({ status: 200, json: function () {
      return Promise.resolve({
        ok: true, exists: true, session_seq: serverSeq,
        status: stale ? 'auto_paused' : 'running', is_authoritative: !stale,
      });
    } });
  });
  ctrl.startIfAllowed();
  await flush();
  await flush();
  assert.deepStrictEqual(starts, [1, 102]);
  assert.strictEqual(reports.length, 0);
  assert.strictEqual(ctrl.state().status, 'running');
  ctrl.destroy();
});

asyncTest(async function testStartIgnoredAsStaleIsResentOnlyOnce() {
  var reports = [];
  var starts = 0;
  var ctrl = reportingTimer(function (url, init) {
    var body = bodyOf(init);
    if (body.action === 'client_report') {
      reports.push(body);
      return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
    }
    starts += 1;
    return Promise.resolve({ status: 200, json: function () {
      return Promise.resolve({
        ok: true, exists: true, session_seq: Number(body.seq) + 50,
        status: 'auto_paused', is_authoritative: false,
      });
    } });
  });
  ctrl.startIfAllowed();
  await flush();
  await flush();
  assert.strictEqual(starts, 2);
  assert.strictEqual(reports.length, 1);
  assert.strictEqual(reports[0].reason, 'start_not_running');
  ctrl.destroy();
});

asyncTest(async function testWatchdogReportsVisiblePageWhoseClockNeverRan() {
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 5000000;
  var watchdogs = [];
  var reports = [];
  Date.now = function () { return now; };
  global.setTimeout = function (callback, delay) {
    if (delay >= 30000) watchdogs.push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      // GET and start never answer: the clock cannot run.
      return new Promise(function () {});
    }, { listenDocument: false });
    ctrl.boot();
    assert.strictEqual(watchdogs.length, 1);
    now += 31000;
    watchdogs.shift()();
    await flush();
    assert.strictEqual(reports.length, 1);
    assert.strictEqual(reports[0].reason, 'never_started');
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    Date.now = oldNow;
  }
});

asyncTest(async function testWatchdogThatFiresLongAfterItsDueTimeDoesNotReport() {
  // Chrome on Windows, 2026-11-15 (/salad/79/): a 'visible' page had its
  // timers held for ~90 s and reported never_started the moment they thawed.
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 5100000;
  var watchdogs = [];
  var reports = [];
  Date.now = function () { return now; };
  global.setTimeout = function (callback, delay) {
    if (delay >= 30000) watchdogs.push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      return new Promise(function () {});
    }, { listenDocument: false });
    ctrl.boot();
    now += 121000;
    watchdogs.shift()();
    await flush();
    assert.deepStrictEqual(reports, []);
    assert.strictEqual(watchdogs.length, 1, 'the watchdog starts counting again');
    // Still no clock 30 s after the thaw: that is a real problem.
    now += 31000;
    watchdogs.shift()();
    await flush();
    assert.strictEqual(reports.length, 1);
    assert.strictEqual(reports[0].reason, 'never_started');
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    Date.now = oldNow;
  }
});

asyncTest(async function testWatchdogLeavesAHangingStartToTheStartPolicy() {
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 5200000;
  var watchdogs = [];
  var retries = [];
  var reports = [];
  var starts = 0;
  Date.now = function () { return now; };
  global.setTimeout = function (callback, delay) {
    if (delay >= 30000) watchdogs.push(callback);
    else if (delay < timer.HEARTBEAT_MS && delay !== 10000) retries.push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      if (body.action === 'start') starts += 1;
      return new Promise(function () {});
    }, { listenDocument: false });
    ctrl.boot();
    ctrl.startIfAllowed();
    await flush();
    assert.strictEqual(starts, 1);
    now += 31000;
    watchdogs.shift()();
    await flush();
    assert.deepStrictEqual(reports, [], 'a start in progress is not reported as never started');
    assert.strictEqual(watchdogs.length, 1);
    assert.ok(retries.length >= 1, 'the overdue start was given up and a retry scheduled');
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    Date.now = oldNow;
  }
});

asyncTest(async function testHangingSnapshotGetDoesNotKeepTheStartFromBeingSent() {
  // Chrome on Android, 2026-11-03: the boot GET never reached the server,
  // the start was never tried and the watchdog reported never_started.
  var oldSetTimeout = global.setTimeout;
  var deadlines = [];
  var starts = 0;
  var answerGet = null;
  global.setTimeout = function (callback, delay) {
    if (delay === 10000) deadlines.push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (!init || !init.method) {
        return new Promise(function (resolve) { answerGet = resolve; });
      }
      if (body.action === 'start') {
        starts += 1;
        return Promise.resolve({ status: 200, json: function () {
          return Promise.resolve({
            ok: true, exists: true, status: 'running', is_authoritative: true, session_id: body.session_id,
          });
        } });
      }
      return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
    });
    ctrl.boot();
    await flush();
    assert.strictEqual(starts, 0, 'the start waits for the snapshot first');
    assert.strictEqual(deadlines.length, 1);
    deadlines.shift()();
    await flush();
    assert.strictEqual(starts, 1, 'after the deadline the start goes ahead');
    assert.strictEqual(ctrl.state().status, 'running');
    // A snapshot that turns up afterwards must not overwrite the started clock.
    answerGet({ ok: true, json: function () {
      return Promise.resolve({ ok: true, exists: true, status: 'auto_paused', is_authoritative: false });
    } });
    await flush();
    assert.strictEqual(ctrl.state().status, 'running');
    assert.strictEqual(starts, 1);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
  }
});

asyncTest(async function testHealthyTimerSendsNoReports() {
  var oldSetTimeout = global.setTimeout;
  var oldNow = Date.now;
  var now = 7000000;
  var watchdogs = [];
  var reports = [];
  Date.now = function () { return now; };
  global.setTimeout = function (callback, delay) {
    if (delay >= 30000) watchdogs.push(callback);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') reports.push(body);
      return Promise.resolve({ status: 200, json: function () {
        return Promise.resolve({ ok: true, exists: true, status: 'running', is_authoritative: true });
      } });
    });
    ctrl.boot();
    await flush();
    ctrl.startIfAllowed();
    await flush();
    now += 31000;
    while (watchdogs.length) watchdogs.shift()();
    await flush();
    assert.strictEqual(ctrl.state().status, 'running');
    assert.deepStrictEqual(reports, []);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    Date.now = oldNow;
  }
});

asyncTest(async function testStartWhoseAbortNeverFiresIsRetried() {
  // Firefox on iOS, 2026-11-08 (/salad/75/): the start POST neither answered
  // nor aborted. awaiting_server stayed true for 66 s with one attempt and no
  // failure, so nothing retried it. The stopped-clock check expires it.
  var oldNow = Date.now;
  var oldSetInterval = global.setInterval;
  var oldSetTimeout = global.setTimeout;
  var now = 9500000;
  var checks = [];
  var retries = [];
  var starts = [];
  var answerLate = null;
  Date.now = function () { return now; };
  global.setInterval = function (fn) { checks.push(fn); return checks.length; };
  global.setTimeout = function (fn, delay) {
    if (delay < timer.HEARTBEAT_MS && delay !== 10000) retries.push(fn);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      if (!init || init.method !== 'POST') {
        return Promise.resolve({ status: 200, json: function () {
          return Promise.resolve({ ok: true, exists: true, status: 'auto_paused', is_authoritative: false });
        } });
      }
      starts.push({ id: body.event_id, keepalive: !!init.keepalive });
      var snapshot = { status: 200, json: function () {
        return Promise.resolve({ ok: true, exists: true, status: 'running', is_authoritative: true });
      } };
      if (starts.length === 1) return new Promise(function (resolve) { answerLate = resolve; });
      return Promise.resolve(snapshot);
    }, { bootstrap: { status: 'auto_paused', exists: true } });
    ctrl.boot();
    await flush();
    assert.strictEqual(starts.length, 1);

    now += 5000;
    checks[0]();
    await flush();
    assert.strictEqual(retries.length, 0, 'within its timeout the request may still answer');

    now += 8000;
    checks[0]();
    await flush();
    assert.strictEqual(retries.length, 1);
    retries.shift()();
    await flush();
    assert.strictEqual(starts.length, 2);
    assert.strictEqual(starts[1].id, starts[0].id, 'the retry can be deduplicated');
    assert.strictEqual(starts[1].keepalive, true, 'a timed-out start retries via keepalive');
    assert.strictEqual(ctrl.state().status, 'running');

    // The hung request answering after all changes nothing.
    answerLate({ status: 200, json: function () {
      return Promise.resolve({ ok: true, exists: true, status: 'auto_paused', is_authoritative: false });
    } });
    await flush();
    assert.strictEqual(ctrl.state().status, 'running');
    ctrl.destroy();
  } finally {
    Date.now = oldNow;
    global.setInterval = oldSetInterval;
    global.setTimeout = oldSetTimeout;
  }
});

asyncTest(async function testTimedOutStartGivesTheRetryALongerDeadline() {
  // Yandex on Android, 2026-11-15 (/replacements/167/): starts reached the
  // server up to 27 s after they were sent; at a fixed 10 s every one failed.
  var oldNow = Date.now;
  var oldSetInterval = global.setInterval;
  var oldSetTimeout = global.setTimeout;
  var now = 9600000;
  var checks = [];
  var retries = [];
  var answers = [];
  Date.now = function () { return now; };
  global.setInterval = function (fn) { checks.push(fn); return checks.length; };
  global.setTimeout = function (fn, delay) {
    if (delay < timer.HEARTBEAT_MS && delay !== 10000) retries.push(fn);
    return 1;
  };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      if (!init || init.method !== 'POST') {
        return Promise.resolve({ status: 200, json: function () {
          return Promise.resolve({ ok: true, exists: true, status: 'auto_paused', is_authoritative: false });
        } });
      }
      return new Promise(function (resolve) { answers.push(resolve); });
    }, { bootstrap: { status: 'auto_paused', exists: true } });
    ctrl.boot();
    await flush();
    assert.strictEqual(answers.length, 1);
    now += 13000;
    checks[0]();
    await flush();
    assert.strictEqual(retries.length, 1, 'the first start times out at 10 s');
    retries.shift()();
    await flush();
    assert.strictEqual(answers.length, 2);

    now += 13000;
    checks[0]();
    await flush();
    assert.strictEqual(retries.length, 0, 'the retry waits longer than the first attempt');
    answers[1]({ status: 200, json: function () {
      return Promise.resolve({ ok: true, exists: true, status: 'running', is_authoritative: true });
    } });
    await flush();
    assert.strictEqual(ctrl.state().status, 'running');
    ctrl.destroy();
  } finally {
    Date.now = oldNow;
    global.setInterval = oldSetInterval;
    global.setTimeout = oldSetTimeout;
  }
});

asyncTest(async function testReturnWithoutVisibilityEventRestartsTheClock() {
  // Chrome on Android, 2026-11-03: the page went hidden (auto_pause sent) and
  // was visible again without any visibilitychange. The clock stayed stopped
  // until taps a minute apart healed it. The periodic check restarts it.
  var oldNow = Date.now;
  var oldSetInterval = global.setInterval;
  var now = 9000000;
  var actions = [];
  var reports = [];
  var checks = [];
  Date.now = function () { return now; };
  global.setInterval = function (fn) { checks.push(fn); return checks.length; };
  try {
    var doc = { visibilityState: 'visible', addEventListener: function () {} };
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      if (!init || init.method !== 'POST') {
        return Promise.resolve({ status: 200, json: function () {
          return Promise.resolve({ ok: true, exists: true, status: 'auto_paused', is_authoritative: false });
        } });
      }
      actions.push(body.action);
      var running = body.action === 'start' || body.action === 'heartbeat';
      return Promise.resolve({ status: 200, json: function () {
        return Promise.resolve({
          ok: true, exists: true,
          status: running ? 'running' : 'auto_paused',
          is_authoritative: running,
        });
      } });
    }, { document: doc, bootstrap: { status: 'auto_paused', exists: true } });
    ctrl.boot();
    await flush();
    assert.strictEqual(ctrl.state().status, 'running');
    assert.strictEqual(checks.length, 1, 'boot starts the stopped-clock check');

    doc.visibilityState = 'hidden';
    ctrl.onHidden('visibilitychange');
    await flush();
    assert.deepStrictEqual(actions, ['start', 'auto_pause']);
    // Back on the page, but the browser announces nothing.
    doc.visibilityState = 'visible';
    now += 5000;
    checks[0]();
    await flush();
    assert.deepStrictEqual(actions, ['start', 'auto_pause', 'start']);
    assert.strictEqual(ctrl.state().status, 'running');
    assert.deepStrictEqual(reports, [], 'the browser may still announce it');
    now += 5000;
    checks[0]();
    await flush();
    assert.strictEqual(reports.length, 1);
    assert.strictEqual(reports[0].reason, 'return_not_signalled');
    assert.strictEqual(reports[0].details.hidden_via, 'visibilitychange');
    assert.strictEqual(reports[0].details.visible_via, 'poll');
    ctrl.destroy();

    // Safari: focus (page already 'visible') right before visibilitychange.
    // The clock starts on focus; the late announcement means no report.
    reports.length = 0;
    actions.length = 0;
    checks.length = 0;
    doc = { visibilityState: 'visible', addEventListener: function () {} };
    ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      if (!init || init.method !== 'POST') {
        return Promise.resolve({ status: 200, json: function () {
          return Promise.resolve({ ok: true, exists: true, status: 'auto_paused', is_authoritative: false });
        } });
      }
      actions.push(body.action);
      var running = body.action === 'start';
      return Promise.resolve({ status: 200, json: function () {
        return Promise.resolve({
          ok: true, exists: true,
          status: running ? 'running' : 'auto_paused',
          is_authoritative: running,
        });
      } });
    }, { document: doc, bootstrap: { status: 'auto_paused', exists: true } });
    ctrl.boot();
    await flush();
    doc.visibilityState = 'hidden';
    ctrl.onHidden('visibilitychange');
    await flush();
    doc.visibilityState = 'visible';
    ctrl.noteActivity();  // stands in for the focus/resume fallbacks
    ctrl.onVisible('visibilitychange');
    await flush();
    assert.deepStrictEqual(actions, ['start', 'auto_pause', 'start']);
    assert.strictEqual(ctrl.state().status, 'running');
    now += 10000;
    checks[0]();
    await flush();
    assert.deepStrictEqual(reports, [], 'a late visibilitychange is not a missing one');

    // iOS Safari, 2026-12-29: focus on a page 'visible' for a moment, then
    // hidden again with no event for either. Nobody is on the page: no report.
    doc.visibilityState = 'hidden';
    ctrl.onHidden('visibilitychange');
    await flush();
    doc.visibilityState = 'visible';
    ctrl.noteActivity();
    await flush();
    doc.visibilityState = 'hidden';
    now += 4000;
    checks[0]();
    await flush();
    assert.deepStrictEqual(reports, [], 'a glance that ended is not a return');
    // The real return, announced this time, runs the clock.
    doc.visibilityState = 'visible';
    ctrl.onVisible('visibilitychange');
    now += 5000;
    checks[0]();
    await flush();
    assert.strictEqual(ctrl.state().status, 'running');
    assert.deepStrictEqual(reports, []);
    ctrl.destroy();
  } finally {
    Date.now = oldNow;
    global.setInterval = oldSetInterval;
  }
});

asyncTest(async function testReturnViaResumeStartsTheClockWithoutReport() {
  // Chrome on Android, 2026-11-09: a frozen page came back with 'resume' and
  // no visibilitychange. The clock starts; that is no missing announcement.
  var oldNow = Date.now;
  var oldSetInterval = global.setInterval;
  var now = 9600000;
  var actions = [];
  var reports = [];
  var checks = [];
  var listeners = {};
  Date.now = function () { return now; };
  global.setInterval = function (fn) { checks.push(fn); return checks.length; };
  try {
    var doc = {
      visibilityState: 'visible',
      addEventListener: function (name, fn) { (listeners[name] = listeners[name] || []).push(fn); },
    };
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      if (!init || init.method !== 'POST') {
        return Promise.resolve({ status: 200, json: function () {
          return Promise.resolve({ ok: true, exists: true, status: 'auto_paused', is_authoritative: false });
        } });
      }
      actions.push(body.action);
      var running = body.action === 'start' || body.action === 'heartbeat';
      return Promise.resolve({ status: 200, json: function () {
        return Promise.resolve({
          ok: true, exists: true,
          status: running ? 'running' : 'auto_paused',
          is_authoritative: running,
        });
      } });
    }, { document: doc, listenDocument: true, bootstrap: { status: 'auto_paused', exists: true } });
    ctrl.boot();
    await flush();
    assert.ok(listeners.resume, 'the timer listens for resume');
    doc.visibilityState = 'hidden';
    listeners.visibilitychange.forEach(function (fn) { fn(); });
    await flush();
    doc.visibilityState = 'visible';
    listeners.resume.forEach(function (fn) { fn(); });
    await flush();
    assert.deepStrictEqual(actions, ['start', 'auto_pause', 'start']);
    assert.strictEqual(ctrl.state().status, 'running');
    now += 10000;
    checks.forEach(function (fn) { fn(); });
    await flush();
    assert.deepStrictEqual(reports, []);
    ctrl.destroy();
  } finally {
    Date.now = oldNow;
    global.setInterval = oldSetInterval;
  }
});

asyncTest(async function testStoppedVisibleClockHealsWithoutTaps() {
  // A player thinking without touching the screen must not wait for the next
  // tap to get the clock going again.
  var oldNow = Date.now;
  var oldSetInterval = global.setInterval;
  var now = 9000000;
  var actions = [];
  var checks = [];
  Date.now = function () { return now; };
  global.setInterval = function (fn) { checks.push(fn); return checks.length; };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (!init || init.method !== 'POST' || body.action === 'client_report') {
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: false }); } });
      }
      actions.push(body.action);
      return Promise.resolve({ status: 200, json: function () {
        return Promise.resolve({ ok: true, exists: true, status: 'running', is_authoritative: true });
      } });
    }, { bootstrap: { status: 'running', is_authoritative: true, exists: true } });
    ctrl.boot();
    await flush();
    actions.length = 0;
    ctrl.applySnapshot({ status: 'auto_paused', is_authoritative: false, exists: true });
    checks[0]();
    now += 5000;
    checks[0]();
    await flush();
    assert.deepStrictEqual(actions, [], 'no restart before the grace period');
    now += 5000;
    checks[0]();
    await flush();
    assert.deepStrictEqual(actions, ['start']);
    assert.strictEqual(ctrl.state().status, 'running');

    // Idle for the full limit: the check leaves the clock alone.
    ctrl.applySnapshot({ status: 'auto_paused', is_authoritative: false, exists: true });
    now += timer.IDLE_MS;
    checks[0]();
    now += 20000;
    checks[0]();
    await flush();
    assert.deepStrictEqual(actions, ['start']);
    ctrl.destroy();
  } finally {
    Date.now = oldNow;
    global.setInterval = oldSetInterval;
  }
});

asyncTest(async function testActivityHealsAStoppedClockAndReportsIt() {
  // The timer ran, then stopped for an unknown reason (e.g. an auto_pause
  // lost while the page was unloading) while the player kept solving.
  var oldNow = Date.now;
  var now = 9000000;
  var actions = [];
  var reports = [];
  Date.now = function () { return now; };
  try {
    var ctrl = reportingTimer(function (url, init) {
      var body = bodyOf(init);
      if (body.action === 'client_report') {
        reports.push(body);
        return Promise.resolve({ status: 200, json: function () { return Promise.resolve({ ok: true }); } });
      }
      actions.push(body.action);
      return Promise.resolve({ status: 200, json: function () {
        return Promise.resolve({ ok: true, exists: true, status: 'running', is_authoritative: true });
      } });
    }, { bootstrap: { status: 'running', is_authoritative: true, exists: true } });
    // Stop the clock locally the way a lost lease does, with no restart.
    ctrl.applySnapshot({ status: 'auto_paused', is_authoritative: false, exists: true });
    assert.strictEqual(ctrl.state().status, 'auto_paused');

    ctrl.noteActivity();
    now += 5000;
    ctrl.noteActivity();
    await flush();
    assert.deepStrictEqual(actions, [], 'no restart before the grace period');

    now += 6000;
    ctrl.noteActivity();
    await flush();
    assert.deepStrictEqual(actions, ['start']);
    assert.strictEqual(ctrl.state().status, 'running');
    assert.deepStrictEqual(reports, [], 'a short stop is healed silently');

    // Stopped again for over a minute of activity: heal and report once.
    ctrl.applySnapshot({ status: 'auto_paused', is_authoritative: false, exists: true });
    ctrl.noteActivity();
    now += 61000;
    ctrl.noteActivity();
    await flush();
    assert.deepStrictEqual(actions, ['start', 'start']);
    assert.strictEqual(reports.length, 1);
    assert.strictEqual(reports[0].reason, 'stopped_while_active');

    // A deliberate pause is left alone.
    ctrl.pauseManual();
    await flush();
    now += 61000;
    ctrl.noteActivity();
    now += 61000;
    ctrl.noteActivity();
    await flush();
    assert.deepStrictEqual(actions, ['start', 'start', 'pause']);
    ctrl.destroy();
  } finally {
    Date.now = oldNow;
  }
});

asyncTest(async function testTimerFailuresNeverLockTheBoard() {
  // Expired lease reported by a heartbeat: restart quietly, no overlay.
  var oldSetInterval = global.setInterval;
  var oldClearInterval = global.clearInterval;
  var heartbeatTick = null;
  global.setInterval = function (callback) { heartbeatTick = callback; return 1; };
  global.clearInterval = function () {};
  var sent = [];
  var ctrl;
  try {
    ctrl = timer.create({
      url: '/censorly/7/timing/',
      document: { visibilityState: 'visible', addEventListener: function () {} },
      getAnonKey: function () { return ''; },
      getCsrf: function () { return ''; },
      storage: memoryStorage(),
      localStorage: memoryStorage(),
      fetch: function (url, init) {
        var body = JSON.parse(init.body);
        sent.push(body);
        var running = body.action !== 'heartbeat';
        return Promise.resolve({ status: 200, json: function () {
          return Promise.resolve({
            ok: true, exists: true, status: running ? 'running' : 'auto_paused',
            is_authoritative: running, manually_paused: false,
          });
        } });
      },
      listenDocument: false,
      enableBroadcast: false,
      bootstrap: { status: 'running', is_authoritative: true, exists: true },
    });
  } finally {
    global.setInterval = oldSetInterval;
    global.clearInterval = oldClearInterval;
  }
  heartbeatTick();
  // The restart is scheduled with setTimeout(0): wait in real time.
  for (var i = 0; i < 100 && sent.length < 2; i++) await new Promise(function (r) { realSetTimeout(r, 5); });
  assert.strictEqual(sent[0].action, 'heartbeat');
  assert.strictEqual(ctrl.state().resume_required, false);
  assert.strictEqual(sent[1] && sent[1].action, 'start');
  for (var j = 0; j < 10 && ctrl.state().status !== 'running'; j++) await Promise.resolve();
  assert.strictEqual(ctrl.state().is_authoritative, true);
  ctrl.destroy();

  // A failed resume unlocks the board instead of re-showing the overlay.
  var resumeCtrl = timer.create({
    url: '/censorly/7/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () {
      return Promise.resolve({ status: 403, json: function () {
        return Promise.resolve({ ok: false, error: 'forbidden' });
      } });
    },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    bootstrap: { status: 'auto_paused', exists: true, resume_required: true },
  });
  assert.strictEqual(resumeCtrl.state().resume_required, true);
  await resumeCtrl.resumeManual();
  assert.strictEqual(resumeCtrl.state().resume_required, false);
  assert.strictEqual(resumeCtrl.state().manually_paused, false);
  resumeCtrl.destroy();
});

asyncTest(async function testEventRetryBudgetExhaustionIsFiniteAndVisible() {
  var oldSetTimeout = global.setTimeout;
  var oldClearTimeout = global.clearTimeout;
  var oldRandom = Math.random;
  var timers = [];
  var sent = [];
  var errorEl = { hidden: true, textContent: '' };
  global.setTimeout = function (callback) { timers.push(callback); return timers.length; };
  global.clearTimeout = function () {};
  Math.random = function () { return 0.5; };
  try {
    var ctrl = timer.create({
      url: '/ladder/retry-exhaust/timing/',
      document: { visibilityState: 'visible', addEventListener: function () {} },
      getAnonKey: function () { return ''; },
      getCsrf: function () { return ''; },
      storage: memoryStorage(),
      localStorage: memoryStorage(),
      errorEl: errorEl,
      fetch: function (url, init) {
        sent.push(JSON.parse(init.body));
        return Promise.resolve({
          status: 503,
          headers: { get: function () { return '0'; } },
          json: function () { return Promise.resolve({ ok: false, error: 'temporarily_unavailable' }); },
        });
      },
      listenDocument: false,
      enableHeartbeat: false,
      enableBroadcast: false,
      bootstrap: { status: 'running', is_authoritative: true, exists: true },
    });
    var pending = ctrl.pauseManual();
    for (var i = 0; i < 3; i += 1) {
      for (var j = 0; j < 8; j += 1) await Promise.resolve();
      if (timers.length) timers.shift()();
    }
    var result = await pending;
    assert.strictEqual(result.ok, false);
    assert.strictEqual(sent.length, 3);
    assert.deepStrictEqual(sent[1], sent[0]);
    assert.deepStrictEqual(sent[2], sent[0]);
    assert.strictEqual(errorEl.hidden, false);
    assert.strictEqual(timers.length, 0);
    ctrl.destroy();
  } finally {
    global.setTimeout = oldSetTimeout;
    global.clearTimeout = oldClearTimeout;
    Math.random = oldRandom;
  }
});

(function testNewClientOnlyOptsIntoBackendAdvertisedCapability() {
  var bodies = [];
  var responseIndex = 0;
  var ctrl = timer.create({
    url: '/ladder/capability/timing/',
    document: { visibilityState: 'visible', addEventListener: function () {} },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function (url, init) {
      responseIndex += 1;
      if (init && init.method === 'POST') bodies.push(JSON.parse(init.body));
      var body = responseIndex === 1
        ? { ok: true, status: 'auto_paused', exists: false, timing_event_capability: 'stable-event-v1' }
        : { ok: true, status: 'running', exists: true };
      return Promise.resolve({ status: 200, json: function () { return Promise.resolve(body); } });
    },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    bootstrap: { status: 'auto_paused', exists: false },
  });
  ctrl.boot();
  setTimeout(function () {
    assert.strictEqual(bodies.length, 1);
    assert.strictEqual(bodies[0].event_protocol, 1);
    assert.strictEqual(bodies[0].event_capability, 'stable-event-v1');
    ctrl.destroy();
  }, 10);
})();

(function testPersonalModeDoesNotShowForeignSessionOverlay() {
  var overlay = { hidden: true };
  var board = {
    setAttribute: function () {},
    removeAttribute: function () {},
    closest: function () { return null; },
  };
  var rootEl = {
    hidden: false,
    classList: { toggle: function () {} },
  };
  var ctrl = timer.create({
    url: '/ladder/personal/timing/',
    document: {
      visibilityState: 'visible',
      body: { classList: { toggle: function () {} } },
      addEventListener: function () {},
      dispatchEvent: function () {},
    },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    clock: fakeClock(0),
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    fetch: function () { return Promise.resolve({ json: function () { return Promise.resolve({}); } }); },
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    root: rootEl,
    boardEl: board,
    overlay: overlay,
    bootstrap: {
      status: 'running',
      is_authoritative: false,
      accumulated_ms: 1000,
      exists: true,
    },
  });
  assert.strictEqual(overlay.hidden, true);
  assert.strictEqual(ctrl.state().is_authoritative, false);
  ctrl.destroy();
})();

(function testManualPauseShowsOverlayAndMakesBoardInert() {
  var overlay = { hidden: true };
  var boardAttributes = {};
  var board = {
    setAttribute: function (name, value) { boardAttributes[name] = value; },
    removeAttribute: function (name) { delete boardAttributes[name]; },
    closest: function () { return null; },
  };
  var ctrl = timer.create({
    url: '/censorly/1/timing/',
    document: {
      visibilityState: 'visible',
      body: { classList: { toggle: function () {} } },
      addEventListener: function () {},
      dispatchEvent: function () {},
    },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    boardEl: board,
    overlay: overlay,
    bootstrap: {
      status: 'manually_paused',
      manually_paused: true,
      is_authoritative: false,
      accumulated_ms: 1000,
      exists: true,
    },
  });

  assert.strictEqual(overlay.hidden, false);
  assert.strictEqual(boardAttributes.inert, '');
  ctrl.destroy();
})();

(function testServerRequiredResumeShowsOverlayAndExposesSessionId() {
  var overlay = { hidden: true };
  var boardAttributes = {};
  var timerAttributes = {};
  var board = {
    setAttribute: function (name, value) { boardAttributes[name] = value; },
    removeAttribute: function (name) { delete boardAttributes[name]; },
    closest: function () { return null; },
  };
  var rootEl = {
    hidden: false,
    classList: { toggle: function () {} },
    setAttribute: function (name, value) { timerAttributes[name] = value; },
  };
  var ctrl = timer.create({
    url: '/censorly/1/timing/',
    document: {
      visibilityState: 'visible',
      body: { classList: { toggle: function () {} } },
      addEventListener: function () {},
      dispatchEvent: function () {},
    },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    listenDocument: false,
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    root: rootEl,
    boardEl: board,
    overlay: overlay,
    bootstrap: {
      status: 'auto_paused',
      is_authoritative: false,
      accumulated_ms: 1000,
      exists: true,
    },
  });

  ctrl.applySnapshot({
    status: 'auto_paused',
    is_authoritative: false,
    accumulated_ms: 1000,
    exists: true,
    resume_required: true,
  });
  assert.strictEqual(overlay.hidden, false);
  assert.strictEqual(boardAttributes.inert, '');
  assert.strictEqual(timerAttributes['data-timing-session-id'], ctrl.state().session_id);
  ctrl.destroy();
})();

(function testStaleCompletionClearsPauseOverlay() {
  var listeners = {};
  var overlay = { hidden: true };
  var boardAttributes = {};
  var board = {
    setAttribute: function (name, value) { boardAttributes[name] = value; },
    removeAttribute: function (name) { delete boardAttributes[name]; },
    closest: function () { return null; },
  };
  var rootEl = {
    hidden: false,
    classList: { toggle: function () {} },
    setAttribute: function () {},
  };
  var ctrl = timer.create({
    url: '/censorly/1/timing/',
    document: {
      visibilityState: 'visible',
      body: { classList: { toggle: function () {} } },
      addEventListener: function (name, callback) { listeners[name] = callback; },
      dispatchEvent: function () {},
    },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    root: rootEl,
    boardEl: board,
    overlay: overlay,
    bootstrap: { status: 'auto_paused', exists: true },
  });

  ctrl.applySnapshot({
    status: 'auto_paused',
    is_authoritative: false,
    exists: true,
    resume_required: true,
  });
  assert.strictEqual(overlay.hidden, false);
  assert.strictEqual(boardAttributes.inert, '');

  // A visibility/pause update advanced the local revision after this winning
  // gameplay request started. Its completed snapshot must still be terminal.
  listeners['interoves:daily-timing']({ detail: {
    completed: true,
    status: 'completed',
    exists: true,
    accumulated_ms: 5000,
    frozen_ms: 5000,
    _client_revision: 0,
  } });

  assert.strictEqual(ctrl.state().completed, true);
  assert.strictEqual(rootEl.hidden, true);
  assert.strictEqual(overlay.hidden, true);
  assert.strictEqual(Object.prototype.hasOwnProperty.call(boardAttributes, 'inert'), false);
  ctrl.destroy();
})();

(function testOtherGamesCompletedSnapshotIsIgnored() {
  // The salad outbox flushed a queued word from a freshly opened ladder page;
  // the salad's completed snapshot froze the ladder timer at 0:00.
  var listeners = {};
  var rootEl = {
    hidden: false,
    classList: { toggle: function () {} },
    setAttribute: function () {},
  };
  var ctrl = timer.create({
    url: '/ladder/134/timing/',
    document: {
      visibilityState: 'visible',
      body: { classList: { toggle: function () {} } },
      addEventListener: function (name, callback) { listeners[name] = callback; },
      dispatchEvent: function () {},
    },
    getAnonKey: function () { return ''; },
    getCsrf: function () { return ''; },
    storage: memoryStorage(),
    localStorage: memoryStorage(),
    enableHeartbeat: false,
    enableBroadcast: false,
    offline: true,
    root: rootEl,
    bootstrap: { status: 'auto_paused', exists: false, game_id: 'ladder', task_group_id: 1924 },
  });

  listeners['interoves:daily-timing']({ detail: {
    completed: true, status: 'completed', exists: true,
    accumulated_ms: 265948, frozen_ms: 265948,
    game_id: 'salad', task_group_id: 2080,
  } });
  assert.strictEqual(ctrl.state().completed, false);
  assert.strictEqual(rootEl.hidden, false);

  listeners['interoves:daily-timing']({ detail: {
    completed: true, status: 'completed', exists: true,
    accumulated_ms: 5000, frozen_ms: 5000,
    game_id: 'ladder', task_group_id: 1924,
  } });
  assert.strictEqual(ctrl.state().completed, true);
  ctrl.destroy();
})();

var GUARDED_GLOBALS = ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'addEventListener', 'navigator'];

function snapshotGlobals() {
  var snap = {};
  GUARDED_GLOBALS.forEach(function (name) {
    snap[name] = Object.getOwnPropertyDescriptor(global, name);
  });
  snap.random = Math.random;
  return snap;
}

// A test that forgets to restore a stub would silently break the next one.
function restoreGlobals(snap, testName) {
  var leaked = [];
  GUARDED_GLOBALS.forEach(function (name) {
    var now = Object.getOwnPropertyDescriptor(global, name);
    var before = snap[name];
    var same = before && now ? (
      before.value === now.value && before.get === now.get
    ) : before === now;
    if (same) return;
    leaked.push(name);
    if (before) Object.defineProperty(global, name, before);
    else delete global[name];
  });
  if (Math.random !== snap.random) {
    leaked.push('Math.random');
    Math.random = snap.random;
  }
  if (leaked.length) throw new Error(testName + ' leaked stubbed globals: ' + leaked.join(', '));
}

(async function runAsyncTests() {
  var failed = 0;
  for (var i = 0; i < asyncTests.length; i += 1) {
    var fn = asyncTests[i];
    if (process.env.TIMER_TEST && fn.name !== process.env.TIMER_TEST) continue;
    var timeout;
    var globals = snapshotGlobals();
    try {
      await Promise.race([
        fn(),
        new Promise(function (resolve, reject) {
          timeout = realSetTimeout(function () { reject(new Error('timed out')); }, 5000);
        }),
      ]);
    } catch (error) {
      failed += 1;
      console.error('FAIL ' + fn.name + ':', error);
    } finally {
      clearTimeout(timeout);
    }
    try {
      restoreGlobals(globals, fn.name);
    } catch (leak) {
      failed += 1;
      console.error('FAIL ' + leak.message);
    }
  }
  if (failed || process.exitCode) {
    console.error('daily_solve_timer tests FAILED (' + failed + ' async)');
    process.exit(1);
  }
  console.log('daily_solve_timer tests ok');
  process.exit(0);
})();
