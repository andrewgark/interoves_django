'use strict';

var assert = require('assert');
require('./new_word_salad.js');
var Path = global.WordSaladPath;

(function testCoalescedTurnKeepsCornerLetter() {
  var event = {
    clientX: 155, clientY: 155,
    getCoalescedEvents: function () {
      return [{ clientX: 155, clientY: 50 }, { clientX: 155, clientY: 155 }];
    }
  };
  var points = [{ x: 50, y: 50 }].concat(Path.pointerSamples(event).map(function (sample) {
    return { x: sample.clientX, y: sample.clientY };
  }));
  assert.deepStrictEqual(trace(points, 0), [0, 1, 5], 'batched right-angle turn must not become a diagonal');
  assert.strictEqual(Path.pointerSamples(event).length, 2, 'do not repeat the final point');
  event.clientY = 260;
  assert.strictEqual(Path.pointerSamples(event)[2], event, 'include the endpoint after intermediate samples');
})();

(function testPointerSampleFallbacks() {
  var event = { clientX: 50, clientY: 50 };
  assert.deepStrictEqual(Path.pointerSamples(event), [event]);
  event.getCoalescedEvents = function () { return []; };
  assert.deepStrictEqual(Path.pointerSamples(event), [event]);
  event.getCoalescedEvents = function () { throw new Error('unavailable'); };
  assert.deepStrictEqual(Path.pointerSamples(event), [event]);
})();

// Replay physical trajectories, including motion across tile edges and sparse
// events spanning several letters. Tiles keep their original visual dimensions.
function trace(points, start) {
  var path = [start];
  for (var p = 1; p < points.length; p += 1) {
    var hits = [];
    for (var index = 0; index < 16; index += 1) {
      var left = index % 4 * 105;
      var top = Math.floor(index / 4) * 105;
      var entry = Path.dragCoreEntry(points[p - 1], points[p], {
        left: left, top: top, right: left + 100, bottom: top + 100,
        width: 100, height: 100
      });
      if (entry !== null) hits.push({ index: index, entry: entry });
    }
    hits.sort(function (a, b) { return a.entry - b.entry; });
    hits.forEach(function (hit) { path = Path.nextPath(path, hit.index); });
  }
  return path;
}

assert.deepStrictEqual(trace([{ x: 50, y: 50 }, { x: 365, y: 365 }], 0), [0, 5, 10, 15]);
assert.deepStrictEqual(trace([{ x: 365, y: 365 }, { x: 50, y: 50 }], 15), [15, 10, 5, 0]);
assert.deepStrictEqual(trace([{ x: 365, y: 50 }, { x: 50, y: 365 }], 3), [3, 6, 9, 12]);
assert.deepStrictEqual(trace([{ x: 50, y: 365 }, { x: 365, y: 50 }], 12), [12, 9, 6, 3]);
assert.deepStrictEqual(trace([
  { x: 50, y: 50 }, { x: 115, y: 85 }, { x: 155, y: 155 }
], 0), [0, 5], 'briefly brushing the left edge of tile 1 must not add it');
assert.deepStrictEqual(trace([
  { x: 50, y: 50 }, { x: 85, y: 115 }, { x: 155, y: 155 }
], 0), [0, 5], 'briefly brushing the top edge of tile 4 must not add it');
assert.deepStrictEqual(trace([
  { x: 50, y: 50 }, { x: 155, y: 50 }, { x: 155, y: 155 }
], 0), [0, 1, 5], 'deliberate right-angle turns remain possible');
assert.deepStrictEqual(trace([
  { x: 50, y: 50 }, { x: 260, y: 260 }, { x: 155, y: 155 }
], 0), [0, 5], 'backtracking still removes the last letter');
assert.deepStrictEqual(trace([{ x: 50, y: 50 }, { x: 365, y: 50 }], 0), [0, 1, 2, 3]);

function drag(indices) {
  return indices.reduce(function (path, index) {
    return Path.nextPath(path, index);
  }, []);
}

