/**
 * Word salad grid selection.
 * Local check: node static/js/new_word_salad.test.js
 */
(function (global) {
  'use strict';

  var activeDragRoot = null;
  var lastSaladRoot = null;
  var pendingLatestAnimate = null;
  var pendingSelection = null;
  // A board is 4×4 (daily salads) or 5×5; each root says its side in
  // data-grid-side. Helpers take the side and default to 4.
  var GRID_SIZE = 4;
  // Russian, Latin and Armenian letters, and digits (rules.WORD_RE). «և» has
  // no one-character capital, so upperLetters keeps it lowercase.
  var ARMENIAN_EV = '\u0587';
  var LETTER_CLASS = 'А-ЯЁA-Z0-9\u0531-\u0556\u0587';
  var LETTER_RE = new RegExp('[' + LETTER_CLASS + ']', 'i');
  var NON_LETTER_RE = new RegExp('[^' + LETTER_CLASS.replace('Ё', '') + ']', 'g');

  function upperLetters(value) {
    return String(value || '').split(ARMENIAN_EV).map(function (part) {
      return part.toUpperCase();
    }).join(ARMENIAN_EV);
  }

  function sideOf(size) {
    size = Number(size);
    return size === 5 ? 5 : GRID_SIZE;
  }

  function sideOfGrid(grid) {
    return (grid && grid.length === 25) ? 5 : GRID_SIZE;
  }

  function pointerSamples(event) {
    var samples = [];
    if (typeof event.getCoalescedEvents === 'function') {
      try { samples = Array.prototype.slice.call(event.getCoalescedEvents()); } catch (error) {}
    }
    var last = samples[samples.length - 1];
    if (!last || last.clientX !== event.clientX || last.clientY !== event.clientY) samples.push(event);
    return samples;
  }

  // Only the inner 60% confirms a dragged letter. Crossing an edge or corner
  // leaves the last letter selected, so a diagonal can pass beside other tiles.
  // Intersect the whole motion segment to retain letters between sparse events.
  function dragCoreEntry(from, to, rect) {
    var insetX = rect.width * 0.2;
    var insetY = rect.height * 0.2;
    var enter = 0;
    var leave = 1;
    var axes = [
      [from.x, to.x - from.x, rect.left + insetX, rect.right - insetX],
      [from.y, to.y - from.y, rect.top + insetY, rect.bottom - insetY]
    ];
    for (var i = 0; i < axes.length; i += 1) {
      var axis = axes[i];
      if (!axis[1]) {
        if (axis[0] < axis[2] || axis[0] > axis[3]) return null;
      } else {
        var a = (axis[2] - axis[0]) / axis[1];
        var b = (axis[3] - axis[0]) / axis[1];
        enter = Math.max(enter, Math.min(a, b));
        leave = Math.min(leave, Math.max(a, b));
        if (enter > leave) return null;
      }
    }
    return enter;
  }

  // Completion responses for every daily format use this shared projection.
  // Keep the control hidden in the initial HTML, then reveal it immediately
  // when the authoritative completion response arrives.
  if (typeof global.revealReplayControl !== 'function') {
    global.revealReplayControl = function () {
      if (!global.document) return;
      global.document.querySelectorAll('[data-replay-control]').forEach(function (control) {
        control.hidden = false;
      });
    };
  }

  var SVG_NS = 'http://www.w3.org/2000/svg';

  function cellsAreAdjacent(left, right, size) {
    var side = sideOf(size);
    var rowA = Math.floor(left / side);
    var colA = left % side;
    var rowB = Math.floor(right / side);
    var colB = right % side;
    return Math.max(Math.abs(rowA - rowB), Math.abs(colA - colB)) <= 1;
  }

  function neighborPairs(activeIndices, size) {
    var side = sideOf(size);
    var indices = [];
    var seen = {};
    (activeIndices || []).forEach(function (raw) {
      var index = Number(raw);
      if (!isFinite(index) || index < 0 || index >= side * side || seen[index]) return;
      seen[index] = true;
      indices.push(index);
    });
    indices.sort(function (a, b) { return a - b; });
    var pairs = [];
    for (var i = 0; i < indices.length; i += 1) {
      for (var j = i + 1; j < indices.length; j += 1) {
        if (cellsAreAdjacent(indices[i], indices[j], side)) pairs.push([indices[i], indices[j]]);
      }
    }
    return pairs;
  }

  function identityOrientation(size) {
    var side = sideOf(size);
    return Array.from({ length: side * side }, function (_, index) { return index; });
  }

  function transformOrientation(permutation, operation, size) {
    var GRID_SIZE = sideOf(size);
    var GRID_CELL_COUNT = GRID_SIZE * GRID_SIZE;
    var source = Array.isArray(permutation) && permutation.length === GRID_CELL_COUNT
      ? permutation : identityOrientation(GRID_SIZE);
    var result = Array(GRID_CELL_COUNT);
    var row;
    var col;
    var sourceRow;
    var sourceCol;
    for (row = 0; row < GRID_SIZE; row += 1) {
      for (col = 0; col < GRID_SIZE; col += 1) {
        sourceRow = row;
        sourceCol = col;
        if (operation === 'rotate-clockwise') {
          sourceRow = GRID_SIZE - 1 - col;
          sourceCol = row;
        } else if (operation === 'rotate-counterclockwise') {
          sourceRow = col;
          sourceCol = GRID_SIZE - 1 - row;
        } else if (operation === 'flip-horizontal') {
          sourceCol = GRID_SIZE - 1 - col;
        } else if (operation === 'flip-vertical') {
          sourceRow = GRID_SIZE - 1 - row;
        }
        result[row * GRID_SIZE + col] = source[sourceRow * GRID_SIZE + sourceCol];
      }
    }
    return result;
  }

  function isValidOrientation(value, size) {
    var side = sideOf(size);
    var GRID_CELL_COUNT = side * side;
    if (!Array.isArray(value) || value.length !== GRID_CELL_COUNT) return false;
    var seen = {};
    return value.every(function (raw) {
      var index = Number(raw);
      if (!Number.isInteger(index) || index < 0 || index >= GRID_CELL_COUNT || seen[index]) return false;
      seen[index] = true;
      return true;
    });
  }

  function cellIsSelectable(isActive, index) {
    if (typeof isActive === 'function') return !!isActive(index);
    if (isActive && typeof isActive === 'object') return !!isActive[index];
    return true;
  }

  function pathContainsInactiveCell(path, isActive) {
    return (path || []).some(function (index) {
      return !cellIsSelectable(isActive, index);
    });
  }

  // A no-reuse path of adjacent active cells spelling word (rules.find_paths).
  function canTrace(grid, word, active) {
    var side = sideOfGrid(grid);
    var cellCount = side * side;
    var target = normalizeWord(word);
    if (!target) return false;
    function visit(index, position, used) {
      if (!active[index] || used[index] || grid[index] !== target.charAt(position)) return false;
      if (position === target.length - 1) return true;
      used[index] = true;
      for (var next = 0; next < cellCount; next += 1) {
        if (next !== index && cellsAreAdjacent(index, next, side) && visit(next, position + 1, used)) {
          used[index] = false;
          return true;
        }
      }
      used[index] = false;
      return false;
    }
    for (var start = 0; start < cellCount; start += 1) {
      if (visit(start, 0, {})) return true;
    }
    return false;
  }

  /**
   * Active cells left after a word is solved, as the server prunes them
   * (salad.submission.WordSaladChecker with rules.removable_cells): while some
   * cell can go and every remaining word is still traceable, drop the first
   * such cell by index. contracts/word_salad_prune.json pins this.
   */
  function pruneActiveCells(grid, remainingWords, activeIndices) {
    var active = {};
    activeIndices.forEach(function (index) { active[index] = true; });
    while (true) {
      var removable = null;
      var order = Object.keys(active).map(Number).sort(function (a, b) { return a - b; });
      for (var i = 0; i < order.length && removable === null; i += 1) {
        var candidate = order[i];
        delete active[candidate];
        if (remainingWords.every(function (word) { return canTrace(grid, word, active); })) removable = candidate;
        active[candidate] = true;
      }
      if (removable === null) break;
      delete active[removable];
    }
    return Object.keys(active).map(Number).sort(function (a, b) { return a - b; });
  }

  function hasWordContinuation(word, words) {
    var prefix = normalizeWord(word);
    if (!prefix) return false;
    return (words || []).some(function (candidate) {
      candidate = normalizeWord(candidate);
      return candidate.length > prefix.length && candidate.indexOf(prefix) === 0;
    });
  }

  // Repeat events on the current cell must not toggle it off: pointermove/enter
  // fire continuously while the pointer is held on the first letter.
  function nextWordSaladPath(path, index, isActive, size) {
    path = path || [];
    if (index < 0) return path;
    if (!cellIsSelectable(isActive, index)) return path;
    var existing = path.indexOf(index);
    if (existing >= 0) {
      if (existing === path.length - 1) return path;
      return path.slice(0, existing + 1);
    }
    if (path.length && !cellsAreAdjacent(path[path.length - 1], index, size)) return path;
    return path.concat([index]);
  }

  function startWordSaladPress(path, index, isActive, size) {
    path = path || [];
    if (!cellIsSelectable(isActive, index)) {
      return { path: path, clearOnRelease: false };
    }
    if (path.length === 1 && path[0] === index) {
      return { path: path, clearOnRelease: true };
    }
    // A new press away from the current line starts a fresh word instead of
    // leaving the old path stuck until Reset/Esc. Dragging still uses
    // nextWordSaladPath, so sliding onto a non-neighbor is ignored.
    if (
      path.length &&
      path.indexOf(index) < 0 &&
      !cellsAreAdjacent(path[path.length - 1], index, size)
    ) {
      return { path: [index], clearOnRelease: false };
    }
    return { path: nextWordSaladPath(path, index, isActive, size), clearOnRelease: false };
  }

  function moveWordSaladPress(path, index, clearOnRelease, isActive, size) {
    var next = nextWordSaladPath(path, index, isActive, size);
    if (next === path) return { path: path, clearOnRelease: !!clearOnRelease };
    return { path: next, clearOnRelease: false };
  }

  function endWordSaladPress(path, clearOnRelease) {
    if (clearOnRelease && path && path.length === 1) return [];
    return path || [];
  }

  var EXTRA_MIN_LENGTH = 3;
  var EXTRA_COMMIT_DELAY_MS = 1000;
  // A board rendered longer ago than this may be a copy Safari reopened from
  // its cache (or a tab another device has moved on from): its answers go to
  // the server, whose card then makes the board fresh again.
  var INSTANT_BOARD_MAX_AGE_MS = 30 * 60 * 1000;

  // A board the browser brought back with Back/Forward (bfcache, or its HTTP
  // cache without asking the server) may be minutes old and still miss a word
  // solved after it was rendered; it is never fresh. A server card replaces
  // the root, and the new root is not marked.
  var HISTORY_COPY_ATTR = 'data-history-copy';

  function isHistoryNavigation(win, pageShowEvent) {
    if (pageShowEvent && pageShowEvent.persisted) return true;
    try {
      var entries = win.performance && win.performance.getEntriesByType
        ? win.performance.getEntriesByType('navigation') : [];
      return !!entries.length && entries[0].type === 'back_forward';
    } catch (error) {
      return false;
    }
  }

  function markHistoryCopies(doc) {
    doc.querySelectorAll('[data-word-salad-root]').forEach(function (root) {
      root.setAttribute(HISTORY_COPY_ATTR, '1');
    });
  }

  function boardIsFresh(root, now) {
    if (root.getAttribute(HISTORY_COPY_ATTR) === '1') return false;
    var renderedAt = Number(root.getAttribute('data-rendered-at'));
    if (!isFinite(renderedAt) || renderedAt <= 0) return false;
    return (now === undefined ? Date.now() : now) - renderedAt <= INSTANT_BOARD_MAX_AGE_MS;
  }

  function shouldCommitExtraWord(pathKey, currentPathKey, isDragging, isConnected) {
    return !!pathKey && pathKey === currentPathKey && isConnected !== false;
  }

  function keepSelectionAfterFind(kind) {
    // Required answers reset the line so the next word can start immediately.
    // Rare and off-theme finds keep the current path.
    return kind === 'rare' || kind === 'extra';
  }

  function rememberExtraWord(words, word, answers, minLength) {
    word = normalizeWord(word);
    words = words ? words.slice() : [];
    if (!word || word.length < (minLength || EXTRA_MIN_LENGTH)) {
      return { words: words, latest: '', changed: false };
    }
    if (answers && answers[word]) {
      return { words: words, latest: '', changed: false };
    }
    if (words.indexOf(word) >= 0) {
      return { words: words, latest: word, changed: false };
    }
    words.push(word);
    return { words: words, latest: word, changed: true };
  }

  function mergeFoundWords(existing, incoming) {
    var words = [];
    var seen = {};
    function add(word) {
      word = normalizeWord(word);
      if (!word || seen[word]) return;
      seen[word] = true;
      words.push(word);
    }
    (existing || []).forEach(add);
    (incoming || []).forEach(add);
    return words;
  }

  function extrasForDisplay(words, blocked) {
    blocked = blocked || {};
    return (words || []).map(normalizeWord).filter(function (word) {
      return word && word.length >= EXTRA_MIN_LENGTH && !blocked[word];
    });
  }

  function promoteConfiguredRares(extras, configured, existingRares) {
    var configuredSet = {};
    (configured || []).forEach(function (word) {
      word = normalizeWord(word);
      if (word) configuredSet[word] = true;
    });
    return mergeFoundWords(existingRares, (extras || []).filter(function (word) {
      return configuredSet[normalizeWord(word)];
    }));
  }

  function isTypingTarget(target) {
    if (!target) return false;
    var tag = (target.tagName || '').toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
    if (target.isContentEditable) return true;
    return !!(target.closest && target.closest('input, textarea, select, [contenteditable="true"]'));
  }

  function hasOpenOverlay(doc) {
    if (!doc || !doc.querySelector) return false;
    return !!(
      doc.querySelector('.new-rules-modal.is-open') ||
      doc.querySelector('[role="dialog"].is-open') ||
      doc.querySelector('[aria-modal="true"].is-open')
    );
  }

  // Backspace (or Delete) drops the path being built. Esc belongs to the
  // solve timer: it pauses the clock on every daily game.
  function shouldHandleWordSaladClearKey(event, doc) {
    if (!event || (event.key !== 'Backspace' && event.key !== 'Delete')) return false;
    if (event.defaultPrevented) return false;
    if (event.altKey || event.ctrlKey || event.metaKey) return false;
    if (isTypingTarget(event.target)) return false;
    var owner = doc || (event.target && event.target.ownerDocument) || null;
    if (hasOpenOverlay(owner)) return false;
    return true;
  }

  function normalizeWord(value) {
    return upperLetters(value)
      .replace(/Ё/g, 'Е')
      .replace(NON_LETTER_RE, '');
  }

  function offerShareFromPath(pathname) {
    var match = String(pathname || '').match(/\/(?:games\/)?(?:salad|ladder|alphabetty|week_task)\/([a-f0-9]{16,32})\/?$/i);
    return match ? match[1].toLowerCase() : '';
  }

  function stampOfferShare(body, form) {
    if (!body || typeof body.set !== 'function') return;
    // The server-rendered value is authoritative. The URL fallback keeps
    // older cached task fragments working during a rolling deploy.
    var input = form && form.querySelector
      ? form.querySelector('input[name="offer_share"]') : null;
    var explicit = input && String(input.value || '').trim();
    if (explicit) {
      body.set('offer_share', explicit);
      return;
    }
    var pageShare = global.document && global.document.body
      ? String(global.document.body.getAttribute('data-offer-share-hash') || '').trim()
      : '';
    if (pageShare) {
      body.set('offer_share', pageShare);
      return;
    }
    var share = offerShareFromPath(global.location && global.location.pathname);
    if (share) body.set('offer_share', share);
  }

  function formSubmitUrl(form) {
    // <input name="action"> shadows HTMLFormElement.action with the input node.
    if (!form) return '';
    var attr = form.getAttribute('action');
    if (attr) return attr;
    return typeof form.action === 'string' ? form.action : '';
  }

  function flushAnalyticsEvents(events) {
    var payload = events;
    if (payload && !Array.isArray(payload)) {
      if (payload.daily_timing && global.document) {
        global.document.dispatchEvent(new CustomEvent('interoves:daily-timing', { detail: payload.daily_timing }));
      }
      if (payload.replay_available && typeof global.revealReplayControl === 'function') {
        global.revealReplayControl();
      }
      events = payload.analytics_events;
    }
    var analytics = global.interovesAnalytics;
    if (!analytics || typeof analytics.flushPendingGoals !== 'function') return false;
    analytics.flushPendingGoals(events || []);
    return true;
  }

  function renderMaskEl(el, text) {
    if (!el) return;
    text = String(text || '');
    el.textContent = '';
    // A solved answer does not need per-letter boxes. Keeping it as one text
    // node preserves spaces and punctuation exactly as authored.
    if (text.indexOf('⬜') < 0) {
      el.textContent = text;
      return;
    }
    Array.prototype.forEach.call(text, function (ch) {
      var span = document.createElement('span');
      var blank = ch === '⬜';
      var isLetter = LETTER_RE.test(ch);
      span.className = blank || isLetter
        ? 'new-word-salad__glyph' + (blank ? ' is-blank' : '')
        : 'new-word-salad__separator';
      span.textContent = ch;
      if (blank) span.setAttribute('aria-hidden', 'true');
      el.appendChild(span);
    });
  }

  var TOAST_HOLD_MS = 1600;
  var TOAST_FADE_MS = 280;

  function clearToastTimers(toast) {
    if (!toast) return;
    window.clearTimeout(toast._toastHoldTimer);
    window.clearTimeout(toast._toastHideTimer);
    toast._toastHoldTimer = 0;
    toast._toastHideTimer = 0;
  }

  function fadeToast(toast) {
    if (!toast || !toast.isConnected) return;
    clearToastTimers(toast);
    toast.classList.remove('is-in');
    toast.classList.add('is-out');
    toast._toastHideTimer = window.setTimeout(function () {
      toast.remove();
    }, TOAST_FADE_MS);
  }

  // duplicateOf says what a repeated word was the first time: 'answer'
  // (default), 'rare', 'near' or 'extra'. "Уже было!" keeps that colour.
  function feedbackForResult(result, word, duplicateOf) {
    var duplicate = result === 'duplicate';
    var displayWord = upperLetters(String(word || '').trim());
    if (result === 'rare' || result === 'near') {
      // A near-answer (another form of an answer) is found like a rare word.
      return {
        word: displayWord,
        message: result === 'near' ? 'Почти ответ!' : 'Находка вне зачёта!',
        icon: result === 'near' ? 'ph-target' : 'ph-sparkle',
        duplicate: false,
        rare: true,
        near: result === 'near'
      };
    }
    if (duplicate) {
      var of = duplicateOf === 'rare' || duplicateOf === 'near' || duplicateOf === 'extra'
        ? duplicateOf : 'answer';
      return {
        word: displayWord,
        message: 'Уже было!',
        icon: 'ph-arrow-counter-clockwise',
        duplicate: true,
        rare: of === 'rare' || of === 'near',
        near: of === 'near',
        extra: of === 'extra'
      };
    }
    return {
      word: displayWord,
      message: 'Верно!',
      icon: 'ph-check-circle',
      duplicate: false,
      rare: false
    };
  }

  function showAnswerToast(root, word, result, duplicateOf) {
    var feedback = feedbackForResult(result, word, duplicateOf);
    var toast = document.querySelector('.new-word-salad__toast');
    if (!toast) {
      toast = document.createElement('div');
      toast.className = 'new-word-salad__toast';
      toast.setAttribute('role', 'status');
      toast.setAttribute('aria-live', 'polite');
      toast.setAttribute('aria-atomic', 'true');
      document.body.appendChild(toast);
    }
    clearToastTimers(toast);
    toast.classList.remove('is-in', 'is-out', 'is-duplicate', 'is-rare', 'is-near', 'is-extra');
    toast.classList.toggle('is-duplicate', feedback.duplicate);
    toast.classList.toggle('is-rare', !!feedback.rare);
    toast.classList.toggle('is-near', !!feedback.near);
    toast.classList.toggle('is-extra', !!feedback.extra);
    toast.textContent = '';

    var mark = document.createElement('span');
    mark.className = 'new-word-salad__toast-mark';
    mark.setAttribute('aria-hidden', 'true');
    var icon = document.createElement('i');
    icon.className = 'ph ' + feedback.icon;
    mark.appendChild(icon);

    var copy = document.createElement('span');
    copy.className = 'new-word-salad__toast-copy';
    if (feedback.word) {
      var answer = document.createElement('span');
      answer.className = 'new-word-salad__toast-word';
      answer.textContent = feedback.word;
      copy.appendChild(answer);
    }
    var message = document.createElement('span');
    message.className = 'new-word-salad__toast-ok';
    message.textContent = feedback.message;
    copy.appendChild(message);

    toast.appendChild(mark);
    toast.appendChild(copy);
    toast.setAttribute('aria-label', (feedback.word ? feedback.word + '. ' : '') + feedback.message);
    toast.offsetWidth;
    toast.classList.add('is-in');
    toast._toastHoldTimer = window.setTimeout(function () {
      fadeToast(toast);
    }, TOAST_HOLD_MS);
  }

  var SCRIPTS = [
    '0123456789',
    'ABCDEFGHIJKLMNOPQRSTUVWXYZ',
    'АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ',
    Array.apply(null, { length: 0x26 }).map(function (_, index) {
      return String.fromCharCode(0x0531 + index);
    }).join('') + ARMENIAN_EV
  ];

  function padWord(word, length, letter) {
    return word + new Array(Math.max(0, length - word.length) + 1).join(letter);
  }

  function trimWord(word, letter) {
    var end = word.length;
    while (end && word.charAt(end - 1) === letter) end -= 1;
    return word.slice(0, end);
  }

  // The last letter of the stem moves by one step; the tail is filled anew.
  function stepWord(stem, prefix, length, alphabet, step, filler) {
    if (stem.length <= prefix.length) return null;
    var letter = alphabet.charAt(alphabet.indexOf(stem.slice(-1)) + step);
    return padWord(stem.slice(0, -1) + letter, length, filler);
  }

  /**
   * How many first letters of each answer the player knows from the
   * alphabetical order. The server's twin is games/puzzles/salad/alphabet.py,
   * which explains the method; contracts/word_salad_known_letters.json pins both.
   */
  function knownLetterCounts(words, revealed) {
    var joined = words.join('');
    var alphabet = SCRIPTS.filter(function (script) {
      return script.split('').some(function (letter) { return joined.indexOf(letter) >= 0; });
    }).join('');
    var first = alphabet.charAt(0);
    var last = alphabet.slice(-1);
    var prefixes = words.map(function (word, index) { return word.slice(0, revealed[index]); });

    function nextAfter(bound, prefix, length) {
      var word = padWord(prefix, length, first);
      if (word > bound) return word;
      if (bound.indexOf(prefix) !== 0) return null;
      if (bound.length < length) return padWord(bound, length, first);
      return stepWord(trimWord(bound.slice(0, length), last), prefix, length, alphabet, 1, first);
    }

    function lastBefore(bound, prefix, length) {
      var word = padWord(prefix, length, last);
      if (bound === null || word < bound) return word;
      if (bound.indexOf(prefix) !== 0) return null;
      if (bound.length > length) return bound.slice(0, length);
      return stepWord(trimWord(bound, first), prefix, length, alphabet, -1, last);
    }

    var lows = [];
    var highs = [];
    var bound = '';
    var index;
    for (index = 0; index < words.length; index += 1) {
      bound = nextAfter(bound, prefixes[index], words[index].length);
      if (bound === null) return revealed.slice();
      lows[index] = bound;
    }
    bound = null;
    for (index = words.length - 1; index >= 0; index -= 1) {
      bound = lastBefore(bound, prefixes[index], words[index].length);
      if (bound === null) return revealed.slice();
      highs[index] = bound;
    }
    return lows.map(function (low, position) {
      var count = 0;
      while (count < low.length && low.charAt(count) === highs[position].charAt(count)) count += 1;
      return count;
    });
  }

  // The page's own finds and the board's rotation belong to the letters on
  // the board, not to the task revision: every save of the salad (a new rare
  // word, say) rotates the revision and used to drop them for every player.
  function boardStorageRevision(root) {
    return root.getAttribute('data-board-key') || root.getAttribute('data-task-revision') || '';
  }

  function extrasStorageKey(root) {
    try {
      var taskId = root.getAttribute('data-task-id') || '';
      var taskRevision = boardStorageRevision(root);
      var replayRunId = root.getAttribute('data-replay-run-id') || '';
      // v4 drops the pre-replay-namespace cache, which could contain replay
      // finds under the official key after a dynamic card refresh.
      return 'interoves_word_salad_extras_v4:' + taskId + ':' + taskRevision + ':' + replayRunId;
    } catch (error) {
      return '';
    }
  }

  function latestStorageKey(root) {
    try {
      var taskId = root.getAttribute('data-task-id') || '';
      var taskRevision = boardStorageRevision(root);
      var replayRunId = root.getAttribute('data-replay-run-id') || '';
      return 'interoves_word_salad_latest_v4:' + taskId + ':' + taskRevision + ':' + replayRunId;
    } catch (error) {
      return '';
    }
  }

  function orientationStorageKey(root) {
    try {
      return 'interoves_word_salad_orientation_v1:' +
        (root.getAttribute('data-task-id') || '') + ':' +
        boardStorageRevision(root) + ':' +
        (root.getAttribute('data-replay-run-id') || 'official');
    } catch (error) {
      return '';
    }
  }

  function previewStorageKey(root) {
    try {
      var url = new URL(window.location.href);
      var actor = ['actor', 'team', 'user', 'anon', 'anon_key', 'mode'].map(function (name) {
        return name + '=' + (url.searchParams.get(name) || '');
      }).join('&');
      return 'interoves_word_salad_preview_v2:' + url.pathname + ':' + actor + ':' +
        (root.getAttribute('data-task-id') || '') + ':' +
        (root.getAttribute('data-task-revision') || '');
    } catch (error) {
      return '';
    }
  }

  // ── Мгновенный вердикт (docs/offline-play-plan.md) ──────────────────────
  // With data-instant-verdict an answer word is solved on the page at once and
  // its path goes to the server in the background, in order, through this
  // queue: it lives in localStorage and every entry keeps its client_event_id,
  // so a resend after a lost response cannot count a word twice. The server's
  // card replaces the page's once the queue is empty. If the server disagrees,
  // the page reloads and shows the server's board.
  var SALAD_OUTBOX_KEY = 'interoves:salad-outbox:v1';
  var saladOutbox = null;
  var saladFlushing = false;
  var saladFlushAgain = false;
  var saladRetryMs = 1000;
  var SALAD_SEND_TIMEOUT_MS = 20000;
  var saladRetryTimer = 0;
  var saladServerCards = {};
  var saladDiverged = {};
  // A 403 is this page's CSRF token gone stale (a login or logout elsewhere):
  // the paths stay queued and go out after a reload, not from this page.
  var saladPaused = false;

  function saladQueue() {
    if (saladOutbox || !global.InterovesOutbox) return saladOutbox;
    var storage;
    try {
      storage = global.localStorage;
      storage.getItem(SALAD_OUTBOX_KEY);
    } catch (error) {
      storage = undefined;
    }
    saladOutbox = global.InterovesOutbox.createOutbox({ key: SALAD_OUTBOX_KEY, storage: storage });
    return saladOutbox;
  }

  // The page's daily timer: its session and the visible time the server has
  // not confirmed (lost heartbeats, no network).
  function saladTimerClaim() {
    var doc = global.document;
    var timerRoot = doc && doc.querySelector('[data-daily-timer]');
    var sessionId = (timerRoot && timerRoot.getAttribute('data-timing-session-id')) || '';
    var api = global.interovesDailySolveTimer;
    var timer = api && api.current;
    var unconfirmedMs = sessionId && timer && typeof timer.unconfirmedMs === 'function'
      ? Math.max(0, Math.floor(Number(timer.unconfirmedMs()) || 0))
      : 0;
    return { sessionId: sessionId, unconfirmedMs: unconfirmedMs };
  }

  function entryField(entry, name) {
    var found = '';
    (entry.fields || []).forEach(function (pair) {
      if (pair[0] === name) found = String(pair[1]);
    });
    return found;
  }

  // A queued word revives its timer session on the server before it may
  // complete the game, which freezes the time (2026-12-08: words found without
  // the network were sent from the next page, and the game ended at 0:00).
  // Every word of the session claims the longest stretch any of them saw:
  // the first one to arrive is the one the server credits.
  // ``live`` is this page's timer claim when the page shows the entry's board,
  // otherwise null: the session belongs to the tab, not to a game, so another
  // game's page has the same one, and its timer's time is not this salad's.
  function queuedSaladClaimMs(entry, queued, live) {
    var sessionId = entryField(entry, 'timing_session_id');
    if (!sessionId) return 0;
    var claimed = 0;
    (queued || []).concat([entry]).forEach(function (item) {
      if (String(item.scope) !== String(entry.scope)) return;
      if (entryField(item, 'timing_session_id') !== sessionId) return;
      claimed = Math.max(claimed, Number(entryField(item, 'timing_unconfirmed_ms')) || 0);
    });
    if (live && live.sessionId === sessionId) claimed = Math.max(claimed, Number(live.unconfirmedMs) || 0);
    return Math.floor(claimed);
  }

  function stampSaladTimerClaim(body, entry) {
    var queue = saladQueue();
    var doc = global.document;
    var onBoard = !!doc && Array.prototype.some.call(
      doc.querySelectorAll('[data-word-salad-root]'),
      function (root) { return root.getAttribute('data-task-id') === String(entry.scope); }
    );
    var claimed = queuedSaladClaimMs(entry, queue ? queue.entries(entry.scope) : [], onBoard ? saladTimerClaim() : null);
    if (claimed > 0) body.set('timing_unconfirmed_ms', String(claimed));
  }

  // 'sent' / 'retry' / 'drop' for InterovesOutbox.flush.
  function sendQueuedSaladPath(entry) {
    var taskId = String(entry.scope);
    var body = new FormData();
    entry.fields.forEach(function (pair) { body.append(pair[0], pair[1]); });
    stampSaladTimerClaim(body, entry);
    if (global.InterovesPageCsrf) global.InterovesPageCsrf.stampFormData(body);
    // A request that never settles would hold the whole queue (and the
    // hints) forever; the resend is safe, client_event_id dedupes it.
    var controller = typeof global.AbortController === 'function' ? new global.AbortController() : null;
    var timer = controller ? global.setTimeout(function () { controller.abort(); }, SALAD_SEND_TIMEOUT_MS) : 0;
    return fetch(entry.url, {
      method: 'POST',
      headers: {
        'X-Requested-With': 'XMLHttpRequest',
        'X-Interoves-Play-Mode': entry.mode || ''
      },
      body: body,
      credentials: 'same-origin',
      signal: controller ? controller.signal : undefined
    }).then(function (response) {
      if (timer) global.clearTimeout(timer);
      if (response.status >= 500 || response.status === 429 || response.status === 408) return 'retry';
      if (response.status === 403) {
        saladPaused = true;
        showSaladPausedNote(taskId);
        return 'retry';
      }
      return response.json().catch(function () { return null; }).then(function (data) {
        if (!data) return response.ok ? 'retry' : divergedSaladPath(taskId);
        flushAnalyticsEvents(data);
        if (data.replay_available && typeof global.revealReplayControl === 'function') {
          global.revealReplayControl();
        }
        var verdict = queuedSaladVerdict(entry, data);
        if (verdict === 'credited' && data.update_task_html_new) {
          saladServerCards[taskId] = data.update_task_html_new;
        }
        return verdict === 'diverged' ? divergedSaladPath(taskId) : 'sent';
      });
    });
  }

  // WordSaladChecker's comment for a word this actor already has
  // (games/puzzles/salad/submission.py).
  var SALAD_ALREADY_FOUND_COMMENT = 'Слово уже открыто';

  // 'credited' — this send counted the word; 'known' — the server already had
  // it from another send of the same word under another client_event_id (two
  // sends racing): the page was right, only late, so its board stays;
  // 'diverged' — the server disagrees and the page reloads. A 'duplicate' is
  // 'known' only when the server says the earlier send of this path counted
  // what the page counted (word_salad_duplicate_of): a direct check and a
  // queued send of one path can race. Otherwise it stays diverged.
  // A rare find leaves the board as it is: the server only confirms it.
  function queuedSaladVerdict(entry, data) {
    if (data && data.status === 'duplicate') {
      var counted = entry && entry.kind === 'rare' ? 'Partial' : 'Ok';
      return data.word_salad_duplicate_of === counted ? 'known' : 'diverged';
    }
    if (!data || data.status !== 'ok') return 'diverged';
    if (entry && entry.kind === 'rare' ? data.word_salad_rare : data.word_salad_correct) return 'credited';
    if (data.word_salad_comment === SALAD_ALREADY_FOUND_COMMENT) return 'known';
    return 'diverged';
  }

  function divergedSaladPath(taskId) {
    saladDiverged[taskId] = true;
    return 'drop';
  }

  function scheduleSaladFlush(delay) {
    if (saladRetryTimer) global.clearTimeout(saladRetryTimer);
    saladRetryTimer = global.setTimeout(function () {
      saladRetryTimer = 0;
      flushSaladOutbox();
    }, delay);
  }

  function flushSaladOutbox() {
    var outbox = saladQueue();
    if (!outbox || saladPaused) return;
    if (!outbox.size()) {
      // Nothing left to send: no board may stay locked as syncing.
      if (!saladFlushing && global.document) {
        global.document.querySelectorAll('[data-word-salad-root].is-syncing').forEach(function (root) {
          finishSaladScope(root.getAttribute('data-task-id') || '');
        });
      }
      return;
    }
    if (saladFlushing) {
      saladFlushAgain = true;
      return;
    }
    // No navigator.onLine gate: Chrome can keep it at false while the
    // network works (VPN, virtual adapters), and the queue then never sent a
    // word, across reloads too. A send that really fails is retried below.
    var scopes = [];
    outbox.entries().forEach(function (entry) {
      if (scopes.indexOf(String(entry.scope)) < 0) scopes.push(String(entry.scope));
    });
    saladFlushing = true;
    global.InterovesOutbox.flush(outbox, null, sendQueuedSaladPath).then(function (result) {
      saladFlushing = false;
      if (saladFlushAgain) {
        saladFlushAgain = false;
        flushSaladOutbox();
      } else if (result.left) {
        scheduleSaladFlush(saladRetryMs);
        saladRetryMs = Math.min(saladRetryMs * 2, 16000);
        return;
      }
      saladRetryMs = 1000;
      scopes.forEach(finishSaladScope);
    });
  }

  function saladRootFor(taskId) {
    return global.document.querySelector('[data-word-salad-root][data-task-id="' + taskId + '"]');
  }

  // While the server has not seen a word the page solved, its cards miss
  // that word and applyNewUiTaskHtml drops them, a hint's card too; so a
  // hint waits until the queue is through.
  function showSaladPausedNote(taskId) {
    var root = saladRootFor(taskId);
    if (!root || root.querySelector('.new-word-salad__paused-note')) return;
    var note = global.document.createElement('p');
    note.className = 'new-word-salad__paused-note';
    note.setAttribute('role', 'status');
    note.textContent = 'Сервер не принял слова с этой страницы: она устарела. '
      + 'Найденные слова сохранены на этом устройстве — обновите страницу, и они отправятся.';
    root.insertBefore(note, root.firstChild);
  }

  function setSaladSyncing(root, syncing) {
    if (!root) return;
    root.classList.toggle('is-syncing', !!syncing);
    root.querySelectorAll('.new-word-salad__hint-btn').forEach(function (button) {
      button.disabled = !!syncing;
    });
  }

  // The queue of a task is empty: show the server's board.
  function finishSaladScope(taskId) {
    if (saladQueue().size(taskId)) return;
    var root = saladRootFor(taskId);
    if (saladDiverged[taskId]) {
      delete saladDiverged[taskId];
      // A path left by another page or account: only its own board reloads.
      if (root) global.location.reload();
      return;
    }
    var card = saladServerCards[taskId];
    if (!card) {
      setSaladSyncing(root, false);
      return;
    }
    if (root && activeDragRoot === root) {
      // Do not swap the board under a finger; try again after the press.
      global.setTimeout(function () { finishSaladScope(taskId); }, 300);
      return;
    }
    delete saladServerCards[taskId];
    if (root && typeof root.__keepWordSaladSelection === 'function') root.__keepWordSaladSelection();
    if (typeof global.applyNewUiTaskHtml === 'function') global.applyNewUiTaskHtml(card);
    // applyNewUiTaskHtml may keep this board (a card missing a word solved
    // here, or one deferred while tracing): the queue is through either way,
    // so the hints must not stay locked.
    if (root && root.isConnected) setSaladSyncing(root, false);
  }

  // «Показать ненужные буквы»: one choice for every salad on this device.
  var SPENT_KEY = 'interoves_word_salad_show_spent_v1';
  var showSpent = null;

  function spentShown() {
    if (showSpent === null) {
      try { showSpent = localStorage.getItem(SPENT_KEY) === '1'; } catch (error) { showSpent = false; }
    }
    return showSpent;
  }

  function setSpentShown(shown) {
    showSpent = !!shown;
    try { localStorage.setItem(SPENT_KEY, showSpent ? '1' : '0'); } catch (error) {}
    document.querySelectorAll('[data-word-salad-root]').forEach(function (root) {
      if (typeof root.__syncWordSaladSpent === 'function') root.__syncWordSaladSpent();
    });
  }

  function initWordSalad(scope) {
    var container = scope && scope.querySelectorAll ? scope : document;
    var roots = [];
    if (container.matches && container.matches('[data-word-salad-root]')) roots.push(container);
    Array.prototype.push.apply(
      roots,
      Array.prototype.slice.call(container.querySelectorAll('[data-word-salad-root]'))
    );

    roots.forEach(function (root) {
      if (root.getAttribute('data-word-salad-bound') === '1') return;
      root.setAttribute('data-word-salad-bound', '1');

      var currentPath = [];
      var dragPoint = null;
      var dragPointerId = null;
      var attemptedPaths = {};
      var busy = false;
      var lastRejectedPathKey = '';
      var clearSingleOnRelease = false;
      var cells = Array.prototype.slice.call(root.querySelectorAll('[data-word-salad-cell]'));
      var cellByIndex = {};
      var currentEl = root.querySelector('[data-word-salad-current]');
      var pathInput = root.querySelector('[data-word-salad-path]');
      var form = root.querySelector('.new-word-salad__form');
      var resetBtn = root.querySelector('[data-word-salad-reset]');
      var resetWrap = root.querySelector('[data-word-salad-reset-wrap]');
      var extrasEl = root.querySelector('[data-word-salad-extras]');
      var extrasListEl = root.querySelector('[data-word-salad-extras-list]');
      var raresEl = root.querySelector('[data-word-salad-rares]');
      var raresListEl = root.querySelector('[data-word-salad-rares-list]');
      var rareTooltip = (raresEl && raresEl.getAttribute('data-rare-tooltip')) || '';
      var nearsEl = root.querySelector('[data-word-salad-nears]');
      var nearsListEl = root.querySelector('[data-word-salad-nears-list]');
      var nearTooltip = (nearsEl && nearsEl.getAttribute('data-near-tooltip')) || '';
      var extraTooltip = (extrasEl && extrasEl.getAttribute('data-extra-tooltip')) || '';
      var latestKey = latestStorageKey(root);
      var extraWords = [];
      var latestExtra = '';
      var rareWords = [];
      var latestKind = '';
      var latestWord = '';
      // Rare words and near-answers alike: found, stored and confirmed the
      // same way, then shown in their own bands.
      var configuredRares = String(root.getAttribute('data-rare-words') || '')
        .split(',')
        .map(normalizeWord)
        .filter(Boolean);
      var configuredNears = String(root.getAttribute('data-near-words') || '')
        .split(',')
        .map(normalizeWord)
        .filter(Boolean);
      var idleFindTimer = 0;
      var idleFindPathKey = '';
      var gridEl = root.querySelector('[data-word-salad-grid]');
      var pathSvg = root.querySelector('[data-word-salad-path-svg]');
      var pathLine = root.querySelector('[data-word-salad-path-line]');
      var linksSvg = root.querySelector('[data-word-salad-links-svg]');
      var spentToggle = root.querySelector('[data-word-salad-spent-toggle]');
      var solvedEl = root.querySelector('[data-word-salad-solved]');
      var orientationEl = root.querySelector('[data-word-salad-orientation]');
      var orientationButtons = Array.prototype.slice.call(root.querySelectorAll('[data-word-salad-transform]'));
      var gridRows = Array.prototype.slice.call(root.querySelectorAll('.new-word-salad__row'));
      var orientationKey = orientationStorageKey(root);
      var gridSide = sideOf(root.getAttribute('data-grid-side'));
      var orientation = identityOrientation(gridSide);
      var wordPoints = Number(root.getAttribute('data-word-points'));
      if (!isFinite(wordPoints) || wordPoints < 0) wordPoints = 0;
      var hintPenalty = Number(root.getAttribute('data-hint-penalty'));
      if (!isFinite(hintPenalty) || hintPenalty < 0) hintPenalty = 0;
      // Task hints (as in Десяточка) are not in the board state: the server sends their total.
      var taskHintPenalty = Number(root.getAttribute('data-task-hint-penalty'));
      if (!isFinite(taskHintPenalty) || taskHintPenalty < 0) taskHintPenalty = 0;
      var isPreview = !!root.closest('.support-preview-readonly');
      // Found pills open «suggest another category» (salad_find_suggest.js).
      var findSuggestTip = !isPreview && root.hasAttribute('data-find-suggest-url')
        ? 'Нажмите, чтобы предложить другую категорию.'
        : '';
      // A found pill explains its category; a clickable one also says it opens the suggestion.
      function pillTooltip(tooltip) {
        return [tooltip, findSuggestTip].filter(Boolean).join(' ');
      }
      // A pill that opens the suggestion is reachable from the keyboard too.
      function setPillSuggestable(pill, on) {
        if (on) {
          pill.setAttribute('tabindex', '0');
          pill.setAttribute('aria-haspopup', 'dialog');
        } else {
          pill.removeAttribute('tabindex');
          pill.removeAttribute('aria-haspopup');
        }
      }
      var storageKey = isPreview ? previewStorageKey(root) : '';
      // Live play shows the server's finds only. Every extra is an attempt on
      // the server, so a copy in the browser could add nothing but finds that
      // a reset elsewhere (another device, a teammate, support) had removed,
      // and it sent them back. The read-only preview has no server: it keeps
      // its finds here.
      var extrasKey = isPreview ? extrasStorageKey(root) : '';
      if (!isPreview) {
        try { localStorage.removeItem(extrasStorageKey(root)); } catch (error) {}
      }
      var instantVerdict = !isPreview && !!form && root.getAttribute('data-instant-verdict') === '1' &&
        !!saladQueue() && !!global.InterovesClientEventId;

      function restoreOrientation() {
        if (!orientationKey) return;
        try {
          var stored = JSON.parse(localStorage.getItem(orientationKey) || 'null');
          if (isValidOrientation(stored, gridSide)) orientation = stored.map(Number);
        } catch (error) {}
      }

      function saveOrientation() {
        if (!orientationKey) return;
        try { localStorage.setItem(orientationKey, JSON.stringify(orientation)); } catch (error) {}
      }

      function renderOrientation() {
        orientation.forEach(function (cellIndexValue, slot) {
          var cell = cellByIndex[cellIndexValue];
          var row = gridRows[Math.floor(slot / gridSide)];
          if (cell && row) row.appendChild(cell);
        });
        window.requestAnimationFrame(renderGridOverlays);
      }

      function setOrientationButtonsDisabled(disabled) {
        orientationButtons.forEach(function (button) { button.disabled = !!disabled; });
      }

      function applyOrientation(operation) {
        if (busy) return;
        activeDragRoot = null;
        clearSelection();
        orientation = transformOrientation(orientation, operation, gridSide);
        renderOrientation();
        saveOrientation();
      }

      function cellIndex(cell) {
        var value = parseInt(cell && cell.getAttribute('data-index'), 10);
        return isNaN(value) ? -1 : value;
      }

      function wordIndex(wordRow) {
        var value = parseInt(wordRow && wordRow.getAttribute('data-word-index'), 10);
        return isNaN(value) ? -1 : value;
      }

      function wordLength(wordRow) {
        return parseInt(wordRow && wordRow.getAttribute('data-word-length'), 10) || 0;
      }

      // A letter the board no longer needs can still be traced while it is shown.
      function isSelectable(cell) {
        return !!cell && (cell.classList.contains('is-active') || cell.classList.contains('is-spent'));
      }

      function isSelectableIndex(index) {
        return isSelectable(cellByIndex[index]);
      }

      function selectedWord(path) {
        return (path || currentPath).map(function (index) {
          var cell = cellByIndex[index];
          if (!cell) return '';
          return (cell.getAttribute('data-letter') || '').trim();
        }).join('');
      }

      function cellCenter(cell, gridRect) {
        var rect = cell.getBoundingClientRect();
        return [
          rect.left - gridRect.left + rect.width / 2,
          rect.top - gridRect.top + rect.height / 2
        ];
      }

      function renderNeighborLinks() {
        if (!gridEl || !linksSvg) return;
        var gridRect = gridEl.getBoundingClientRect();
        if (!gridRect.width || !gridRect.height) return;
        linksSvg.setAttribute('viewBox', '0 0 ' + gridRect.width + ' ' + gridRect.height);
        var active = cells.filter(function (cell) { return cell.classList.contains('is-active'); });
        var centers = {};
        active.forEach(function (cell) {
          centers[cellIndex(cell)] = cellCenter(cell, gridRect);
        });
        var pairs = neighborPairs(Object.keys(centers), gridSide);
        while (linksSvg.firstChild) linksSvg.removeChild(linksSvg.firstChild);
        pairs.forEach(function (pair) {
          var from = centers[pair[0]];
          var to = centers[pair[1]];
          if (!from || !to) return;
          var line = document.createElementNS(SVG_NS, 'line');
          line.setAttribute('x1', String(from[0]));
          line.setAttribute('y1', String(from[1]));
          line.setAttribute('x2', String(to[0]));
          line.setAttribute('y2', String(to[1]));
          linksSvg.appendChild(line);
        });
      }

      function renderPath() {
        if (!gridEl || !pathSvg || !pathLine) return;
        var gridRect = gridEl.getBoundingClientRect();
        if (!gridRect.width || !gridRect.height) return;
        var points = currentPath.map(function (index) {
          var cell = cellByIndex[index];
          if (!isSelectable(cell)) return null;
          return cellCenter(cell, gridRect);
        }).filter(Boolean);
        pathSvg.setAttribute('viewBox', '0 0 ' + gridRect.width + ' ' + gridRect.height);
        var serialized = points.map(function (point) { return point[0] + ',' + point[1]; });
        if (serialized.length === 1) serialized.push(serialized[0]);
        pathLine.setAttribute('points', serialized.join(' '));
        var sample = cellByIndex[currentPath[0]] || cells[0];
        if (sample) {
          var cellRect = sample.getBoundingClientRect();
          var svgRect = pathSvg.getBoundingClientRect();
          var scale = svgRect.width ? (gridRect.width / svgRect.width) : 1;
          var stroke = Math.min(cellRect.width, cellRect.height) * 0.55 * scale;
          pathLine.style.strokeWidth = String(stroke);
        }
      }

      function renderGridOverlays() {
        renderNeighborLinks();
        renderPath();
      }

      function syncSolvedState() {
        var complete = root.getAttribute('data-word-salad-complete') === '1' ||
          (wordRows().length > 0 && wordRows('.new-word-salad__word:not(.is-solved)').length === 0);
        if (solvedEl) solvedEl.hidden = !complete;
        if (orientationEl) orientationEl.hidden = complete && !spentShown();
        syncAnswerSuggestTips(complete);
      }

      // A solved salad lets answer pills open «suggest another category» too.
      function syncAnswerSuggestTips(complete) {
        root.classList.toggle('is-complete', !!complete);
        if (!findSuggestTip) return;
        wordRows().forEach(function (wordRow) {
          var pill = wordRow.querySelector('.new-word-salad__pill');
          if (!pill) return;
          var clickable = complete && wordRow.classList.contains('is-solved');
          if (clickable) {
            pill.setAttribute('data-tooltip', findSuggestTip);
          } else if (pill.getAttribute('data-tooltip') === findSuggestTip) {
            pill.removeAttribute('data-tooltip');
          }
          setPillSuggestable(pill, clickable);
          if (clickable) pill.setAttribute('role', 'button'); else pill.removeAttribute('role');
        });
      }

      function setCellActive(cell, active) {
        if (!cell) return;
        cell.classList.toggle('is-active', active);
        renderCell(cell);
        if (pathContainsInactiveCell(currentPath, isSelectableIndex)) clearSelection();
        syncSpentToggle();
        cell.classList.remove('is-selected');
        cell.setAttribute('aria-pressed', 'false');
        window.requestAnimationFrame(renderNeighborLinks);
      }

      // Letter, label and press state of a cell: needed, spent but shown, or empty.
      function renderCell(cell) {
        var active = cell.classList.contains('is-active');
        var spent = !active && spentShown();
        var letter = cell.getAttribute('data-letter') || '';
        var number = cellIndex(cell) + 1;
        cell.classList.toggle('is-spent', spent);
        cell.disabled = !active && !spent;
        var letterEl = cell.querySelector('[data-word-salad-letter]');
        if (letterEl) letterEl.textContent = active || spent ? letter : '';
        cell.setAttribute('aria-label', active
          ? 'Клетка ' + number + ': ' + letter
          : spent ? 'Ненужная буква, клетка ' + number + ': ' + letter : 'Пустая клетка ' + number);
      }

      function syncSpentToggle() {
        var shown = spentShown();
        root.classList.toggle('shows-spent', shown);
        if (!spentToggle) return;
        spentToggle.hidden = cells.every(function (cell) { return cell.classList.contains('is-active'); });
        spentToggle.setAttribute('aria-pressed', shown ? 'true' : 'false');
        var icon = spentToggle.querySelector('.ph');
        if (icon) icon.className = 'ph ' + (shown ? 'ph-eye-slash' : 'ph-eye');
        var label = spentToggle.querySelector('span');
        if (label) label.textContent = shown ? 'Скрыть ненужные буквы' : 'Показать ненужные буквы';
      }

      root.__syncWordSaladSpent = function () {
        cells.forEach(renderCell);
        syncSpentToggle();
        syncSolvedState();
        if (pathContainsInactiveCell(currentPath, isSelectableIndex)) clearSelection();
        window.requestAnimationFrame(renderGridOverlays);
      };

      function renderSelection() {
        cells.forEach(function (cell) {
          cell.classList.remove('is-selected');
          cell.setAttribute('aria-pressed', 'false');
        });
        currentPath.forEach(function (index) {
          var cell = cellByIndex[index];
          if (!isSelectable(cell)) return;
          cell.classList.add('is-selected');
          cell.setAttribute('aria-pressed', 'true');
        });
        if (currentEl) currentEl.textContent = selectedWord();
        if (pathInput) pathInput.value = JSON.stringify(currentPath);
        if (resetBtn) resetBtn.disabled = currentPath.length === 0;
        if (resetWrap) resetWrap.classList.toggle('is-idle', currentPath.length === 0);
        // salad_find_suggest.js shows its button for a non-empty selection.
        if (typeof global.CustomEvent === 'function') {
          root.dispatchEvent(new global.CustomEvent('wordsalad:selection', {
            bubbles: true,
            detail: { path: currentPath.slice(), word: selectedWord() }
          }));
        }
        window.requestAnimationFrame(renderGridOverlays);
      }

      function clearSelection() {
        stopDrag();
        cancelIdleFind();
        currentPath = [];
        attemptedPaths = {};
        lastRejectedPathKey = '';
        clearSingleOnRelease = false;
        renderSelection();
      }

      function cancelIdleFind() {
        if (idleFindTimer) window.clearTimeout(idleFindTimer);
        idleFindTimer = 0;
        idleFindPathKey = '';
      }

      function scheduleIdleFind() {
        cancelIdleFind();
        if (currentPath.length < EXTRA_MIN_LENGTH && !isConfiguredRare(selectedWord())) return;
        idleFindPathKey = currentPath.join(',');
        idleFindTimer = window.setTimeout(function () {
          idleFindTimer = 0;
          if (!shouldCommitExtraWord(
            idleFindPathKey,
            currentPath.join(','),
            activeDragRoot === root,
            root.isConnected
          )) {
            return;
          }
          maybeCheck({ fromIdle: true });
        }, EXTRA_COMMIT_DELAY_MS);
      }

      function applyPath(next, nextClearOnRelease) {
        var changed = next !== currentPath;
        clearSingleOnRelease = !!nextClearOnRelease;
        if (!changed) return;
        cancelIdleFind();
        if (next.length < currentPath.length) attemptedPaths = {};
        currentPath = next;
        renderSelection();
        if (activeDragRoot === root) maybeCheck();
        scheduleIdleFind();
      }

      function appendCell(cell) {
        if (!isSelectable(cell)) return;
        var moved = moveWordSaladPress(
          currentPath,
          cellIndex(cell),
          clearSingleOnRelease,
          isSelectableIndex,
          gridSide
        );
        applyPath(moved.path, moved.clearOnRelease);
      }

      function finishPress() {
        var next = endWordSaladPress(currentPath, clearSingleOnRelease);
        clearSingleOnRelease = false;
        if (next !== currentPath) {
          cancelIdleFind();
          currentPath = next;
          attemptedPaths = {};
          lastRejectedPathKey = '';
          renderSelection();
          return;
        }
        maybeCheck();
      }

      function wordRows(selector) {
        return Array.prototype.slice.call(root.querySelectorAll(selector || '.new-word-salad__word'));
      }

      function unsolvedLengths() {
        return wordRows('.new-word-salad__word:not(.is-solved)[data-word-length]').map(wordLength)
          .filter(function (length) { return length > 0; });
      }

      function requiredAnswerSet() {
        var answers = {};
        wordRows().forEach(function (wordRow) {
          var required = normalizeWord(
            wordRow.getAttribute('data-word-normalized') ||
            wordRow.getAttribute('data-preview-normalized') ||
            ''
          );
          if (required) answers[required] = true;
          if (!wordRow.classList.contains('is-solved')) return;
          var mask = wordRow.querySelector('.new-word-salad__mask');
          var solved = normalizeWord(mask ? mask.textContent : '');
          if (solved) answers[solved] = true;
        });
        return answers;
      }

      function answerWordSet() {
        var answers = requiredAnswerSet();
        configuredRares.forEach(function (word) { answers[word] = true; });
        rareWords.forEach(function (word) { answers[word] = true; });
        return answers;
      }

      function unsolvedAnswerWords() {
        return wordRows('.new-word-salad__word:not(.is-solved)').map(function (wordRow) {
          return wordRow.getAttribute('data-word-normalized') ||
            wordRow.getAttribute('data-preview-normalized') || '';
        });
      }

      function restorePendingSelection() {
        if (!pendingSelection) return;
        var taskId = root.getAttribute('data-task-id') || '';
        if (String(pendingSelection.taskId) !== String(taskId)) return;
        var path = pendingSelection.path;
        var expectedWord = normalizeWord(pendingSelection.word);
        pendingSelection = null;
        if (!Array.isArray(path) || !expectedWord || pathContainsInactiveCell(path, isSelectableIndex)) return;
        var restoredWord = normalizeWord(selectedWord(path));
        if (restoredWord !== expectedWord) return;
        currentPath = path.slice();
      }

      function saveLatestFound() {
        if (!latestKey) return;
        try {
          localStorage.setItem(latestKey, JSON.stringify({
            kind: latestKind || '',
            word: latestWord || ''
          }));
        } catch (error) {}
      }

      function restoreLatestFound() {
        var state = null;
        try { state = JSON.parse(localStorage.getItem(latestKey) || 'null'); } catch (error) {}
        if (state && typeof state === 'object' && state.word) {
          latestKind = String(state.kind || '');
          latestWord = normalizeWord(state.word);
          return;
        }
        if (latestExtra) {
          latestKind = 'extra';
          latestWord = latestExtra;
        }
      }

      function answerRowWord(wordRow) {
        if (!wordRow) return '';
        var fromAttr = normalizeWord(
          wordRow.getAttribute('data-word-normalized') ||
          wordRow.getAttribute('data-preview-normalized') ||
          ''
        );
        if (fromAttr) return fromAttr;
        if (!wordRow.classList.contains('is-solved')) return '';
        var mask = wordRow.querySelector('.new-word-salad__mask');
        return normalizeWord(mask ? mask.textContent : '');
      }

      function findLatestTarget() {
        if (!latestWord) return null;
        var match = null;
        if (latestKind === 'answer') {
          match = wordRows('.new-word-salad__word.is-solved').find(function (row) {
            return answerRowWord(row) === latestWord;
          });
          if (match) return match;
        }
        if (latestKind === 'rare') {
          match = sidePill(latestWord);
          if (match) return match;
        }
        if (latestKind === 'extra' && extrasListEl) {
          match = Array.prototype.find.call(
            extrasListEl.querySelectorAll('.new-word-salad__extra'),
            function (item) { return normalizeWord(item.textContent) === latestWord; }
          );
          if (match) return match;
        }
        match = wordRows('.new-word-salad__word.is-solved').find(function (row) {
          return answerRowWord(row) === latestWord;
        });
        if (match) return match;
        match = sidePill(latestWord);
        if (match) return match;
        if (extrasListEl) {
          match = Array.prototype.find.call(
            extrasListEl.querySelectorAll('.new-word-salad__extra'),
            function (item) { return normalizeWord(item.textContent) === latestWord; }
          );
        }
        return match || null;
      }

      function applyLatestHighlight(animate) {
        root.querySelectorAll('.is-latest, .is-fresh').forEach(function (el) {
          el.classList.remove('is-latest', 'is-fresh');
        });
        var target = findLatestTarget();
        if (!target) return;
        target.classList.add('is-latest');
        if (animate) target.classList.add('is-fresh');
      }

      function markLatestFound(kind, word, animate) {
        latestKind = kind || '';
        latestWord = normalizeWord(word);
        if (!latestWord) return;
        saveLatestFound();
        applyLatestHighlight(!!animate);
      }

      function saveExtraWords() {
        if (!extrasKey) return;
        try {
          localStorage.setItem(extrasKey, JSON.stringify({
            words: extraWords,
            latest: latestExtra
          }));
        } catch (error) {}
      }

      function renderExtraWords() {
        if (!extrasEl || !extrasListEl) return;
        extrasListEl.textContent = '';
        extrasListEl.classList.remove('is-scrollable');
        var shown = extrasForDisplay(extraWords, answerWordSet());
        if (!shown.length) {
          extrasEl.hidden = true;
          return;
        }
        extrasEl.hidden = false;
        shown.forEach(function (word) {
          var item = document.createElement('li');
          item.className = 'new-word-salad__pill new-word-salad__extra';
          item.textContent = word;
          if (pillTooltip(extraTooltip)) item.setAttribute('data-tooltip', pillTooltip(extraTooltip));
          if (findSuggestTip) setPillSuggestable(item, true);
          extrasListEl.appendChild(item);
        });
        extrasListEl.classList.toggle(
          'is-scrollable',
          extrasListEl.scrollHeight > extrasListEl.clientHeight + 1
        );
      }

      function readExtraPills() {
        if (!extrasListEl) return [];
        return Array.prototype.slice.call(extrasListEl.querySelectorAll('.new-word-salad__extra')).map(function (item) {
          return normalizeWord(item.textContent);
        }).filter(Boolean);
      }

      function restoreExtraWords() {
        var storedWords = [];
        var storedLatest = '';
        if (extrasKey) {
          var state = null;
          try { state = JSON.parse(localStorage.getItem(extrasKey) || 'null'); } catch (error) {}
          if (state && typeof state === 'object') {
            storedWords = Array.isArray(state.words) ? state.words : [];
            storedLatest = normalizeWord(state.latest || '');
          }
        }
        extraWords = mergeFoundWords(extraWords, storedWords).filter(function (word) {
          return word.length >= EXTRA_MIN_LENGTH;
        });
        latestExtra = storedLatest || extraWords[extraWords.length - 1] || '';
        rareWords = promoteConfiguredRares(extraWords, configuredRares, rareWords);
        if (latestKind === 'extra' && isConfiguredRare(latestWord)) {
          latestKind = 'rare';
          saveLatestFound();
        }
        renderRareWords();
        renderExtraWords();
        saveExtraWords();
      }

      function renderSideBand(bandEl, listEl, words, className, tooltip) {
        if (!bandEl || !listEl) return;
        listEl.textContent = '';
        if (!words.length) {
          bandEl.hidden = true;
          return;
        }
        bandEl.hidden = false;
        words.forEach(function (word) {
          var item = document.createElement('li');
          item.className = className;
          item.textContent = word;
          if (pillTooltip(tooltip)) item.setAttribute('data-tooltip', pillTooltip(tooltip));
          if (findSuggestTip) setPillSuggestable(item, true);
          listEl.appendChild(item);
        });
      }

      function renderRareWords() {
        renderSideBand(
          raresEl, raresListEl,
          rareWords.filter(function (word) { return !isConfiguredNear(word); }),
          'new-word-salad__pill new-word-salad__rare', rareTooltip
        );
        renderSideBand(
          nearsEl, nearsListEl,
          rareWords.filter(isConfiguredNear),
          'new-word-salad__pill new-word-salad__rare is-near', nearTooltip
        );
      }

      function sidePills() {
        return [raresListEl, nearsListEl].reduce(function (pills, listEl) {
          if (!listEl) return pills;
          return pills.concat(Array.prototype.slice.call(listEl.querySelectorAll('.new-word-salad__rare')));
        }, []);
      }

      function sidePill(word) {
        return sidePills().find(function (item) { return normalizeWord(item.textContent) === word; }) || null;
      }

      function readRarePills() {
        return sidePills().map(function (item) {
          return normalizeWord(item.textContent);
        }).filter(Boolean);
      }

      function addRareWord(word) {
        var remembered = rememberExtraWord(rareWords, word, requiredAnswerSet(), 1);
        if (!remembered.latest) return false;
        if (remembered.changed) {
          rareWords = remembered.words;
          renderRareWords();
          renderExtraWords();
        }
        markLatestFound('rare', remembered.latest, true);
        return remembered.changed;
      }

      function isConfiguredRare(word) {
        return configuredRares.indexOf(normalizeWord(word)) >= 0;
      }

      function isConfiguredNear(word) {
        return configuredNears.indexOf(normalizeWord(word)) >= 0;
      }

      function sideFindResult(word) {
        return isConfiguredNear(word) ? 'near' : 'rare';
      }

      // What a word the server calls a duplicate was when first found.
      function duplicateKind(word) {
        var normalized = normalizeWord(word);
        if (isConfiguredNear(normalized)) return 'near';
        if (isConfiguredRare(normalized) || rareWords.indexOf(normalized) >= 0) return 'rare';
        return requiredAnswerSet()[normalized] ? 'answer' : 'extra';
      }

      function addExtraWord(word) {
        var remembered = rememberExtraWord(extraWords, word, answerWordSet());
        if (!remembered.latest) return;
        extraWords = remembered.words;
        latestExtra = remembered.latest;
        if (remembered.changed) {
          saveExtraWords();
          renderExtraWords();
        }
        markLatestFound('extra', remembered.latest, true);
      }

      function setChecking(checking) {
        root.classList.toggle('is-checking', !!checking);
        setOrientationButtonsDisabled(checking);
        if (checking) root.setAttribute('aria-busy', 'true');
        else root.removeAttribute('aria-busy');
      }

      function finishWrong(pathKey, extraWord) {
        busy = false;
        setChecking(false);
        lastRejectedPathKey = pathKey || currentPath.join(',');
        if (currentPath.join(',') !== lastRejectedPathKey) {
          renderSelection();
          maybeCheck();
          scheduleIdleFind();
          return;
        }
        if (extraWord) addExtraWord(extraWord);
        renderSelection();
      }

      // A transport/server failure is not a rejected word. Keep the selected
      // path intact and never let it go through finishWrong(), which paints the
      // path as an ordinary negative answer. The caller retries while the
      // checking indicator is still visible.
      function finishRequestFailure(pathKey) {
        busy = false;
        setChecking(false);
        if (currentPath.join(',') !== pathKey) {
          renderSelection();
          maybeCheck();
          scheduleIdleFind();
          return;
        }
        renderSelection();
      }

      function ensureSolvedPill(wordRow) {
        var hintForm = wordRow.querySelector('.new-word-salad__hint-form');
        var mask = wordRow.querySelector('.new-word-salad__mask');
        var lengthEl = wordRow.querySelector('.new-word-salad__len');
        if (!hintForm) return mask;
        var pill = document.createElement('span');
        pill.className = 'new-word-salad__pill';
        if (mask) pill.appendChild(mask);
        if (lengthEl) pill.appendChild(lengthEl);
        hintForm.replaceWith(pill);
        return mask || pill.querySelector('.new-word-salad__mask');
      }

      function rowNumber(wordRow, name) {
        return parseInt(wordRow.getAttribute(name), 10) || 0;
      }

      function rowNormalized(wordRow) {
        return normalizeWord(
          wordRow.getAttribute('data-word-normalized') ||
          wordRow.getAttribute('data-preview-normalized') || ''
        );
      }

      // First letters known now, per row: opened by hints or, in an
      // alphabetical list, given away by the neighbours.
      function knownCounts(rows) {
        var words = rows.map(rowNormalized);
        var revealed = rows.map(function (wordRow, index) {
          return wordRow.classList.contains('is-solved')
            ? words[index].length
            : Math.min(words[index].length, rowNumber(wordRow, 'data-hint-reveal'));
        });
        return root.getAttribute('data-words-keep-order') === '1'
          ? revealed
          : knownLetterCounts(words, revealed);
      }

      // Same marks as mask_cells() on the server.
      function renderKnownRow(wordRow, known) {
        var word = rowNormalized(wordRow);
        var opened = rowNumber(wordRow, 'data-hint-reveal');
        var skipped = opened - rowNumber(wordRow, 'data-hint-count');
        wordRow.querySelectorAll('.new-word-salad__glyph').forEach(function (glyph, position) {
          var open = position < known;
          var free = open && (position < skipped || position >= opened);
          glyph.textContent = open ? word.charAt(position) : '⬜';
          glyph.classList.toggle('is-blank', !open);
          glyph.classList.toggle('is-known', free);
          if (open) glyph.removeAttribute('aria-hidden');
          else glyph.setAttribute('aria-hidden', 'true');
          if (free) glyph.setAttribute('data-tooltip', root.getAttribute('data-known-letter-tooltip') || '');
          else glyph.removeAttribute('data-tooltip');
        });
        if (known >= word.length) {
          ensureSolvedPill(wordRow);
          return;
        }
        var button = wordRow.querySelector('.new-word-salad__hint-btn');
        if (!button) return;
        var label = 'Узнать ' + (known + 1) + ' букву';
        button.setAttribute('data-tooltip', label);
        button.setAttribute('aria-label', label);
      }

      // A solved word or a hint can give letters of its neighbours away.
      function refreshKnownLetters() {
        var rows = wordRows();
        var known = knownCounts(rows);
        rows.forEach(function (wordRow, index) {
          if (!wordRow.classList.contains('is-solved')) renderKnownRow(wordRow, known[index]);
        });
      }

      // The caller redraws the letters with refreshKnownLetters().
      function setPreviewHint(wordRow, count, reveal) {
        var length = wordLength(wordRow);
        count = Math.max(0, Math.min(length, parseInt(count, 10) || 0));
        reveal = Math.max(count, Math.min(length, parseInt(reveal, 10) || 0));
        wordRow.setAttribute('data-hint-count', String(count));
        wordRow.setAttribute('data-hint-reveal', String(count ? reveal : 0));
        wordRow.classList.toggle('is-hinted', count > 0);
        if (wordRow.classList.contains('is-solved')) {
          var mask = ensureSolvedPill(wordRow);
          if (mask) renderMaskEl(mask, wordRow.getAttribute('data-preview-answer') || '');
          return;
        }
        var numberInput = wordRow.querySelector('input[name="hint_number"]');
        if (numberInput) numberInput.value = String(count + 1);
      }

      function collectPreviewState() {
        var hintCounts = {};
        var hintReveals = {};
        var solved = [];
        wordRows().forEach(function (wordRow) {
          var index = wordIndex(wordRow);
          var count = parseInt(wordRow.getAttribute('data-hint-count'), 10) || 0;
          if (index < 0) return;
          if (count > 0) {
            hintCounts[index] = count;
            hintReveals[index] = rowNumber(wordRow, 'data-hint-reveal');
          }
          if (wordRow.classList.contains('is-solved')) solved.push(index);
        });
        return {
          solved_indices: solved,
          hint_counts: hintCounts,
          hint_reveals: hintReveals,
          found_rare: rareWords.slice(),
          active: cells.filter(function (cell) { return cell.classList.contains('is-active'); }).map(cellIndex)
        };
      }

      function syncPreviewPoints() {
        if (!isPreview && !instantVerdict) return;
        var state = collectPreviewState();
        var hintTotal = Object.keys(state.hint_counts).reduce(function (total, index) {
          return total + (parseInt(state.hint_counts[index], 10) || 0);
        }, 0);
        var points = Math.max(0, state.solved_indices.length * wordPoints - hintTotal * hintPenalty - taskHintPenalty);
        var card = root.closest('.new-taskcard');
        var value = card && card.querySelector('.new-proportions-compact-points-pill .new-proportions-compact-stat__nums');
        if (value) value.textContent = String(points).replace('.', ',');
      }

      function savePreviewState() {
        if (!storageKey) return;
        try { localStorage.setItem(storageKey, JSON.stringify(collectPreviewState())); } catch (error) {}
      }

      function restorePreviewState() {
        if (!storageKey) return;
        var state = null;
        try { state = JSON.parse(localStorage.getItem(storageKey) || 'null'); } catch (error) {}
        if (!state || typeof state !== 'object') return;
        var solved = Array.isArray(state.solved_indices) ? state.solved_indices.map(Number) : [];
        var active = Array.isArray(state.active) ? state.active.map(Number) : null;
        var hintCounts = state.hint_counts && typeof state.hint_counts === 'object' ? state.hint_counts : {};
        var hintReveals = state.hint_reveals && typeof state.hint_reveals === 'object' ? state.hint_reveals : {};
        if (Array.isArray(state.found_rare)) {
          rareWords = state.found_rare.map(normalizeWord).filter(Boolean);
        }
        if (active) {
          cells.forEach(function (cell) {
            setCellActive(
              cell,
              cell.classList.contains('is-active') && active.indexOf(cellIndex(cell)) >= 0
            );
          });
        }
        wordRows().forEach(function (wordRow) {
          var index = wordIndex(wordRow);
          if (solved.indexOf(index) >= 0) wordRow.classList.add('is-solved');
          setPreviewHint(wordRow, hintCounts[index], hintReveals[index]);
        });
        refreshKnownLetters();
        renderRareWords();
        syncSolvedState();
        syncPreviewPoints();
      }

      // Prune the grid on the page the way the server will after a solve.
      function pruneGridLocally() {
        var grid = [];
        for (var index = 0; index < gridSide * gridSide; index += 1) {
          var cell = cellByIndex[index];
          grid.push(cell ? normalizeWord(cell.getAttribute('data-letter') || '') : '');
        }
        var active = cells.filter(function (cell) { return cell.classList.contains('is-active'); }).map(cellIndex);
        var keep = pruneActiveCells(grid, unsolvedAnswerWords(), active);
        active.forEach(function (index) {
          if (keep.indexOf(index) < 0) setCellActive(cellByIndex[index], false);
        });
      }

      function markPreviewSolved(wordRow) {
        var solvedWord = wordRow.getAttribute('data-preview-answer') || selectedWord();
        wordRow.classList.add('is-solved');
        setPreviewHint(wordRow, rowNumber(wordRow, 'data-hint-count'), rowNumber(wordRow, 'data-hint-reveal'));
        refreshKnownLetters();
        pruneGridLocally();
        savePreviewState();
        syncSolvedState();
        syncPreviewPoints();
        renderExtraWords();
        markLatestFound('answer', solvedWord, true);
        activeDragRoot = null;
        clearSelection();
        showAnswerToast(root, solvedWord, 'correct');
      }

      function checkPreview(path, pathKey, opts) {
        opts = opts || {};
        var selected = normalizeWord(selectedWord(path));
        var match = wordRows('.new-word-salad__word:not(.is-solved)').find(function (wordRow) {
          return wordRow.getAttribute('data-preview-normalized') === selected;
        });
        if (match) {
          markPreviewSolved(match);
          return;
        }
        if (opts.fromIdle && isConfiguredRare(selected) && addRareWord(selected)) {
          savePreviewState();
          showAnswerToast(root, selected, sideFindResult(selected));
          renderSelection();
          return;
        }
        if (opts.fromIdle) finishWrong(pathKey);
      }

      function unsolvedAnswerRow(word) {
        return wordRows('.new-word-salad__word:not(.is-solved)').find(function (wordRow) {
          return normalizeWord(wordRow.getAttribute('data-word-normalized') || '') === word;
        }) || null;
      }

      // A page loaded while its solves are still queued gets a server board
      // without them. Show them again, in queue order, so the player does not
      // trace a word the server is about to receive (a second send would be
      // a duplicate). Only this page's actor and mode: another one's paths
      // belong to another board.
      function restoreQueuedSolves() {
        if (!instantVerdict) return;
        var taskId = root.getAttribute('data-task-id') || '';
        var url = formSubmitUrl(form);
        var mode = global.InterovesPlayMode || '';
        var restored = false;
        saladQueue().entries(taskId).forEach(function (entry) {
          if (entry.url !== url || (entry.mode || '') !== mode) return;
          var path = null;
          (entry.fields || []).forEach(function (pair) {
            if (pair[0] !== 'path') return;
            try { path = JSON.parse(pair[1]); } catch (error) { path = null; }
          });
          if (!Array.isArray(path) || !path.length || !path.every(function (index) { return !!cellByIndex[index]; })) return;
          var word = normalizeWord(selectedWord(path));
          if (!word) return;
          if (entry.kind === 'rare') {
            if (isConfiguredRare(word)) addRareWord(word);
            return;
          }
          var wordRow = unsolvedAnswerRow(word);
          if (!wordRow) return;
          markInstantSolved(wordRow, path);
          restored = true;
        });
        if (!restored) return;
        syncSolvedState();
        syncPreviewPoints();
        renderExtraWords();
      }

      function unfoundRares(except) {
        return configuredRares.filter(function (word) {
          return word !== except && rareWords.indexOf(word) < 0;
        });
      }

      // A rare word: found here, the server confirms it later. The path stays
      // selected, as after a rare find from the server.
      // False when the queue could not keep the path (localStorage full or
      // refusing writes): it would never be sent, so the caller asks the
      // server instead of solving on the page.
      function queuePath(path, verdict, kind) {
        var body = new FormData(form);
        if (global.InterovesPageCsrf) global.InterovesPageCsrf.stampFormData(body);
        stampOfferShare(body, form);
        body.set('path', JSON.stringify(path));
        body.set('correct_only', '1');
        var eventId = global.InterovesClientEventId.create();
        body.set('client_event_id', eventId);
        body.set('client_verdict', verdict);
        var timing = saladTimerClaim();
        if (timing.sessionId) {
          body.set('timing_session_id', timing.sessionId);
          if (timing.unconfirmedMs > 0) body.set('timing_unconfirmed_ms', String(timing.unconfirmedMs));
        }
        var entry = {
          id: eventId,
          scope: root.getAttribute('data-task-id') || '',
          url: formSubmitUrl(form),
          mode: global.InterovesPlayMode || '',
          fields: global.InterovesOutbox.formFields(body),
          at: Date.now()
        };
        if (kind) entry.kind = kind;
        var queue = saladQueue();
        if (!queue.add(entry)) return false;
        return queue.entries().some(function (queued) { return queued.id === eventId; });
      }

      function findRareInstantly(path, word) {
        if (!queuePath(path, 'Partial', 'rare')) return false;
        cancelIdleFind();
        addRareWord(word);
        showAnswerToast(root, word, sideFindResult(word));
        renderSelection();
        flushSaladOutbox();
        return true;
      }

      // A found word holds its finished path for a moment (is-found) before
      // the board changes: solved right at the last letter, the path vanished
      // before it was even drawn there.
      var SALAD_FOUND_HOLD_MS = 450;
      var foundHold = false;

      // An answer word: solve it here, the server confirms it later.
      function solveInstantly(wordRow, path, word) {
        if (!queuePath(path, 'Ok')) return false;
        setSaladSyncing(root, true);

        var keepSelection = hasWordContinuation(word, unsolvedAnswerWords());
        cancelIdleFind();
        // A word that goes on into a longer answer keeps the press alive.
        if (!keepSelection) activeDragRoot = null;
        foundHold = true;
        root.classList.add('is-found');
        renderSelection();
        global.setTimeout(function () {
          foundHold = false;
          root.classList.remove('is-found');
          showInstantSolve(wordRow, path, word, keepSelection);
          // Sent after the hold, so the server's card cannot replace the
          // board in the middle of it; the queue already keeps the path.
          flushSaladOutbox();
          if (keepSelection) {
            maybeCheck();
            scheduleIdleFind();
          }
        }, SALAD_FOUND_HOLD_MS);
        return true;
      }

      function markInstantSolved(wordRow, path) {
        var written = selectedWord(path);
        wordRow.classList.add('is-solved');
        wordRow.classList.remove('is-hinted');
        var mask = ensureSolvedPill(wordRow);
        if (mask) renderMaskEl(mask, written);
        refreshKnownLetters();
        pruneGridLocally();
        return written;
      }

      function showInstantSolve(wordRow, path, word, keepSelection) {
        var written = markInstantSolved(wordRow, path);
        syncSolvedState();
        syncPreviewPoints();
        renderExtraWords();
        markLatestFound('answer', word, true);
        if (!keepSelection) {
          clearSelection();
        } else {
          renderSelection();
        }
        showAnswerToast(root, written, 'correct');
      }

      var SALAD_MAX_ATTEMPTS = 3;
      var SALAD_RETRY_DELAY_MS = 400;

      function submitPath(path, pathKey, attempt) {
        attempt = attempt || 1;
        if (!form || (busy && attempt === 1)) return;
        busy = true;
        setChecking(true);
        renderSelection();

        var body = new FormData(form);
        if (global.InterovesPageCsrf) global.InterovesPageCsrf.stampFormData(body);
        stampOfferShare(body, form);
        body.set('path', JSON.stringify(path));
        body.set('correct_only', '1');
        fetch(formSubmitUrl(form), {
          method: 'POST',
          headers: {
            'X-Requested-With': 'XMLHttpRequest',
            // The session is shared by tabs. Keep this submission bound to
            // the mode in which the page (and its gameplay context) loaded.
            'X-Interoves-Play-Mode': global.InterovesPlayMode || ''
          },
          body: body,
          credentials: 'same-origin'
        }).then(function (response) {
          return response.json().then(function (data) {
            // HTTP errors and explicit error payloads describe the request,
            // not the submitted word. They must not become "wrong" below.
            if (!response.ok || !data ||
                (data.status !== 'ok' && data.status !== 'duplicate')) {
              var responseError = new Error('word-salad-request-failed');
              responseError.retryable = true;
              responseError.responseStatus = response.status;
              throw responseError;
            }
            return data;
          });
        }).then(function (data) {
          // The backend is authoritative for game_start/game_complete. Forward
          // its payload before replacing the task HTML, including the final
          // answer response where both goals can arrive together.
          flushAnalyticsEvents(data);
          if (data && data.replay_available && typeof window.revealReplayControl === 'function') {
            window.revealReplayControl();
          }
          var solvedWord = selectedWord(path);
          if (data && data.status === 'duplicate') {
            finishWrong(pathKey);
            showAnswerToast(root, solvedWord, 'duplicate', duplicateKind(solvedWord));
            return;
          }
          if (data && data.status === 'ok' && data.word_salad_rare) {
            addRareWord(data.word_salad_rare);
            busy = false;
            setChecking(false);
            showAnswerToast(
              root,
              data.word_salad_rare,
              data.word_salad_near || isConfiguredNear(data.word_salad_rare) ? 'near' : 'rare'
            );
            if (currentPath.join(',') !== pathKey) {
              maybeCheck();
              scheduleIdleFind();
            } else {
              renderSelection();
            }
            return;
          }
          if (!data || data.status !== 'ok' || !data.word_salad_correct) {
            finishWrong(pathKey, data && data.word_salad_extra);
            return;
          }
          var taskId = root.getAttribute('data-task-id') || '';
          var hasTaskHtml = data.update_task_html_new && typeof window.applyNewUiTaskHtml === 'function';
          var keepSelection = hasWordContinuation(solvedWord, unsolvedAnswerWords());
          latestKind = 'answer';
          latestWord = normalizeWord(solvedWord);
          saveLatestFound();
          cancelIdleFind();
          activeDragRoot = null;
          if (hasTaskHtml) {
            pendingSelection = keepSelection
              ? { taskId: String(taskId), path: path.slice(), word: solvedWord }
              : null;
            pendingLatestAnimate = { taskId: String(taskId), word: latestWord };
            window.applyNewUiTaskHtml(data.update_task_html_new);
            showAnswerToast(
              document.querySelector('[data-word-salad-root][data-task-id="' + taskId + '"]'),
              solvedWord,
              'correct'
            );
          } else {
            window.location.reload();
          }
        }).catch(function () {
          if (attempt < SALAD_MAX_ATTEMPTS && currentPath.join(',') === pathKey) {
            // Keep busy/checking true: a transient failure is still being
            // checked and must never flash the red wrong-state feedback.
            setTimeout(function () {
              submitPath(path, pathKey, attempt + 1);
            }, SALAD_RETRY_DELAY_MS);
            return;
          }
          finishRequestFailure(pathKey);
        });
      }

      function maybeCheck(opts) {
        opts = opts || {};
        if (!currentPath.length || foundHold) return;
        var length = currentPath.length;
        var selected = normalizeWord(selectedWord());
        var matchesAnswerLength = unsolvedLengths().indexOf(length) >= 0;
        var isRareCandidate = isConfiguredRare(selected) && rareWords.indexOf(selected) < 0;
        // The page knows the rare words too: one that cannot go on into a
        // longer answer or rare word is found at once, the others after the
        // usual pause, without waiting for the server either way.
        var instantNow = instantVerdict && boardIsFresh(root);
        var rareNow = instantNow && isRareCandidate && (opts.fromIdle ||
          !hasWordContinuation(selected, unsolvedAnswerWords().concat(unfoundRares(selected))));
        if (matchesAnswerLength && !isRareCandidate) {
          // Required answers still submit as soon as the path length matches.
        } else if (rareNow) {
          // A rare word, checked on the page.
        } else if (opts.fromIdle && (isRareCandidate || length >= EXTRA_MIN_LENGTH)) {
          // Rares and extras wait for a short pause on the same path.
        } else {
          return;
        }
        var pathKey = currentPath.join(',');
        if (attemptedPaths[pathKey]) return;
        if (rareNow) {
          if (findRareInstantly(currentPath.slice(), selected)) {
            attemptedPaths[pathKey] = true;
            return;
          }
        }
        var instantRow = instantNow && matchesAnswerLength && !isRareCandidate
          ? unsolvedAnswerRow(selected) : null;
        if (instantRow) {
          if (solveInstantly(instantRow, currentPath.slice(), selected)) {
            attemptedPaths[pathKey] = true;
            return;
          }
        }
        if (busy) return;
        attemptedPaths[pathKey] = true;
        var path = currentPath.slice();
        if (isPreview) {
          checkPreview(path, pathKey, opts);
          return;
        }
        submitPath(path, pathKey);
      }

      cells.forEach(function (cell) {
        var index = cellIndex(cell);
        if (index >= 0) cellByIndex[index] = cell;
        cell.addEventListener('pointerdown', function (event) {
          if (event.isPrimary === false || event.button > 0 || foundHold) return;
          if (!isSelectable(cell)) return;
          event.preventDefault();
          lastSaladRoot = root;
          activeDragRoot = root;
          dragPoint = { x: event.clientX, y: event.clientY };
          dragPointerId = event.pointerId;
          // Keep receiving mouse releases even after leaving the grid/window.
          if (root.setPointerCapture) {
            try { root.setPointerCapture(event.pointerId); } catch (error) {}
          }
          var started = startWordSaladPress(currentPath, cellIndex(cell), isSelectableIndex, gridSide);
          applyPath(started.path, started.clearOnRelease);
        }, { passive: false });
      });

      function stopDrag() {
        var pointerId = dragPointerId;
        dragPoint = null;
        dragPointerId = null;
        if (activeDragRoot === root) activeDragRoot = null;
        if (pointerId !== null && root.hasPointerCapture && root.hasPointerCapture(pointerId)) {
          try { root.releasePointerCapture(pointerId); } catch (error) {}
        }
      }

      function movePointerSample(event) {
        if (!dragPoint || event.pointerId !== dragPointerId) return;
        var point = { x: event.clientX, y: event.clientY };
        var hits = [];
        cells.forEach(function (cell) {
          if (!isSelectable(cell)) return;
          var entry = dragCoreEntry(dragPoint, point, cell.getBoundingClientRect());
          if (entry !== null) hits.push({ cell: cell, entry: entry });
        });
        dragPoint = point;
        hits.sort(function (a, b) { return a.entry - b.entry; });
        hits.forEach(function (hit) {
          if (activeDragRoot === root && root.isConnected) appendCell(hit.cell);
        });
      }
      root.__moveWordSaladPointer = function (event) {
        if (event.pointerId !== dragPointerId) return;
        pointerSamples(event).forEach(function (sample) {
          if (activeDragRoot === root && root.isConnected) movePointerSample(sample);
        });
      };
      root.__ownsWordSaladPointer = function (event) {
        return event.pointerId === dragPointerId;
      };
      root.__appendWordSaladCell = appendCell;
      root.__finishWordSaladPath = function () {
        stopDrag();
        finishPress();
      };
      // Before the server's card replaces this one: keep the path being built.
      // A found word on hold is no longer being built: the hold clears it.
      root.__keepWordSaladSelection = function () {
        if (!currentPath.length || foundHold) return;
        pendingSelection = {
          taskId: String(root.getAttribute('data-task-id') || ''),
          path: currentPath.slice(),
          word: selectedWord()
        };
      };
      // A finger is on this board: a card swapped in now would detach it
      // mid-trace and the word would never be checked. A found word on hold
      // too: the swapped-in board took its path for a half-built word and kept
      // it selected after the solve (a phone's first live-state card often
      // lands right after the first word), and the toast went to a detached
      // board.
      root.__isTracingWordSalad = function () {
        return activeDragRoot === root || foundHold;
      };
      root.__cancelWordSaladPress = function () {
        stopDrag();
        clearSingleOnRelease = false;
        cancelIdleFind();
      };
      root.__clearWordSaladSelection = function () {
        var hadSelection = currentPath.length > 0 || !!clearSingleOnRelease;
        if (activeDragRoot === root) {
          clearSingleOnRelease = false;
          activeDragRoot = null;
        }
        if (!hadSelection) return false;
        clearSelection();
        return true;
      };
      root.__revealWordSaladHint = function (button) {
        var wordRow = button.closest('.new-word-salad__word');
        if (!wordRow || wordRow.classList.contains('is-solved')) return;
        var rows = wordRows();
        var known = knownCounts(rows)[rows.indexOf(wordRow)];
        setPreviewHint(wordRow, rowNumber(wordRow, 'data-hint-count') + 1, known + 1);
        refreshKnownLetters();
        savePreviewState();
        syncPreviewPoints();
      };

      if (resetBtn) resetBtn.addEventListener('click', clearSelection);
      if (spentToggle) spentToggle.addEventListener('click', function () { setSpentShown(!spentShown()); });
      orientationButtons.forEach(function (button) {
        button.addEventListener('click', function () {
          applyOrientation(button.getAttribute('data-word-salad-transform'));
        });
      });
      if (!isPreview) {
        rareWords = readRarePills();
        extraWords = readExtraPills();
      }
      cells.forEach(renderCell);
      syncSpentToggle();
      if (isPreview) restorePreviewState();
      if (instantVerdict && saladQueue().size(root.getAttribute('data-task-id') || '')) setSaladSyncing(root, true);
      restoreOrientation();
      renderOrientation();
      restoreExtraWords();
      restoreQueuedSolves();
      restorePendingSelection();
      restoreLatestFound();
      if (window.ResizeObserver && gridEl) {
        var resizeObserver = new ResizeObserver(renderGridOverlays);
        resizeObserver.observe(gridEl);
      }
      syncSolvedState();
      renderSelection();
      var animateLatest = false;
      var taskId = root.getAttribute('data-task-id') || '';
      if (pendingLatestAnimate && String(pendingLatestAnimate.taskId) === String(taskId)) {
        animateLatest = normalizeWord(pendingLatestAnimate.word) === latestWord;
        pendingLatestAnimate = null;
      }
      applyLatestHighlight(animateLatest);
    });
  }

  function bindDocumentListeners(doc) {
    doc.addEventListener('pointermove', function (event) {
      if (!activeDragRoot) return;
      if (!activeDragRoot.__ownsWordSaladPointer(event)) return;
      if (event.pointerType === 'mouse' && !(event.buttons & 1)) {
        activeDragRoot.__cancelWordSaladPress();
        return;
      }
      if (event.cancelable) event.preventDefault();
      activeDragRoot.__moveWordSaladPointer(event);
    }, { capture: true, passive: false });

    doc.addEventListener('touchmove', function (event) {
      if (!activeDragRoot) return;
      if (event.cancelable) event.preventDefault();
    }, { capture: true, passive: false });

    doc.addEventListener('pointerup', function (event) {
      var root = activeDragRoot;
      if (root && !root.__ownsWordSaladPointer(event)) return;
      if (root) root.__moveWordSaladPointer(event);
      activeDragRoot = null;
      if (root && root.isConnected && typeof root.__finishWordSaladPath === 'function') {
        root.__finishWordSaladPath();
      }
    }, true);

    function cancelPointer(event) {
      if (activeDragRoot && !activeDragRoot.__ownsWordSaladPointer(event)) return;
      if (activeDragRoot && typeof activeDragRoot.__cancelWordSaladPress === 'function') {
        activeDragRoot.__cancelWordSaladPress();
      }
      activeDragRoot = null;
    }
    doc.addEventListener('pointercancel', cancelPointer, true);
    doc.addEventListener('lostpointercapture', cancelPointer, true);
    function cancelActiveDrag() {
      if (activeDragRoot) activeDragRoot.__cancelWordSaladPress();
    }
    if (doc.defaultView) doc.defaultView.addEventListener('blur', cancelActiveDrag);
    doc.addEventListener('visibilitychange', function () {
      if (doc.hidden) cancelActiveDrag();
    });

    doc.addEventListener('click', function (event) {
      var button = event.target && event.target.closest
        ? event.target.closest('.support-preview-readonly .new-word-salad__hint-btn')
        : null;
      if (!button) return;
      event.preventDefault();
      var root = button.closest('[data-word-salad-root]');
      if (root && typeof root.__revealWordSaladHint === 'function') root.__revealWordSaladHint(button);
    }, true);

    doc.addEventListener('keydown', function (event) {
      if (!shouldHandleWordSaladClearKey(event, doc)) return;
      var root = (activeDragRoot && activeDragRoot.isConnected) ? activeDragRoot : null;
      if (!root && lastSaladRoot && lastSaladRoot.isConnected) root = lastSaladRoot;
      if (!root) {
        var roots = doc.querySelectorAll('[data-word-salad-root]');
        if (roots.length === 1) root = roots[0];
      }
      if (!root || typeof root.__clearWordSaladSelection !== 'function') return;
      if (root.__clearWordSaladSelection()) event.preventDefault();
    }, true);
  }

  global.WordSaladPath = {
    pointerSamples: pointerSamples,
    dragCoreEntry: dragCoreEntry,
    cellsAreAdjacent: cellsAreAdjacent,
    neighborPairs: neighborPairs,
    nextPath: nextWordSaladPath,
    pathContainsInactiveCell: pathContainsInactiveCell,
    startPress: startWordSaladPress,
    movePress: moveWordSaladPress,
    endPress: endWordSaladPress,
    shouldHandleClearKey: shouldHandleWordSaladClearKey,
    rememberExtra: rememberExtraWord,
    mergeFoundWords: mergeFoundWords,
    extrasForDisplay: extrasForDisplay,
    promoteConfiguredRares: promoteConfiguredRares,
    shouldCommitExtra: shouldCommitExtraWord,
    keepSelectionAfterFind: keepSelectionAfterFind,
    identityOrientation: identityOrientation,
    transformOrientation: transformOrientation,
    isValidOrientation: isValidOrientation,
    hasWordContinuation: hasWordContinuation,
    pruneActiveCells: pruneActiveCells,
    knownLetterCounts: knownLetterCounts,
    offerShareFromPath: offerShareFromPath,
    stampOfferShare: stampOfferShare,
    feedbackForResult: feedbackForResult,
    boardIsFresh: boardIsFresh,
    queuedSaladVerdict: queuedSaladVerdict,
    queuedSaladClaimMs: queuedSaladClaimMs,
    isHistoryNavigation: isHistoryNavigation,
    INSTANT_BOARD_MAX_AGE_MS: INSTANT_BOARD_MAX_AGE_MS,
    flushAnalyticsEvents: flushAnalyticsEvents,
    EXTRA_MIN_LENGTH: EXTRA_MIN_LENGTH,
    EXTRA_COMMIT_DELAY_MS: EXTRA_COMMIT_DELAY_MS
  };
  global.initWordSalad = initWordSalad;
  if (global.document) {
    bindDocumentListeners(global.document);
    if (isHistoryNavigation(global)) markHistoryCopies(global.document);
    global.addEventListener('pageshow', function (event) {
      if (event.persisted) markHistoryCopies(global.document);
    });
    initWordSalad(global.document);
    // Paths left by an earlier page (closed before the server answered).
    global.setTimeout(flushSaladOutbox, 500);
    global.addEventListener('online', flushSaladOutbox);
  }
})(typeof window !== 'undefined' ? window : globalThis);