assert.strictEqual(Path.cellsAreAdjacent(0, 1), true);
assert.strictEqual(Path.cellsAreAdjacent(0, 5), true);
assert.strictEqual(Path.cellsAreAdjacent(0, 2), false);
assert.deepStrictEqual(Path.identityOrientation(), [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]);
assert.deepStrictEqual(
  Path.transformOrientation(Path.identityOrientation(), 'rotate-clockwise'),
  [12, 8, 4, 0, 13, 9, 5, 1, 14, 10, 6, 2, 15, 11, 7, 3]
);
assert.deepStrictEqual(
  Path.transformOrientation(Path.identityOrientation(), 'rotate-counterclockwise'),
  [3, 7, 11, 15, 2, 6, 10, 14, 1, 5, 9, 13, 0, 4, 8, 12]
);
assert.deepStrictEqual(
  Path.transformOrientation(Path.identityOrientation(), 'flip-horizontal'),
  [3, 2, 1, 0, 7, 6, 5, 4, 11, 10, 9, 8, 15, 14, 13, 12]
);
assert.deepStrictEqual(
  Path.transformOrientation(Path.identityOrientation(), 'flip-vertical'),
  [12, 13, 14, 15, 8, 9, 10, 11, 4, 5, 6, 7, 0, 1, 2, 3]
);
assert.deepStrictEqual(
  Path.transformOrientation(
    Path.transformOrientation(Path.identityOrientation(), 'rotate-clockwise'),
    'rotate-counterclockwise'
  ),
  Path.identityOrientation()
);
assert.deepStrictEqual(
  Path.transformOrientation(
    Path.transformOrientation(Path.identityOrientation(), 'flip-horizontal'),
    'flip-horizontal'
  ),
  Path.identityOrientation()
);
assert.strictEqual(Path.isValidOrientation(Path.identityOrientation()), true);
assert.strictEqual(Path.isValidOrientation([0, 0, 1]), false);

assert.deepStrictEqual(Path.neighborPairs([]), []);
assert.deepStrictEqual(Path.neighborPairs([0]), []);
assert.deepStrictEqual(Path.neighborPairs([0, 1]), [[0, 1]]);
assert.deepStrictEqual(Path.neighborPairs([0, 5]), [[0, 5]]);
assert.deepStrictEqual(Path.neighborPairs([0, 2]), []);
assert.deepStrictEqual(Path.neighborPairs([5, 0, 0, 5]), [[0, 5]]);
assert.strictEqual(
  Path.neighborPairs([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]).length,
  42,
  'full 4×4 king-move graph has 42 edges'
);
assert.strictEqual(
  Path.neighborPairs([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]).length,
  39,
  'removing a corner cell drops its 3 remaining-neighbor edges'
);

assert.deepStrictEqual(drag([0]), [0]);
assert.deepStrictEqual(
  drag([0, 0, 0, 0]),
  [0],
  'holding the first cell must not toggle the letter off'
);
assert.deepStrictEqual(
  drag([0, 0, 0, 1]),
  [0, 1],
  'jitter on the first cell must not drop it before the neighbor is added'
);
assert.deepStrictEqual(drag([0, 1, 1, 1, 5]), [0, 1, 5]);

var held = Path.nextPath([0], 0);
assert.strictEqual(held, Path.nextPath(held, 0));

assert.deepStrictEqual(drag([0, 1, 2, 1]), [0, 1]);
assert.deepStrictEqual(drag([0, 2]), [0]);
assert.deepStrictEqual(Path.nextPath([0, 1], -1), [0, 1]);

function activeSet() {
  var active = {};
  Array.prototype.forEach.call(arguments, function (index) { active[index] = true; });
  return function (index) { return !!active[index]; };
}

assert.deepStrictEqual(
  Path.nextPath([0], 1, activeSet(0)),
  [0],
  'deleted cells must not be added to the path'
);
assert.deepStrictEqual(
  Path.startPress([], 3, activeSet(0, 1)).path,
  [],
  'a press on a deleted cell must not start a line'
);
assert.deepStrictEqual(
  Path.movePress([0], 5, false, activeSet(0, 1)).path,
  [0],
  'dragging across a deleted cell must not extend the line'
);
assert.strictEqual(
  Path.pathContainsInactiveCell([0, 1], activeSet(0)),
  true,
  'deleting a letter already in the entered word must invalidate the word'
);
assert.strictEqual(
  Path.pathContainsInactiveCell([0], activeSet(0, 1)),
  false,
  'an entered word remains valid while all its letters are present'
);

function press(path, index) {
  return Path.startPress(path, index);
}

(function testSecondClickOnSingleLetterClears() {
  var down = press([0], 0);
  assert.deepStrictEqual(down.path, [0]);
  assert.strictEqual(down.clearOnRelease, true);
  assert.deepStrictEqual(Path.endPress(down.path, down.clearOnRelease), []);
})();

(function testPressAwayFromPathStartsNewWord() {
  var away = press([0], 2);
  assert.deepStrictEqual(away.path, [2], 'a tap far from a single letter must restart');
  assert.strictEqual(away.clearOnRelease, false);

  away = press([0, 1, 5], 3);
  assert.deepStrictEqual(away.path, [3], 'a tap far from a longer path must restart');
  assert.strictEqual(away.clearOnRelease, false);

  var extend = press([0, 1], 2);
  assert.deepStrictEqual(extend.path, [0, 1, 2], 'an adjacent tap must still extend');

  var back = press([0, 1, 2], 1);
  assert.deepStrictEqual(back.path, [0, 1], 'a tap on an earlier letter must still shorten');

  var last = press([0, 1, 2], 2);
  assert.deepStrictEqual(last.path, [0, 1, 2], 'a tap on the last letter must keep the path');

  var dragged = Path.movePress([0, 1], 3, false);
  assert.deepStrictEqual(dragged.path, [0, 1], 'dragging onto a non-neighbor must not restart');
})();

(function testHoldAndDragFromSelectedLetterKeepsIt() {
  var down = press([0], 0);
  var moved = Path.movePress(down.path, 0, down.clearOnRelease);
  assert.strictEqual(moved.clearOnRelease, true);
  moved = Path.movePress(moved.path, 1, moved.clearOnRelease);
  assert.deepStrictEqual(moved.path, [0, 1]);
  assert.strictEqual(moved.clearOnRelease, false);
  assert.deepStrictEqual(Path.endPress(moved.path, moved.clearOnRelease), [0, 1]);
})();

(function testFirstPressJitterDoesNotClearOnRelease() {
  var down = press([], 0);
  assert.deepStrictEqual(down.path, [0]);
  assert.strictEqual(down.clearOnRelease, false);
  var moved = Path.movePress(down.path, 0, down.clearOnRelease);
  moved = Path.movePress(moved.path, 0, moved.clearOnRelease);
  assert.deepStrictEqual(Path.endPress(moved.path, moved.clearOnRelease), [0]);
})();

function clearKeyEvent(overrides) {
  var event = {
    key: 'Backspace',
    defaultPrevented: false,
    altKey: false,
    ctrlKey: false,
    metaKey: false,
    target: { tagName: 'BODY', isContentEditable: false }
  };
  Object.keys(overrides || {}).forEach(function (key) { event[key] = overrides[key]; });
  return event;
}

(function testBackspaceClearsWhenIdle() {
  assert.strictEqual(Path.shouldHandleClearKey(clearKeyEvent()), true);
  assert.strictEqual(Path.shouldHandleClearKey(clearKeyEvent({ key: 'Delete' })), true);
  assert.strictEqual(Path.shouldHandleClearKey(clearKeyEvent({ key: 'Escape' })), false, 'Esc pauses the timer');
})();

(function testClearKeyIgnoredInFieldsAndModals() {
  assert.strictEqual(Path.shouldHandleClearKey(clearKeyEvent({ key: 'Enter' })), false);
  assert.strictEqual(Path.shouldHandleClearKey(clearKeyEvent({ defaultPrevented: true })), false);
  assert.strictEqual(Path.shouldHandleClearKey(clearKeyEvent({ ctrlKey: true })), false);
  assert.strictEqual(Path.shouldHandleClearKey(clearKeyEvent({ target: { tagName: 'INPUT', isContentEditable: false } })), false);
  assert.strictEqual(Path.shouldHandleClearKey(clearKeyEvent({ target: { tagName: 'TEXTAREA', isContentEditable: false } })), false);
  assert.strictEqual(
    Path.shouldHandleClearKey(clearKeyEvent(), { querySelector: function () { return {}; } }),
    false,
    'an open modal must keep the key'
  );
})();

(function testRememberExtraWord() {
  var first = Path.rememberExtra([], 'кот', {});
  assert.deepStrictEqual(first.words, ['КОТ']);
  assert.strictEqual(first.latest, 'КОТ');
  assert.strictEqual(first.changed, true);

  var again = Path.rememberExtra(['КОТ', 'ЛИСА'], 'кот', {});
  assert.deepStrictEqual(again.words, ['КОТ', 'ЛИСА']);
  assert.strictEqual(again.latest, 'КОТ');
  assert.strictEqual(again.changed, false);

  var skipped = Path.rememberExtra([], 'на', {});
  assert.strictEqual(skipped.changed, false);
  assert.deepStrictEqual(skipped.words, []);

  var answer = Path.rememberExtra([], 'кот', { КОТ: true });
  assert.strictEqual(answer.changed, false);
})();

(function testExtrasStayWhenPromotedToRare() {
  assert.deepStrictEqual(
    Path.extrasForDisplay(['КОБРА', 'СУРОК', 'ЯНАО'], { СУРОК: true }),
    ['КОБРА', 'ЯНАО']
  );
  assert.deepStrictEqual(
    Path.mergeFoundWords(['КОБРА', 'СУРОК'], ['ЯНАО', 'КОБРА']),
    ['КОБРА', 'СУРОК', 'ЯНАО']
  );
  assert.deepStrictEqual(
    Path.promoteConfiguredRares(['КОБРА', 'СУРОК', 'ЯНАО'], ['СУРОК'], ['БЕЛКА']),
    ['БЕЛКА', 'СУРОК']
  );
})();

(function testDelayedExtraCommitOnlyForUnchangedPath() {
  assert.strictEqual(Path.EXTRA_COMMIT_DELAY_MS, 1000);
  assert.strictEqual(Path.shouldCommitExtra('0,1,2,3', '0,1,2,3', false, true), true);
  assert.strictEqual(
    Path.shouldCommitExtra('0,1,2,3', '0,1,2,3,4', false, true),
    false,
    'an intermediate word must be discarded when the line continues'
  );
  assert.strictEqual(
    Path.shouldCommitExtra('0,1,2,3', '0,1,2,3', true, true),
    true,
    'a pause on the same path commits even while the pointer is held'
  );
  assert.strictEqual(Path.shouldCommitExtra('0,1,2,3', '0,1,2,3', false, false), false);
})();

(function testKeepSelectionOnlyForSideFinds() {
  assert.strictEqual(Path.keepSelectionAfterFind('answer'), false);
  assert.strictEqual(Path.keepSelectionAfterFind('correct'), false);
  assert.strictEqual(Path.keepSelectionAfterFind('duplicate'), false);
  assert.strictEqual(Path.keepSelectionAfterFind('rare'), true);
  assert.strictEqual(Path.keepSelectionAfterFind('extra'), true);
})();

(function testWordContinuation() {
  assert.strictEqual(Path.hasWordContinuation('нож', ['НОЖИК']), true);
  assert.strictEqual(Path.hasWordContinuation('нож', ['НОЖ', 'КОТ']), false);
  assert.strictEqual(Path.hasWordContinuation('ножик', ['НОЖ']), false);
  assert.strictEqual(Path.hasWordContinuation('ёж', ['ЕЖИК']), true);
})();

(function testAnswerFeedback() {
  assert.deepStrictEqual(Path.feedbackForResult('correct', 'ёжик'), {
    word: 'ЁЖИК',
    message: 'Верно!',
    icon: 'ph-check-circle',
    duplicate: false,
    rare: false
  });
  assert.deepStrictEqual(Path.feedbackForResult('duplicate', 'салат'), {
    word: 'САЛАТ',
    message: 'Уже было!',
    icon: 'ph-arrow-counter-clockwise',
    duplicate: true,
    rare: false,
    near: false,
    extra: false
  });
  // A repeat keeps the colour of what the word was the first time.
  var rareAgain = Path.feedbackForResult('duplicate', 'скиф', 'rare');
  assert.deepStrictEqual([rareAgain.message, rareAgain.rare, rareAgain.near, rareAgain.extra],
    ['Уже было!', true, false, false]);
  var nearAgain = Path.feedbackForResult('duplicate', 'краска', 'near');
  assert.deepStrictEqual([nearAgain.rare, nearAgain.near, nearAgain.extra], [true, true, false]);
  var extraAgain = Path.feedbackForResult('duplicate', 'стол', 'extra');
  assert.deepStrictEqual([extraAgain.rare, extraAgain.near, extraAgain.extra], [false, false, true]);
  assert.deepStrictEqual(Path.feedbackForResult('rare', 'скиф'), {
    word: 'СКИФ',
    message: 'Находка вне зачёта!',
    icon: 'ph-sparkle',
    duplicate: false,
    rare: true,
    near: false
  });
  assert.deepStrictEqual(Path.feedbackForResult('near', 'краска'), {
    word: 'КРАСКА',
    message: 'Почти ответ!',
    icon: 'ph-target',
    duplicate: false,
    rare: true,
    near: true
  });
})();

(function testServerAnalyticsEventsAreForwarded() {
  var received = null;
  global.interovesAnalytics = {
    flushPendingGoals: function (events) { received = events; }
  };
  var events = [
    { goal: 'game_start', params: { game: 'salad', game_id: '4' } },
    { goal: 'game_complete', params: { game: 'salad', game_id: '4' } }
  ];

  assert.strictEqual(Path.flushAnalyticsEvents(events), true);
  assert.strictEqual(received, events);
  delete global.interovesAnalytics;
})();

assert.strictEqual(Path.offerShareFromPath('/salad/41ffddf256ae6df6/'), '41ffddf256ae6df6');
assert.strictEqual(Path.offerShareFromPath('/games/salad/41ffddf256ae6df6/'), '41ffddf256ae6df6');
assert.strictEqual(Path.offerShareFromPath('/salad/76/'), '');
assert.strictEqual(Path.offerShareFromPath('/ladder/41ffddf256ae6df6'), '41ffddf256ae6df6');
assert.strictEqual(Path.offerShareFromPath('/games/ladder/41ffddf256ae6df6'), '41ffddf256ae6df6');
assert.strictEqual(Path.offerShareFromPath('/ladder/6824270918737837/'), '6824270918737837');
assert.strictEqual(Path.offerShareFromPath('/week_task/41ffddf256ae6df6/'), '41ffddf256ae6df6');
assert.strictEqual(Path.offerShareFromPath('/alphabetty/41ffddf256ae6df6/'), '41ffddf256ae6df6');

(function testServerRenderedOfferShareWinsOverUrlParsing() {
  var stamped = '';
  Path.stampOfferShare(
    { set: function (name, value) { if (name === 'offer_share') stamped = value; } },
    { querySelector: function () { return { value: 'server-token-1234' }; } }
  );
  assert.strictEqual(stamped, 'server-token-1234');
})();

// ── Shared contract with the server's grid pruning (WordSaladChecker) ─────
(function testPruneMatchesServer() {
  var contract = require(require('path').join(__dirname, '..', '..', 'contracts', 'word_salad_prune.json'));
  assert.ok(contract.cases.length > 20);
  contract.cases.forEach(function (c) {
    var remaining = c.words.filter(function (word, index) { return c.solved_indices.indexOf(index) < 0; });
    assert.deepStrictEqual(
      Path.pruneActiveCells(c.grid, remaining, c.active_before), c.active_after,
      JSON.stringify({ solved: c.solved_indices, before: c.active_before })
    );
  });
})();

(function testInstantVerdictNeedsAFreshBoard() {
  function rootRenderedAt(value) {
    return { getAttribute: function (name) { return name === 'data-rendered-at' ? value : null; } };
  }
  var renderedAt = 1800000000000;
  var root = rootRenderedAt(String(renderedAt));
  assert.strictEqual(Path.boardIsFresh(root, renderedAt + 60 * 1000), true);
  assert.strictEqual(Path.boardIsFresh(root, renderedAt + Path.INSTANT_BOARD_MAX_AGE_MS), true);
  assert.strictEqual(
    Path.boardIsFresh(root, renderedAt + 16 * 60 * 60 * 1000), false,
    'a day-old copy reopened from the cache checks its answers on the server'
  );
  assert.strictEqual(Path.boardIsFresh(rootRenderedAt(null), renderedAt), false, 'no stamp: server checks');
  assert.strictEqual(Path.boardIsFresh(rootRenderedAt('junk'), renderedAt), false);
  var historyCopy = {
    getAttribute: function (name) {
      if (name === 'data-history-copy') return '1';
      return name === 'data-rendered-at' ? String(renderedAt) : null;
    }
  };
  assert.strictEqual(
    Path.boardIsFresh(historyCopy, renderedAt + 60 * 1000), false,
    'a minutes-old copy brought back with Back checks its answers on the server'
  );
})();

(function testHistoryNavigationDetection() {
  function win(type) {
    return { performance: { getEntriesByType: function () { return type ? [{ type: type }] : []; } } };
  }
  assert.strictEqual(Path.isHistoryNavigation(win('back_forward')), true);
  assert.strictEqual(Path.isHistoryNavigation(win('navigate')), false);
  assert.strictEqual(Path.isHistoryNavigation(win('reload')), false);
  assert.strictEqual(Path.isHistoryNavigation(win(null)), false);
  assert.strictEqual(Path.isHistoryNavigation({}), false, 'no Navigation Timing: not a history copy');
  assert.strictEqual(Path.isHistoryNavigation(win('navigate'), { persisted: true }), true, 'bfcache restore');
  assert.strictEqual(Path.isHistoryNavigation(win('navigate'), { persisted: false }), false);
})();

(function testQueuedWordClaimsTheLongestUnconfirmedStretch() {
  function entry(id, scope, sessionId, claimed) {
    var fields = [['path', '[0,1]']];
    if (sessionId) fields.push(['timing_session_id', sessionId]);
    if (claimed != null) fields.push(['timing_unconfirmed_ms', String(claimed)]);
    return { id: id, scope: scope, fields: fields };
  }
  var first = entry('a', '7619', 'tab-1', null);
  var queued = [
    first,
    entry('b', '7619', 'tab-1', 60000),
    entry('c', '7619', 'tab-1', 190000),
    entry('d', '7619', 'tab-2', 900000),
    entry('e', '8000', 'tab-1', 500000)
  ];
  assert.strictEqual(
    Path.queuedSaladClaimMs(first, queued, null), 190000,
    'the first word sent from another page claims what the last queued word saw'
  );
  assert.strictEqual(
    Path.queuedSaladClaimMs(first, queued, { sessionId: 'tab-1', unconfirmedMs: 200000 }), 200000,
    'on the board itself the live timer may know a longer stretch'
  );
  assert.strictEqual(
    Path.queuedSaladClaimMs(first, queued, { sessionId: 'tab-9', unconfirmedMs: 200000 }), 190000
  );
  assert.strictEqual(Path.queuedSaladClaimMs(entry('x', '7619', '', null), queued, null), 0, 'no session: no claim');
})();

// Letters known from the alphabetical order: the same answers as the server.
(function testKnownLettersFollowTheContract() {
  var contract = require(require('path').join(__dirname, '..', '..', 'contracts', 'word_salad_known_letters.json'));
  assert.ok(contract.length > 50);
  contract.forEach(function (item) {
    assert.deepStrictEqual(Path.knownLetterCounts(item.words, item.revealed), item.known, item.words.join(','));
  });
})();

console.log('new_word_salad.test.js: ok');

(function testQueuedSaladVerdict() {
  var verdict = Path.queuedSaladVerdict;
  var answer = { kind: undefined };
  var rare = { kind: 'rare' };
  assert.strictEqual(verdict(answer, { status: 'ok', word_salad_correct: true }), 'credited');
  assert.strictEqual(verdict(rare, { status: 'ok', word_salad_rare: 'КИНО' }), 'credited');
  // Another send of the same word won the race: the page was right, only late.
  assert.strictEqual(verdict(answer, {
    status: 'ok', word_salad_correct: false, word_salad_comment: 'Слово уже открыто'
  }), 'known');
  assert.strictEqual(verdict(rare, { status: 'ok', word_salad_comment: 'Слово уже открыто' }), 'known');
  assert.strictEqual(verdict(answer, {
    status: 'ok', word_salad_correct: false, word_salad_comment: 'Буквы не соседние'
  }), 'diverged');
  assert.strictEqual(verdict(answer, { status: 'ok', word_salad_correct: false }), 'diverged');
  assert.strictEqual(verdict(answer, { status: 'duplicate' }), 'diverged');
  // A direct check of the same path got there first and counted the same.
  assert.strictEqual(verdict(answer, { status: 'duplicate', word_salad_duplicate_of: 'Ok' }), 'known');
  assert.strictEqual(verdict(rare, { status: 'duplicate', word_salad_duplicate_of: 'Partial' }), 'known');
  assert.strictEqual(verdict(answer, { status: 'duplicate', word_salad_duplicate_of: 'Wrong' }), 'diverged');
  assert.strictEqual(verdict(rare, { status: 'duplicate', word_salad_duplicate_of: 'Ok' }), 'diverged');
  assert.strictEqual(verdict(answer, null), 'diverged');
})();

(function testFiveByFiveBoard() {
  // Row ends 4 and 5 touch on a 4-wide board, not on a 5-wide one.
  assert.strictEqual(Path.cellsAreAdjacent(4, 5, 5), false);
  assert.strictEqual(Path.cellsAreAdjacent(4, 9, 5), true);
  assert.strictEqual(Path.identityOrientation(5).length, 25);
  assert.strictEqual(Path.isValidOrientation(Path.identityOrientation(5), 5), true);
  assert.strictEqual(Path.isValidOrientation(Path.identityOrientation(), 5), false);
  var rotated = Path.transformOrientation(Path.identityOrientation(5), 'rotate-clockwise', 5);
  assert.deepStrictEqual(rotated.slice(0, 5), [20, 15, 10, 5, 0]);
  assert.deepStrictEqual(Path.nextPath([4], 5, null, 5), [4], 'no jump across rows on 5×5');
  assert.deepStrictEqual(Path.nextPath([4], 5, null), [4, 5], 'the 4×4 default is unchanged');
  // A snake through all 25 cells: nothing can be pruned while it is unsolved.
  var grid = 'ABCDEJIHGFKLMNOTSRQPUVWXY'.split('');
  var all = Path.identityOrientation(5);
  assert.deepStrictEqual(Path.pruneActiveCells(grid, ['ABCDEFGHIJKLMNOPQRSTUVWXY'], all), all);
  assert.deepStrictEqual(Path.pruneActiveCells(grid, [], all), []);
})();
