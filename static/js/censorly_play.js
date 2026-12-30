(function () {
  'use strict';

  // Same rules as static/js/censorly_guess_feedback.js, for a page that got an
  // older copy of it.
  var fallbackGuessFeedback = {
    feedback: function (data, submittedWord) {
      var word = (data && data.guess_word) || submittedWord || '';
      if (data && data.status === 'duplicate') return 'Слово «' + word + '» уже вводили';
      if (data && (data.status === 'already_open' || data.status === 'initially_open')) {
        return 'Слово «' + word + '» уже открыто';
      }
      return (data && data.error) || 'Не удалось отправить';
    },
    restoreValue: function (status, currentValue, submittedValue) {
      if (status !== 'invalid' && status !== 'error') return null;
      if (String(currentValue || '') !== '') return null;
      return submittedValue || null;
    },
    shouldCloseKeyboard: function (hasRevealToShow, currentValue) {
      return !!hasRevealToShow && String(currentValue || '') === '';
    },
  };
  var loadedGuessFeedback = window.CensorlyGuessFeedback;
  var guessFeedbackHelper = loadedGuessFeedback && loadedGuessFeedback.restoreValue
    ? loadedGuessFeedback
    : fallbackGuessFeedback;
  // A guess or hint that hangs on a bad mobile network must not block the
  // field forever: every Enter is ignored while a move is in flight.
  var MOVE_TIMEOUT_MS = 15000;

  function csrfToken() {
    var input = document.querySelector('#censorly-form input[name=csrfmiddlewaretoken]');
    if (input && input.value) return input.value;
    try {
      var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
      return m ? decodeURIComponent(m[1]) : '';
    } catch (err) {
      return '';
    }
  }

  function contextToken(root) {
    return (root && root.getAttribute('data-context-token')) || '';
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function headingClass(tok) {
    return tok && tok.in_heading ? ' is-heading' : '';
  }

  function letterWord(count) {
    var value = Math.abs(Number(count)) || 0;
    var lastTwo = value % 100;
    var last = value % 10;
    if (lastTwo >= 11 && lastTwo <= 14) return 'букв';
    if (last === 1) return 'буква';
    if (last >= 2 && last <= 4) return 'буквы';
    return 'букв';
  }

  function lettersLabel(count) {
    return count + ' ' + letterWord(count);
  }

  var DISPLAY_PREFERENCES_KEY = 'interoves:censorly:display-preferences:v1';

  function readDisplayPreferences() {
    try {
      var raw = window.localStorage.getItem(DISPLAY_PREFERENCES_KEY);
      var data = raw ? JSON.parse(raw) : {};
      return data && typeof data === 'object' ? data : {};
    } catch (err) {
      return {};
    }
  }

  function saveDisplayPreferences(preferences) {
    try {
      (window.interovesSharedPrefs || window.localStorage).setItem(DISPLAY_PREFERENCES_KEY, JSON.stringify(preferences));
    } catch (err) {}
  }

  function syncScrollSettings(root, menu, mode) {
    var valid = ['first', 'nearest', 'next', 'off'];
    mode = valid.indexOf(mode) >= 0 ? mode : 'first';
    root.setAttribute('data-submit-scroll-mode', mode);
    if (menu) menu.querySelectorAll('[data-scroll-option]').forEach(function (option) {
      var selected = option.getAttribute('data-scroll-option') === mode;
      option.classList.toggle('is-selected', selected);
      option.setAttribute('aria-checked', selected ? 'true' : 'false');
      option.tabIndex = selected ? 0 : -1;
    });
    return mode;
  }

  // Visit nodes matching selector in root, or only inside the given scope nodes.
  function forEachMatching(root, scopes, selector, fn) {
    if (!scopes) {
      root.querySelectorAll(selector).forEach(fn);
      return;
    }
    scopes.forEach(function (scope) {
      if (scope.nodeType !== 1) return;
      if (scope.matches(selector)) fn(scope);
      scope.querySelectorAll(selector).forEach(fn);
    });
  }

  function updateMaskAccessibility(root, showEndings, scopes) {
    if (!root) return;
    forEachMatching(root, scopes, '.censorly-tok--mask', function (mask) {
      var lengthLabel = lettersLabel(mask.dataset.len || 0);
      var ending = showEndings ? (mask.dataset.ending || '') : '';
      var endingLabel = ending ? ', окончание «' + ending + '»' : '';
      var lockLabel = mask.dataset.lockLabel || 'скрытое слово';
      var openedLabel = mask.dataset.opened ? ', начинается на «' + mask.dataset.opened + '»' : '';
      mask.setAttribute('aria-label', lockLabel + ', ' + lengthLabel + openedLabel + endingLabel);
    });
  }

  function renderToken(tok, overrides) {
    overrides = overrides || {};
    var kind = tok.kind || 'content';
    if (kind === 'heading_break') {
      return el('span', 'censorly-tok censorly-tok--heading-break');
    }
    if (kind === 'heading') {
      // Legacy whole-heading token from pre-refresh puzzles.
      var heading = el('span', 'censorly-tok censorly-tok--heading');
      heading.textContent = tok.text || '';
      return heading;
    }
    if (kind === 'space' || kind === 'punct' || kind === 'stop') {
      var open = el('span', 'censorly-tok censorly-tok--' + kind + headingClass(tok));
      open.textContent = tok.text || '';
      return open;
    }
    if (tok.revealed) {
      var revealedClass = 'censorly-tok censorly-tok--revealed censorly-tok--reportable' + headingClass(tok);
      if (tok.guessed) revealedClass += ' censorly-tok--guessed';
      if (tok.hinted) revealedClass += ' censorly-tok--hinted';
      if (tok.title_lemma) revealedClass += ' censorly-tok--title-lock';
      else if (tok.title_related) revealedClass += ' censorly-tok--related-lock';
      var revealed = el('span', revealedClass);
      revealed.dataset.id = String(tok.id);
      revealed.dataset.surface = tok.text || '';
      if (tok.opened_by_guess) revealed.dataset.openedByGuess = tok.opened_by_guess;
      if (tok.open_at_start) revealed.dataset.openAtStart = '1';
      revealed.setAttribute('role', 'button');
      revealed.setAttribute('tabindex', '0');
      revealed.setAttribute('aria-label', 'Пожаловаться на слово «' + (tok.text || '') + '»');
      if (tok.lemma) revealed.dataset.lemma = tok.lemma;
      if (tok.title_lemma || tok.title_related) {
        revealed.dataset.titleLemma = '1';
        var revealedLockTip = tok.title_lemma
          ? 'Слово из названия статьи'
          : 'Слово, близкое к слову из названия статьи';
        revealed.appendChild(el(
          'i', 'ph ph-lock-simple censorly-tok__lock' +
            (tok.title_lemma ? ' censorly-tok__lock--strong' : ' censorly-tok__lock--weak')
        ));
      }
      revealed.appendChild(document.createTextNode(tok.text || ''));
      return revealed;
    }
    // Mask. Default is redactle block glyphs (██████). Class censorly--bars
    // on #censorly-root keeps the older sized rectangle.
    var mask = el('span', 'censorly-tok censorly-tok--mask' + headingClass(tok));
    // A hidden index (ₖ, ⁿ) is drawn as small and as low or high as the index.
    if (tok.script === 'sub' || tok.script === 'sup') mask.classList.add('censorly-tok--' + tok.script);
    mask.dataset.id = String(tok.id);
    if (tok.lemma) mask.dataset.lemma = tok.lemma;
    var ending = tok.ending || '';
    var totalLen = tok.length || 0;
    var ch = Math.max(totalLen, 1);
    mask.dataset.ch = String(ch);
    mask.dataset.len = String(totalLen);
    var lengthLabel = lettersLabel(totalLen);
    mask.setAttribute('data-tooltip', lengthLabel);
    if (ending) mask.dataset.ending = ending;
    if (ending) {
      mask.classList.add('censorly-tok--mask-ending');
      mask.setAttribute(
        'aria-label',
        'скрытое слово, ' + lengthLabel + ', окончание «' + ending + '»'
      );
    } else {
      mask.setAttribute('aria-label', 'скрытое слово, ' + lengthLabel);
    }
    if (tok.no_hint) mask.dataset.noHint = '1';
    if (overrides.lenForced != null) {
      mask.dataset.lenForced = overrides.lenForced ? '1' : '0';
    }
    if (tok.title_lemma || tok.title_related) {
      mask.dataset.titleLemma = '1';
      var lockTip = tok.title_lemma
        ? 'Слово из названия статьи'
        : 'Слово, близкое к слову из названия статьи';
      mask.dataset.lockLabel = lockTip;
      mask.setAttribute('data-tooltip', lockTip + ', ' + lengthLabel);
      mask.setAttribute('tabindex', '0');
      mask.setAttribute('aria-label', lockTip + ', ' + lengthLabel);
      mask.classList.add(tok.title_lemma ? 'censorly-tok--title-lock' : 'censorly-tok--related-lock');
    }
    var root = document.getElementById('censorly-root');
    if (root && root.classList.contains('censorly--bars')) {
      mask.style.setProperty('--ch', String(ch));
      var stem = el('span', 'censorly-tok__stem');
      stem.setAttribute('aria-hidden', 'true');
      stem.dataset.len = String(totalLen);
      if (tok.title_lemma || tok.title_related) {
        stem.appendChild(el(
          'i', 'ph ph-lock-simple censorly-tok__lock' +
            (tok.title_lemma ? ' censorly-tok__lock--strong' : ' censorly-tok__lock--weak')
        ));
      }
      if (ending) stem.appendChild(el('span', 'censorly-tok__ending', ending));
      mask.appendChild(stem);
      return mask;
    }
    mask.classList.add('censorly-tok--glyphs');
    if (tok.title_lemma || tok.title_related) {
      mask.appendChild(el(
        'i', 'ph ph-lock-simple censorly-tok__lock' +
          (tok.title_lemma ? ' censorly-tok__lock--strong' : ' censorly-tok__lock--weak')
      ));
    }
    var blocks = el('span', 'censorly-tok__blocks');
    blocks.dataset.len = String(totalLen);
    // Title letters opened by a hint, over the first glyphs.
    var opened = tok.opened_letters || '';
    var headLen = Array.from(opened).length;
    if (headLen) {
      mask.classList.add('censorly-tok--opened');
      mask.dataset.opened = opened;
      blocks.style.setProperty('--opened-letters', String(headLen));
      var head = el('span', 'censorly-tok__head', '\u2588'.repeat(headLen));
      head.appendChild(el('span', 'censorly-tok__opened', opened));
      blocks.appendChild(head);
    }
    // The ending overlays the last glyphs. Anchor it to those glyphs so it
    // stays at the word's end when a long mask wraps onto several lines.
    // Without an ending the unbreakable tail is still the last glyph, so a
    // forced wrap splits the mask and never strands the punctuation after it.
    var tailLen = Math.min(ending ? Array.from(ending).length : 1, ch);
    // Only the glyphs before the tail may wrap (see censorly.css).
    if (ch > tailLen + headLen) blocks.appendChild(el('span', 'censorly-tok__wrap', '\u2588'.repeat(ch - tailLen - headLen)));
    if (tailLen) {
      var tail = el('span', 'censorly-tok__tail', '\u2588'.repeat(tailLen));
      if (ending) tail.appendChild(el('span', 'censorly-tok__ending', ending));
      blocks.appendChild(tail);
    }
    mask.appendChild(blocks);
    return mask;
  }

  function syncEndingsToggle(root, button, on) {
    if (!root || !button) return;
    root.classList.toggle('censorly--show-endings', on);
    button.setAttribute('aria-pressed', on ? 'true' : 'false');
    var label = on ? 'Скрыть окончания' : 'Показать окончания';
    button.setAttribute('aria-label', label);
    button.setAttribute('data-tooltip', label);
    updateMaskAccessibility(root, on);
  }

  function syncLengthsToggle(root, button, on) {
    if (!root || !button) return;
    root.classList.toggle('censorly--show-lengths', on);
    button.setAttribute('aria-pressed', on ? 'true' : 'false');
    var label = on ? 'Скрыть длины слов' : 'Показать длины слов';
    button.setAttribute('aria-label', label);
    button.setAttribute('data-tooltip', label);
  }

  function collectLenForced(root, scopes) {
    var map = {};
    forEachMatching(root, scopes, '.censorly-tok--mask[data-len-forced]', function (node) {
      map[node.dataset.id] = node.dataset.lenForced;
    });
    return map;
  }

  function isNewlineSpace(tok) {
    return !!(tok && tok.kind === 'space' && /\n/.test(tok.text || ''));
  }

  function isCompactArticleBreak(tok) {
    return !!(tok && tok.kind === 'space' && /\u2028/.test(tok.text || ''));
  }

  function isHeadingEdge(tok) {
    return !!(tok && (tok.kind === 'heading_break' || tok.kind === 'heading'));
  }

  function isInQuote(tok) {
    return !!(tok && tok.in_quote);
  }

  function isBlock(tok) {
    return !!(tok && tok.kind === 'block');
  }

  function headingLevel(tok) {
    var n = parseInt(tok && tok.heading_level, 10);
    if (n >= 2 && n <= 6) return n;
    return 2;
  }

  function appendToken(container, tok, lenForced, extraClass) {
    var forced = lenForced[String(tok.id)];
    var node = renderToken(tok, {
      lenForced: forced === '1' ? true : (forced === '0' ? false : null),
    });
    if (extraClass) extraClass.split(/\s+/).forEach(function (name) {
      if (name) node.classList.add(name);
    });
    container.appendChild(node);
  }

  function isWordDisplayToken(tok) {
    // Structural tokens are revealed too; punctuation must reach its attachment handler.
    return !!tok && (tok.kind === 'content' || tok.kind === 'stop' || tok.kind === 'symbol');
  }

  function punctuationAttachments(tok, hasPreviousWord, hasNextWord) {
    var text = String((tok && (tok.text || tok.surface)) || '');
    return window.CensorlyPunctuation.attachments(text, hasPreviousWord, hasNextWord);
  }

  function punctuationContainer(container, tok) {
    // A patched run renders into a DocumentFragment, which has no classList.
    if (tok.revealed || (container.classList && container.classList.contains('censorly-tok-group'))) {
      return container;
    }
    // Desktop masks are inline-blocks; word joiners alone do not bind them
    // to adjacent punctuation. Keep only masked words in a nowrap group.
    var group = el('span', 'censorly-tok-group');
    container.appendChild(group);
    return group;
  }

  function appendWordWithPunctuation(container, tokens, index, lenForced) {
    if (tokens[index + 1] && tokens[index + 1].kind === 'punct') {
      container = punctuationContainer(container, tokens[index]);
    }
    appendToken(container, tokens[index], lenForced);
    var next = index + 1;
    while (next < tokens.length && tokens[next].kind === 'punct') {
      var attachments = punctuationAttachments(
        tokens[next], true, isWordDisplayToken(tokens[next + 1])
      );
      if (!attachments.before) break;
      var classes = [];
      if (attachments.before) classes.push('censorly-tok--no-break-before');
      if (attachments.after) classes.push('censorly-tok--no-break-after');
      appendToken(container, tokens[next], lenForced, classes.join(' '));
      next += 1;
    }
    return next;
  }

  function appendOpeningPunctuationWithWord(container, tokens, index, lenForced) {
    var start = index;
    var next = index;
    while (next < tokens.length && tokens[next].kind === 'punct') next += 1;
    if (!isWordDisplayToken(tokens[next])) return index;
    var attachmentsByToken = [];
    var hasAfterAttachment = false;
    for (var cursor = index; cursor < next; cursor += 1) {
      var attachments = punctuationAttachments(tokens[cursor], isWordDisplayToken(tokens[index - 1]), true);
      attachmentsByToken.push(attachments);
      hasAfterAttachment = hasAfterAttachment || attachments.after;
    }
    if (!hasAfterAttachment) return index;
    container = punctuationContainer(container, tokens[next]);
    while (index < next) {
      var tokenAttachments = attachmentsByToken[index - start];
      var classes = [];
      if (tokenAttachments.before) classes.push('censorly-tok--no-break-before');
      if (tokenAttachments.after) classes.push('censorly-tok--no-break-after');
      appendToken(container, tokens[index], lenForced, classes.join(' '));
      index += 1;
    }
    return appendWordWithPunctuation(container, tokens, next, lenForced);
  }

  function isWordHyphen(tokens, index) {
    var tok = tokens[index];
    return !!tok && tok.kind === 'punct' && /^[-‐‑–—]$/.test(tok.text || '') &&
      isWordDisplayToken(tokens[index - 1]) && isWordDisplayToken(tokens[index + 1]);
  }

  // A compound like «северо-западная» is one tight run; as a single nowrap
  // group its masks can be wider than a phone screen. Allow a break after
  // the hyphen, as in plain text, by grouping each part separately.
  function appendTightRun(container, tokens, start, end, lenForced) {
    for (var cut = start + 1; cut < end - 1; cut += 1) {
      if (isWordHyphen(tokens, cut)) {
        appendTightRunPart(container, tokens, start, cut + 1, lenForced);
        start = cut + 1;
      }
    }
    appendTightRunPart(container, tokens, start, end, lenForced);
  }

  function appendTightRunPart(container, tokens, start, end, lenForced) {
    var run = tokens.slice(start, end);
    var target = container;
    if (run.length > 1) {
      target = el('span', 'censorly-tok-group');
      container.appendChild(target);
    }
    var index = 0;
    while (index < run.length) {
      var tok = run[index];
      if (isWordDisplayToken(tok)) {
        index = appendWordWithPunctuation(target, run, index, lenForced);
        continue;
      }
      if (tok.kind === 'punct') {
        var nextIndex = appendOpeningPunctuationWithWord(target, run, index, lenForced);
        if (nextIndex !== index) {
          index = nextIndex;
          continue;
        }
      }
      appendToken(target, tok, lenForced);
      index += 1;
    }
  }

  function tightRunEnd(tokens, start) {
    var end = start;
    while (
      end < tokens.length &&
      tokens[end].kind !== 'space' &&
      !isHeadingEdge(tokens[end]) &&
      !isBlock(tokens[end]) &&
      isInQuote(tokens[end]) === isInQuote(tokens[start])
    ) end += 1;
    return end;
  }

  // Render the heading that starts at list[start]. Returns the heading block
  // (null for an empty heading) and the index right after the heading.
  function renderHeadingAt(list, start, lenForced) {
    var tok = list[start];
    var level = headingLevel(tok);
    var inner = [];
    var i = start + 1;
    if (tok.kind === 'heading') {
      inner.push(tok);
    } else {
      while (i < list.length && list[i].kind !== 'heading_break') {
        var part = list[i];
        if (part.heading_level) level = headingLevel(part);
        if (!isNewlineSpace(part)) inner.push(part);
        i += 1;
      }
      if (i < list.length && list[i].kind === 'heading_break') i += 1;
    }
    if (!inner.length) return { block: null, next: i };
    var block = el('span', 'censorly-heading censorly-heading--' + level);
    var partIndex = 0;
    while (partIndex < inner.length) {
      var innerPart = inner[partIndex];
      if (innerPart.kind === 'heading') {
        block.appendChild(document.createTextNode(innerPart.text || ''));
        partIndex += 1;
        continue;
      }
      if (innerPart.kind === 'space') {
        appendToken(block, innerPart, lenForced);
        partIndex += 1;
        continue;
      }
      var partEnd = tightRunEnd(inner, partIndex);
      appendTightRun(block, inner, partIndex, partEnd, lenForced);
      partIndex = partEnd;
    }
    return { block: block, next: i };
  }

  // Nodes appended to container after `last` (null: from the first child).
  function nodesAfter(container, last) {
    var nodes = [];
    for (var node = last ? last.nextSibling : container.firstChild; node; node = node.nextSibling) {
      nodes.push(node);
    }
    return nodes;
  }

  // Renders the whole article and remembers which DOM nodes every tight run
  // and heading produced, so patchTokens can later redraw just those units.
  function renderTokens(container, tokens, lenForced) {
    lenForced = lenForced || {};
    container.textContent = '';
    var list = tokens || [];
    var units = [];
    // Every token maps to its unit, or -1 when it is drawn outside any unit
    // (spaces between runs, paragraph breaks).
    var unitById = {};
    list.forEach(function (token) { unitById[String(token.id)] = -1; });
    function addUnit(kind, start, end, nodes) {
      for (var k = start; k < end; k += 1) unitById[String(list[k].id)] = units.length;
      units.push({ kind: kind, start: start, end: end, nodes: nodes });
    }
    var started = false;
    var prevWasPara = false;
    // Quotations, tables, collapsed blocks and listings nest: the innermost
    // open one receives the tokens. Blocks left open by truncation just end.
    var stack = [{ kind: 'root', node: container }];
    var quoted = false;
    function openBlock(kind, node, parent) {
      (parent || stack[stack.length - 1].node).appendChild(node);
      stack.push({ kind: kind, node: node });
    }
    function blockIndex(kind) {
      for (var s = stack.length - 1; s > 0; s -= 1) {
        if (stack[s].kind === kind) return s;
      }
      return -1;
    }
    // Close the blocks opened inside the nearest `kind`; with `inclusive`,
    // that block too.
    function closeInside(kind, inclusive) {
      var index = blockIndex(kind);
      if (index > 0) stack.length = inclusive ? index : index + 1;
      return index > 0 ? stack[index] || null : null;
    }
    function openCell(tok, tagName, className) {
      var table = closeInside('table', false);
      if (!table) return;
      if (!table.row) {
        table.row = el('tr');
        table.node.appendChild(table.row);
      }
      var cell = el(tagName, className);
      if (tok.colspan) cell.colSpan = tok.colspan;
      if (tok.rowspan) cell.rowSpan = tok.rowspan;
      openBlock('cell', cell, table.row);
    }
    function renderBlock(tok) {
      var block = tok.block;
      if (block === 'table_start') {
        var wrap = el('div', 'censorly-table-wrap');
        stack[stack.length - 1].node.appendChild(wrap);
        openBlock('table', el('table', 'censorly-table'), wrap);
      } else if (block === 'caption') {
        var captionTable = closeInside('table', false);
        if (captionTable) openBlock('cell', el('caption', 'censorly-table__caption'), captionTable.node);
      } else if (block === 'row') {
        var rowTable = closeInside('table', false);
        if (rowTable) {
          rowTable.row = el('tr');
          rowTable.node.appendChild(rowTable.row);
        }
      } else if (block === 'cell' || block === 'header_cell') {
        var header = block === 'header_cell';
        openCell(tok, header ? 'th' : 'td', 'censorly-table__cell' + (header ? ' censorly-table__cell--header' : ''));
      } else if (block === 'table_end') {
        closeInside('table', true);
      } else if (block === 'details_start') {
        var details = el('details', 'censorly-details');
        if (tok.open) details.open = true;
        openBlock('details', details);
        openBlock('summary', el('summary', 'censorly-details__summary'));
      } else if (block === 'summary_end') {
        var owner = closeInside('details', false);
        if (owner) {
          var summary = owner.node.querySelector('summary');
          if (summary && !summary.textContent.trim()) summary.textContent = 'Подробнее';
          openBlock('details-body', el('div', 'censorly-details__body'));
        }
      } else if (block === 'details_end') {
        closeInside('details', true);
      } else if (block === 'code_start') {
        openBlock('code', el('pre', 'censorly-code'));
      } else if (block === 'code_end') {
        closeInside('code', true);
      } else if (block === 'display_start') {
        openBlock('display', el('div', 'censorly-display'));
      } else if (block === 'display_end') {
        closeInside('display', true);
      }
    }
    var i = 0;
    while (i < list.length) {
      var tok = list[i];
      if (isInQuote(tok) !== quoted) {
        quoted = isInQuote(tok);
        if (quoted) openBlock('quote', el('blockquote', 'censorly-quote'));
        else closeInside('quote', true);
        prevWasPara = false;
      }
      if (isBlock(tok)) {
        renderBlock(tok);
        // A block's own margins replace paragraph gaps at its edges.
        started = false;
        prevWasPara = false;
        i += 1;
        continue;
      }
      var target = stack[stack.length - 1].node;
      if (stack[stack.length - 1].kind === 'code' && tok.kind === 'space') {
        // A listing keeps its line breaks and indentation as text.
        target.appendChild(document.createTextNode(String(tok.text || '').replace(/[\u2028\n]/g, '\n')));
        i += 1;
        continue;
      }
      if (isCompactArticleBreak(tok)) {
        var compactBreakText = tok.text || '';
        var compactBreakIndex = compactBreakText.indexOf('\u2028');
        var compactPrefix = compactBreakText.slice(0, compactBreakIndex);
        var compactIndent = compactBreakText.slice(compactBreakIndex + 1);
        if (compactPrefix) target.appendChild(document.createTextNode(compactPrefix));
        target.appendChild(el('span', 'censorly-tok censorly-tok--compact-break'));
        if (compactIndent) target.appendChild(document.createTextNode(compactIndent));
        i += 1;
        continue;
      }
      if (isNewlineSpace(tok)) {
        var prev = list[i - 1];
        // A newline after a heading would stack on its margin. One before a
        // heading stays: that is the paragraph gap, and the heading margin adds.
        // A quotation's or block's own margins replace the gaps on both of its
        // sides.
        var quoteEdge = !isInQuote(tok) && (isInQuote(prev) || isInQuote(list[i + 1]));
        if (!started || isHeadingEdge(prev) || prevWasPara || quoteEdge || isBlock(list[i + 1])) {
          i += 1;
          continue;
        }
        prevWasPara = true;
        target.appendChild(el('span', 'censorly-tok censorly-tok--para'));
        i += 1;
        continue;
      }
      if (tok.kind === 'heading_break' || tok.kind === 'heading') {
        var heading = renderHeadingAt(list, i, lenForced);
        if (heading.block) {
          target.appendChild(heading.block);
          addUnit('heading', i, heading.next, [heading.block]);
          started = true;
          prevWasPara = false;
        }
        i = heading.next;
        continue;
      }
      prevWasPara = false;
      if (tok.kind !== 'space') started = true;
      if (tok.kind === 'space') {
        appendToken(target, tok, lenForced);
        i += 1;
        continue;
      }
      var runEnd = tightRunEnd(list, i);
      var last = target.lastChild;
      appendTightRun(target, list, i, runEnd, lenForced);
      addUnit('run', i, runEnd, nodesAfter(target, last));
      i = runEnd;
    }
    container._censorlyRender = { units: units, unitById: unitById, length: list.length };
  }

  // Redraw only the runs and headings that contain the changed tokens.
  // Returns the new top-level nodes, or null when the container has to be
  // rendered in full (no index yet, a different article shape, or a change
  // to a token that lives outside any unit).
  function patchTokens(container, tokens, changedIds) {
    var render = container && container._censorlyRender;
    var list = tokens || [];
    if (!render || render.length !== list.length) return null;
    var touched = {};
    for (var c = 0; c < changedIds.length; c += 1) {
      var unitIndex = render.unitById[String(changedIds[c])];
      if (unitIndex === -1) return null;
      // Undefined: the token belongs to the other container (title vs body).
      if (unitIndex != null) touched[unitIndex] = true;
    }
    var fresh = [];
    Object.keys(touched).forEach(function (key) {
      var unit = render.units[key];
      var lenForced = collectLenForced(container, unit.nodes);
      var fragment = document.createDocumentFragment();
      if (unit.kind === 'heading') {
        var heading = renderHeadingAt(list, unit.start, lenForced);
        if (heading.block) fragment.appendChild(heading.block);
      } else {
        appendTightRun(fragment, list, unit.start, unit.end, lenForced);
      }
      var nodes = Array.prototype.slice.call(fragment.childNodes);
      var anchor = unit.nodes[0];
      anchor.parentNode.insertBefore(fragment, anchor);
      unit.nodes.forEach(function (node) { node.parentNode.removeChild(node); });
      unit.nodes = nodes;
      fresh = fresh.concat(nodes);
    });
    return fresh;
  }

  function digitClass(n) {
    if (n >= 100) return 'censorly--digits-3';
    if (n >= 10) return 'censorly--digits-2';
    return '';
  }

  function activeGuessIndex(root, guesses) {
    var total = (guesses || []).length;
    if (!total) {
      root.removeAttribute('data-active-guess-index');
      return null;
    }
    var stored = parseInt(root.getAttribute('data-active-guess-index'), 10);
    if (Number.isInteger(stored) && stored >= 0 && stored < total) return stored;
    var latest = total - 1;
    root.setAttribute('data-active-guess-index', String(latest));
    return latest;
  }

  function applyGuessHighlight(root, guesses, index) {
    root.querySelectorAll('.censorly-tok--selected').forEach(function (node) {
      node.classList.remove('censorly-tok--selected');
    });
    root.querySelectorAll('#censorly-guess-list tr.is-active').forEach(function (row) {
      row.classList.remove('is-active');
      row.removeAttribute('aria-selected');
    });
    if (index == null || !guesses[index]) return;

    var row = root.querySelector('#censorly-guess-list tr[data-guess-index="' + String(index) + '"]');
    if (row) {
      row.classList.add('is-active');
      row.setAttribute('aria-selected', 'true');
    }
    var tokenIds = Array.isArray(guesses[index].token_ids) ? guesses[index].token_ids : [];
    if (!tokenIds.length) return;
    var selector = tokenIds.map(function (id) {
      return '.censorly-tok[data-id="' + String(id) + '"]';
    }).join(',');
    root.querySelectorAll(selector).forEach(function (node) {
      node.classList.add('censorly-tok--selected');
    });
  }

  function focusGuess(root, index, scroll) {
    if (!Number.isInteger(index) || index < 0) return;
    root.setAttribute('data-active-guess-index', String(index));
    var state = root._censorlyState || {};
    applyGuessHighlight(root, state.guesses || [], index);
    if (!scroll) return;
    var row = root.querySelector('#censorly-guess-list tr[data-guess-index="' + String(index) + '"]');
    if (row) {
      try {
        row.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      } catch (e) {
        row.scrollIntoView(false);
      }
    }
  }

  function isTouchDevice() {
    return !!(window.matchMedia && window.matchMedia('(hover: none) and (pointer: coarse)').matches);
  }

  var keyboardClosedAt = 0;
  var KEYBOARD_SETTLE_MS = 500;

  // Scroll positions measured while the soft keyboard is closing are stale:
  // the viewport grows right after. Wait for the resize to finish first.
  function afterKeyboardSettles(callback) {
    var remaining = keyboardClosedAt + KEYBOARD_SETTLE_MS - Date.now();
    var viewport = window.visualViewport;
    if (remaining <= 0 || !viewport) {
      window.requestAnimationFrame(callback);
      return;
    }
    var done = false;
    // No resize soon after blur: the keyboard was already hidden (Android Back).
    var quietTimer = window.setTimeout(function () { finish(); }, 200);
    var finish = function () {
      if (done) return;
      done = true;
      window.clearTimeout(quietTimer);
      window.clearTimeout(fallbackTimer);
      viewport.removeEventListener('resize', onResize);
      window.requestAnimationFrame(callback);
    };
    var onResize = function () {
      window.clearTimeout(quietTimer);
      quietTimer = window.setTimeout(finish, 80);
    };
    var fallbackTimer = window.setTimeout(finish, remaining);
    viewport.addEventListener('resize', onResize);
  }

  function isNarrowLayout(root) {
    return !!root && root.getBoundingClientRect().width <= 919;
  }

  var TOAST_HOLD_MS = 1600;
  var TOAST_ERROR_HOLD_MS = 2400;
  var TOAST_FADE_MS = 280;

  // Mobile counterpart of the inline feedback line: a fading toast above the
  // dock, so short results do not grow the dock and jump the article.
  function showToast(root, text, kind) {
    var toast = document.querySelector('.censorly-toast');
    if (!toast) {
      toast = el('div', 'censorly-toast');
      toast.setAttribute('role', 'status');
      toast.setAttribute('aria-live', 'polite');
      toast.setAttribute('aria-atomic', 'true');
      document.body.appendChild(toast);
    }
    window.clearTimeout(toast._holdTimer);
    window.clearTimeout(toast._hideTimer);
    toast.className = 'censorly-toast' + (kind ? ' is-' + kind : '');
    toast.textContent = text;
    var dock = root.querySelector('.censorly__dock');
    var dockTop = dock ? dock.getBoundingClientRect().top : window.innerHeight;
    toast.style.bottom = Math.max(16, window.innerHeight - dockTop + 10) + 'px';
    void toast.offsetWidth;
    toast.classList.add('is-in');
    toast._holdTimer = window.setTimeout(function () {
      toast.classList.remove('is-in');
      toast.classList.add('is-out');
      toast._hideTimer = window.setTimeout(function () {
        toast.remove();
      }, TOAST_FADE_MS);
    }, kind === 'error' ? TOAST_ERROR_HOLD_MS : TOAST_HOLD_MS);
  }

  function guessTokenIds(root, index) {
    var state = root && root._censorlyState;
    var guess = state && Array.isArray(state.guesses) ? state.guesses[index] : null;
    return guess && Array.isArray(guess.token_ids) ? guess.token_ids : [];
  }

  function focusTokenIds(root, tokenIds) {
    var ids = Array.isArray(tokenIds) ? tokenIds : [];
    var nodes = ids.map(function (id) {
      return root.querySelector('.censorly-tok[data-id="' + String(id) + '"]');
    }).filter(Boolean);
    if (!nodes.length) return;
    // These tokens belong to no history row: drop the row selection too.
    applyGuessHighlight(root, [], null);
    nodes.forEach(function (node) { node.classList.add('censorly-tok--selected'); });
  }

  function flashTokenIds(root, tokenIds) {
    var ids = {};
    (Array.isArray(tokenIds) ? tokenIds : []).forEach(function (id) {
      ids[String(id)] = true;
    });
    if (!Object.keys(ids).length) return;
    // A new flash replaces the previous one, even if it is still fading.
    root.querySelectorAll('.censorly-tok--just').forEach(function (node) {
      node.classList.remove('censorly-tok--just');
    });
    Object.keys(ids).forEach(function (id) {
      var node = root.querySelector('.censorly-tok[data-id="' + id + '"]');
      if (!node) return;
      // Restart the animation only for an explicit reveal or history selection.
      node.classList.remove('censorly-tok--just');
      void node.offsetWidth;
      node.classList.add('censorly-tok--just');
    });
  }

  function selectGuessRow(root, row) {
    var guessIndex = parseInt(row.dataset.guessIndex, 10);
    if (!Number.isInteger(guessIndex)) return;
    root.setAttribute('data-active-guess-index', String(guessIndex));
    var currentState = root._censorlyState || {};
    applyGuessHighlight(root, currentState.guesses || [], guessIndex);
    var guess = currentState.guesses && currentState.guesses[guessIndex];
    flashTokenIds(root, guess && guess.token_ids);
    afterKeyboardSettles(function () {
      scrollToGuess(root, row, guessIndex);
    });
  }

  function guessKey(g) {
    if (typeof g === 'string') return g;
    return [g.word || '', g.lemma || '', g.hits | 0, (g.token_ids || []).join(',')].join('|');
  }

  function buildGuessRow(g, i) {
    var word = typeof g === 'string' ? g : (g.word || '');
    var lemma = typeof g === 'object' ? (g.lemma || '') : '';
    var hits = typeof g === 'object' ? (g.hits | 0) : 0;
    var tokenIds = (typeof g === 'object' && Array.isArray(g.token_ids)) ? g.token_ids : [];
    var tr = document.createElement('tr');
    tr.dataset.guessIndex = String(i);
    tr.dataset.lemma = lemma || word;
    tr.dataset.word = word;
    if (tokenIds.length) tr.dataset.tokenIds = tokenIds.join(',');
    tr.appendChild(el('td', null, String(i + 1)));
    var hitsCell = el('td');
    if (hits) {
      hitsCell.textContent = String(hits);
    } else {
      var noHits = el('i', 'ph ph-x censorly__no-hits');
      noHits.setAttribute('aria-hidden', 'true');
      noHits.setAttribute('title', 'Совпадений нет');
      hitsCell.setAttribute('aria-label', 'Совпадений нет');
      hitsCell.appendChild(noHits);
    }
    tr.appendChild(hitsCell);
    var wordCell = el('td');
    var wordButton = el('button', 'censorly__guess-word', word);
    wordButton.type = 'button';
    wordButton.setAttribute('aria-label', 'Показать слово «' + word + '» в тексте');
    wordCell.appendChild(wordButton);
    tr.appendChild(wordCell);
    return tr;
  }

  function renderGuessTable(root, guesses, activeIndex) {
    var tbody = root.querySelector('#censorly-guess-list');
    if (!tbody) return;
    var items = guesses || [];
    var total = items.length;
    root.classList.remove('censorly--digits-2', 'censorly--digits-3');
    var dc = digitClass(total);
    if (dc) root.classList.add(dc);
    var keys = items.map(guessKey);
    // Guesses only grow: when the rendered rows are a prefix of the new list,
    // add the missing rows on top (newest first) instead of rebuilding.
    var rendered = tbody._censorlyGuessKeys;
    var grows = !!rendered && rendered.length > 0 && rendered.length <= total &&
      rendered.every(function (key, index) { return key === keys[index]; });
    if (!grows) {
      tbody.textContent = '';
      rendered = [];
    }
    tbody._censorlyGuessKeys = keys;
    if (!total) {
      var empty = document.createElement('tr');
      var td = el('td', 'censorly__history-empty', 'Пока нет догадок');
      td.colSpan = 3;
      empty.appendChild(td);
      tbody.appendChild(empty);
      return;
    }
    for (var i = rendered.length; i < total; i++) {
      tbody.insertBefore(buildGuessRow(items[i], i), tbody.firstChild);
    }
    applyGuessHighlight(root, items, activeIndex);
  }

  function updateMetaBar(html) {
    if (!html) return;
    var bar = document.querySelector('#censorly-root .new-taskcard__meta-bar') ||
      document.querySelector('#censorly-root .new-proportions-compact-bar');
    if (bar) {
      var wrap = document.createElement('div');
      wrap.innerHTML = html;
      var next = wrap.firstElementChild;
      if (next) bar.replaceWith(next);
      return;
    }
    var host = document.getElementById('censorly-meta-host');
    if (host) {
      host.hidden = false;
      host.innerHTML = html;
    }
  }

  function mobileDockBounds(root) {
    var dock = root && root.querySelector('.censorly__dock');
    var rootRect = root && root.getBoundingClientRect();
    var dockRect = dock && dock.getBoundingClientRect();
    var viewport = window.visualViewport;
    var viewportTop = viewport ? Math.max(0, viewport.offsetTop || 0) : 0;
    var viewportBottom = viewport
      ? viewportTop + viewport.height
      : window.innerHeight;
    var mobileDock = dockRect && rootRect &&
      dockRect.top < viewportBottom && dockRect.bottom > viewportTop &&
      dockRect.width >= rootRect.width * 0.8;
    if (!mobileDock) return null;
    var top = Math.max(12, viewportTop);
    return {
      top: top,
      bottom: Math.max(top + 1, Math.min(viewportBottom, dockRect.top - 12)),
    };
  }

  function visibleAreaTop(root) {
    var bounds = mobileDockBounds(root);
    var viewport = window.visualViewport;
    var top = Math.max(
      bounds ? bounds.top : 0,
      viewport ? Math.max(0, viewport.offsetTop || 0) : 0
    );
    var nav = document.querySelector('.new-nav');
    if (nav) {
      var navRect = nav.getBoundingClientRect();
      if (navRect.top <= top && navRect.bottom > top) top = navRect.bottom;
    }
    return top;
  }

  function visibleAreaCenter(root) {
    var bounds = mobileDockBounds(root);
    var viewport = window.visualViewport;
    var top = visibleAreaTop(root);
    var bottom = bounds
      ? bounds.bottom
      : (viewport ? (viewport.offsetTop || 0) + viewport.height : window.innerHeight);
    return (top + Math.max(top + 1, bottom)) / 2;
  }

  function inClosedDetails(node) {
    var details = node && node.closest && node.closest('details');
    return !!(details && !details.open);
  }

  function scrollToNode(root, node) {
    if (!node) return;
    // A word inside collapsed blocks is shown by opening them.
    for (var details = node.closest('details'); details; details = details.parentElement && details.parentElement.closest('details')) {
      details.open = true;
    }
    // On mobile the dock spans the game width and sticks over the bottom of
    // the article. Center within the unobscured area, not the whole viewport.
    var bounds = mobileDockBounds(root);
    if (bounds) {
      var availableCenter = visibleAreaCenter(root);
      var rect = node.getBoundingClientRect();
      var delta = rect.top + rect.height / 2 - availableCenter;
      if (rect.height > bounds.bottom - bounds.top) delta = rect.top - bounds.top;
      if (Math.abs(delta) > 1) {
        try {
          window.scrollBy({ top: delta, behavior: 'smooth' });
        } catch (e) {
          window.scrollBy(0, delta);
        }
      }
      return;
    }
    try {
      node.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
    } catch (e) {
      node.scrollIntoView(true);
    }
  }

  function nearestScrollNode(root, nodes) {
    if (!nodes.length) return null;
    var viewportCenter = visibleAreaCenter(root);
    return Array.prototype.reduce.call(nodes, function (nearest, node) {
      if (!nearest) return node;
      var nodeDistance = Math.abs(node.getBoundingClientRect().top + node.offsetHeight / 2 - viewportCenter);
      var nearestDistance = Math.abs(nearest.getBoundingClientRect().top + nearest.offsetHeight / 2 - viewportCenter);
      return nodeDistance < nearestDistance ? node : nearest;
    }, null);
  }

  function scrollAfterGuess(root, tokenIds) {
    var mode = root.getAttribute('data-submit-scroll-mode') || 'first';
    if (mode === 'off') return;
    var ids = Array.isArray(tokenIds) ? tokenIds : [];
    var nodes = ids.map(function (id) {
      return root.querySelector('.censorly-tok[data-id="' + String(id) + '"]');
    }).filter(Boolean);
    if (!nodes.length) return;
    // Prefer occurrences in view over opening a collapsed block for one.
    var shown = nodes.filter(function (candidate) { return !inClosedDetails(candidate); });
    if (shown.length) nodes = shown;
    var node = nodes[0];
    if (mode === 'nearest') node = nearestScrollNode(root, nodes);
    if (mode === 'next') {
      var visibleTop = visibleAreaTop(root);
      node = nodes.find(function (candidate) {
        var rect = candidate.getBoundingClientRect();
        return rect.top > visibleTop + 2;
      }) || nodes[0];
    }
    rememberGuessScroll(root, node);
    scrollToNode(root, node);
  }

  // A tap on the guess row right after submit should move on from the
  // occurrence the submit scroll has already shown, not repeat it.
  function rememberGuessScroll(root, node) {
    var guessIndex = parseInt(root.getAttribute('data-active-guess-index'), 10);
    if (!Number.isInteger(guessIndex)) return;
    var row = root.querySelector('#censorly-guess-list tr[data-guess-index="' + String(guessIndex) + '"]');
    var nodes = row ? guessRowNodes(root, row) : [];
    var position = nodes.indexOf(node);
    if (position < 0) return;
    root._censorlyGuessScrollCycle = {
      guessIndex: guessIndex,
      nextIndex: (position + 1) % nodes.length,
    };
  }

  function guessRowNodes(root, row) {
    var raw = row.dataset.tokenIds || '';
    var ids = raw ? raw.split(',') : [];
    var nodes = [];
    if (ids.length) {
      nodes = ids.map(function (id) {
        return root.querySelector('.censorly-tok[data-id="' + String(id) + '"]');
      }).filter(Boolean);
    } else {
      var lemma = row.dataset.lemma || row.dataset.word;
      if (lemma) {
        nodes = Array.prototype.slice.call(
          root.querySelectorAll('.censorly-tok[data-lemma="' + CSS.escape(lemma) + '"]')
        );
      }
    }
    return nodes;
  }

  function scrollToGuess(root, row, guessIndex) {
    var nodes = guessRowNodes(root, row);
    if (!nodes.length) return;

    var cycle = root._censorlyGuessScrollCycle;
    var nextIndex = cycle && cycle.guessIndex === guessIndex ? cycle.nextIndex : 0;
    var occurrenceIndex = nextIndex % nodes.length;
    root._censorlyGuessScrollCycle = {
      guessIndex: guessIndex,
      nextIndex: (occurrenceIndex + 1) % nodes.length,
    };
    scrollToNode(root, nodes[occurrenceIndex]);
  }

  function hasRenderableState(data) {
    return !!(data && (
      Array.isArray(data.title_tokens) ||
      Array.isArray(data.body_tokens) ||
      Array.isArray(data.guesses)
    ));
  }

  function syncMobileKeyboardOffset(root) {
    if (!root) return;
    var update = function () {
      var viewport = window.visualViewport;
      if (!viewport) {
        root.style.removeProperty('--censorly-keyboard-offset');
        return;
      }
      // On browsers that keep the layout viewport full-sized, the visual
      // viewport shrinks above the soft keyboard. Resize-mode browsers report
      // zero here because their layout viewport already shrinks.
      var offset = Math.max(
        0,
        window.innerHeight - viewport.height - viewport.offsetTop
      ) + 'px';
      // Fires on every visual-viewport scroll; skip no-op style writes.
      if (root.style.getPropertyValue('--censorly-keyboard-offset') === offset) return;
      root.style.setProperty('--censorly-keyboard-offset', offset);
    };
    update();
    if (window.visualViewport) {
      window.visualViewport.addEventListener('resize', update);
      window.visualViewport.addEventListener('scroll', update);
    }
    window.addEventListener('resize', update);
  }

  // Once the title scrolls away, a slim copy of it sticks above the article,
  // so its letter count stays in sight; a click on it scrolls back to the
  // title. Root-wide token lookups go by data-id and data-lemma: the copy
  // drops those, ids, tooltips and a11y attributes, and keeps what the CSS
  // draws from (data-len, data-len-forced, data-title-lemma, --ch) and the
  // highlight of the selected guess. Its tokens take no clicks (censorly.css),
  // so the root's mask and word-report handlers never see them.
  var PIN_DROP_ATTR = /^(id|role|tabindex|aria-.*|data-(id|lemma|surface|tooltip|lock-label|opened-by-guess|open-at-start))$/;

  function syncTitlePin(root) {
    var pin = root && root.querySelector('#censorly-title-pin');
    var title = root && root.querySelector('#censorly-title');
    var article = root && root.querySelector('.censorly__article');
    var inner = pin && pin.querySelector('.censorly__title-pin-inner');
    if (!pin || !title || !article || !inner) return;
    var copyQueued = false;
    var placeQueued = false;

    var copy = function () {
      copyQueued = false;
      var clone = title.cloneNode(true);
      clone.querySelectorAll('.censorly__wiki-link, .censorly__solved').forEach(function (node) {
        node.remove();
      });
      clone.querySelectorAll('*').forEach(function (node) {
        Array.prototype.slice.call(node.attributes).forEach(function (attr) {
          if (PIN_DROP_ATTR.test(attr.name)) node.removeAttribute(attr.name);
        });
        // Every copy is a new node: the opening flash would replay.
        node.classList.remove('censorly-tok--just');
      });
      inner.replaceChildren.apply(inner, Array.prototype.slice.call(clone.childNodes));
      place();
    };

    var place = function () {
      placeQueued = false;
      var pinTop = pin.getBoundingClientRect().top;
      // A soft keyboard pans the visual viewport past the sticky offset:
      // the card follows the top of what is still visible, and the title
      // counts as gone once it is above that line.
      var top = Math.max(pinTop, Math.round(visibleAreaTop(root) + 6));
      var height = inner.offsetHeight;
      // Landscape phone with the keyboard up: a strip between the nav and the
      // dock is all the article has left; the card would cover it.
      var dock = mobileDockBounds(root);
      var roomy = !dock || dock.bottom - top > height * 3;
      var active = roomy && inner.childNodes.length > 0 &&
        title.getBoundingClientRect().bottom < top &&
        article.getBoundingClientRect().bottom > top + height;
      pin.classList.toggle('is-active', active);
      var shift = active ? top - pinTop : 0;
      inner.style.transform = shift > 0 ? 'translateY(' + shift + 'px)' : '';
    };

    var queuePlace = function () {
      if (placeQueued) return;
      placeQueued = true;
      window.requestAnimationFrame(place);
    };

    new MutationObserver(function () {
      if (copyQueued) return;
      copyQueued = true;
      window.requestAnimationFrame(copy);
    }).observe(title, { childList: true, subtree: true, characterData: true, attributes: true });
    inner.addEventListener('click', function () {
      var delta = title.getBoundingClientRect().top - visibleAreaTop(root) - 12;
      try {
        window.scrollBy({ top: delta, behavior: 'smooth' });
      } catch (e) {
        window.scrollBy(0, delta);
      }
    });
    window.addEventListener('scroll', queuePlace, { passive: true });
    window.addEventListener('resize', queuePlace);
    if (window.visualViewport) {
      window.visualViewport.addEventListener('resize', queuePlace);
      window.visualViewport.addEventListener('scroll', queuePlace);
    }
    copy();
  }

  function setShareCard(box, state) {
    if (state && state.share_card) {
      try {
        box.setAttribute('data-share-card', JSON.stringify(state.share_card));
        return;
      } catch (err) {}
    }
    box.removeAttribute('data-share-card');
  }

  function showShare(state) {
    var box = document.getElementById('censorly-result');
    var text = document.getElementById('censorly-result-share');
    if (!box || !text) return;
    if (!state.won) {
      box.hidden = true;
      text.textContent = '';
      setShareCard(box, null);
      return;
    }
    var lines = state.share_lines;
    if (!Array.isArray(lines) || !lines.length) {
      if (state.share_text) {
        lines = String(state.share_text).split('\n');
      } else {
        // Replay wins intentionally omit share cards.
        box.hidden = true;
        text.textContent = '';
        setShareCard(box, null);
        return;
      }
    }
    // One <div> per line — DailyShareActions joins them with \n for copy.
    text.textContent = '';
    lines.forEach(function (line, i) {
      var div = document.createElement('div');
      if (i === 0) div.className = 'new-raddle-result__title';
      else if (i === lines.length - 1) div.className = 'new-raddle-result__link';
      else div.className = 'new-raddle-result__squares';
      div.textContent = line;
      text.appendChild(div);
    });
    setShareCard(box, state);
    box.hidden = false;
  }

  // A solved article is long and the result, rating and statistics sit
  // under it: while they are below the screen, a corner button takes the
  // player there. Returns update(), called after every state change.
  function setupStatsJump(root) {
    var btn = document.getElementById('censorly-stats-jump');
    var target = root.querySelector('.new-daily-results-layout');
    if (!btn || !target) return function () {};
    var frame = 0;

    function update() {
      frame = 0;
      var state = root._censorlyState || {};
      var visibleBottom = window.innerHeight;
      // Above the mobile dock while it sticks to the bottom of the screen;
      // not mobileDockBounds(): a dock leaving over the top still overlaps.
      var dock = root.querySelector('.censorly__dock');
      var dockTop = dock ? dock.getBoundingClientRect().top : Infinity;
      var overDock = dockTop > window.innerHeight / 2 && dockTop < window.innerHeight;
      if (overDock) visibleBottom = dockTop - 12;
      btn.style.bottom = overDock ? Math.round(window.innerHeight - visibleBottom) + 'px' : '';
      // Replay and random wins hide the result card, and the statistics
      // load only with it: there would be nothing to scroll to.
      var result = document.getElementById('censorly-result');
      btn.hidden = !state.won || !result || result.hidden ||
        target.getBoundingClientRect().top < visibleBottom - 48;
    }
    function schedule() {
      if (!frame) frame = window.requestAnimationFrame(update);
    }

    btn.addEventListener('click', function () {
      var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      try {
        target.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
      } catch (e) {
        target.scrollIntoView(true);
      }
    });
    window.addEventListener('scroll', schedule, { passive: true });
    window.addEventListener('resize', schedule);
    if (window.visualViewport) window.visualViewport.addEventListener('resize', schedule);
    return schedule;
  }

  function wikiUrl(state) {
    if (state && state.wiki_title) {
      return 'https://ru.wikipedia.org/wiki/' + encodeURIComponent(state.wiki_title);
    }
    if (state && state.wiki_pageid) {
      return 'https://ru.wikipedia.org/?curid=' + encodeURIComponent(String(state.wiki_pageid));
    }
    return '';
  }

  function renderTitleDecoration(title, state) {
    if (!title || !state || !state.won) return;
    var url = wikiUrl(state);
    if (url) {
      var link = el('a', 'censorly__wiki-link');
      link.href = url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.setAttribute('aria-label', 'Открыть статью на Википедии');
      link.setAttribute('data-tooltip', 'Открыть статью на Википедии');
      link.appendChild(el('i', 'ph ph-article'));
      title.appendChild(link);
    }
    title.appendChild(el('span', 'censorly__solved', '— Решено!'));
  }

  // A compact guess/hint response carries only the changed tokens; rebuild
  // the full state from the previous one.
  function applyStateDelta(previous, data) {
    if (!data || !data.state_delta) return data;
    previous = previous || {};
    var delta = data.state_delta;
    var next = Object.assign({}, previous, delta);
    var titleTokens = (previous.title_tokens || []).slice();
    var bodyTokens = (previous.body_tokens || []).slice();
    var byId = {};
    titleTokens.forEach(function (tok, index) { byId[String(tok.id)] = { list: titleTokens, index: index }; });
    bodyTokens.forEach(function (tok, index) { byId[String(tok.id)] = { list: bodyTokens, index: index }; });
    (delta.token_updates || []).forEach(function (tok) {
      var target = byId[String(tok.id)];
      if (target) target.list[target.index] = tok;
    });
    delete next.token_updates;
    next.title_tokens = titleTokens;
    next.body_tokens = bodyTokens;
    var merged = Object.assign({}, next, data);
    merged.title_tokens = titleTokens;
    merged.body_tokens = bodyTokens;
    delete merged.state_delta;
    return merged;
  }

  // Ids of tokens that render differently in next than in previous, or null
  // when the whole article must be redrawn (first render, a win or a replay
  // reset, another article shape). A delta names its tokens; a full state is
  // compared token by token, so both states must carry opened_by_guess.
  function changedTokenIds(previous, next, delta) {
    if (!previous || previous.won || next.won) return null;
    if (delta) return (delta.token_updates || []).map(function (tok) { return tok.id; });
    var changed = [];
    var keys = ['title_tokens', 'body_tokens'];
    for (var k = 0; k < keys.length; k += 1) {
      var before = previous[keys[k]] || [];
      var after = next[keys[k]] || [];
      if (before.length !== after.length) return null;
      for (var i = 0; i < after.length; i += 1) {
        if (before[i].id !== after[i].id) return null;
        if (JSON.stringify(before[i]) !== JSON.stringify(after[i])) changed.push(after[i].id);
      }
    }
    return changed;
  }

  // Redraw the title and body: only the runs of changedIds when given, else
  // everything. Returns the redrawn nodes, or null after a full render.
  function renderArticle(root, state, changedIds) {
    var title = root.querySelector('#censorly-title');
    var body = root.querySelector('#censorly-body');
    if (changedIds) {
      var titleNodes = patchTokens(title, state.title_tokens, changedIds);
      var bodyNodes = titleNodes && patchTokens(body, state.body_tokens, changedIds);
      if (bodyNodes) return titleNodes.concat(bodyNodes);
    }
    var lenForced = collectLenForced(root);
    renderTokens(title, state.title_tokens || [], lenForced);
    renderTitleDecoration(title, state);
    renderTokens(body, state.body_tokens || [], lenForced);
    if (state.won && body) {
      body.querySelectorAll('.censorly-tok--revealed:not(.censorly-tok--guessed)').forEach(function (token) {
        token.classList.add('censorly-tok--solution-revealed');
      });
    }
    return null;
  }

  // Apply a full state or a compact guess/hint response, redrawing only
  // what changed since the state shown now.
  function applyState(root, data) {
    var previous = root._censorlyState;
    var state = applyStateDelta(previous, data);
    root._censorlyState = state;
    var input = root.querySelector('#censorly-word');
    var submit = root.querySelector('#censorly-submit');
    var hintBtn = root.querySelector('#censorly-hint-btn');

    var openingGuessByToken = {};
    (state.guesses || []).forEach(function (guess) {
      (guess.token_ids || []).forEach(function (id) {
        // Keep the first opening guess for a token, matching the original cause.
        if (openingGuessByToken[id] == null) openingGuessByToken[id] = guess.word || '';
      });
    });
    (state.title_tokens || []).concat(state.body_tokens || []).forEach(function (token) {
      token.opened_by_guess = openingGuessByToken[token.id] || '';
    });
    var changedIds = changedTokenIds(previous, state, data.state_delta);
    var redrawn = renderArticle(root, state, changedIds);
    // For bug reports: a patch that fell back to a full render shows up here.
    root._censorlyLastRender = {
      mode: redrawn ? 'patch' : 'full',
      patch_fallback: !!changedIds && !redrawn,
      changed: changedIds ? changedIds.length : null,
      at: Date.now(),
    };
    var fetched = root.querySelector('#censorly-fetched');
    if (fetched) {
      var fetchedLabel = state.wiki_fetched_label || '';
      fetched.hidden = !fetchedLabel;
      fetched.textContent = fetchedLabel;
    }
    var openedWords = root.querySelector('#censorly-opened-words');
    if (openedWords) {
      var openedCount = Number(state.opened_words_count) || 0;
      var totalCount = Number(state.total_words_count) || 0;
      var openedPercent = totalCount > 0 ? Math.round(openedCount * 100 / totalCount) : 0;
      openedWords.textContent = 'Открыто слов: ' + openedPercent + '% (' + openedCount +
        ' / ' + totalCount + ')';
    }
    updateMaskAccessibility(root, root.classList.contains('censorly--show-endings'), redrawn);
    var trunc = root.querySelector('#censorly-truncated');
    if (trunc) trunc.hidden = !state.truncated;
    var guesses = state.guesses || [];
    renderGuessTable(root, guesses, activeGuessIndex(root, guesses));
    renderGuessLimit(root, state, input, submit);
    showShare(state);
    if (state.meta_bar_html) updateMetaBar(state.meta_bar_html);
    if (root._censorlyStatsJump) root._censorlyStatsJump();

    if (state.won) {
      root.classList.remove('censorly--hint-pick');
      var hintMode = root.querySelector('#censorly-hint-mode');
      if (hintMode) hintMode.hidden = true;
      if (input) {
        input.disabled = true;
        input.placeholder = state.wiki_title || 'Готово';
      }
      if (submit) submit.disabled = true;
      if (hintBtn) hintBtn.disabled = true;
      document.title = state.wiki_title
        ? ('Цензурка: ' + state.wiki_title)
        : document.title;
      if (typeof window.revealReplayControl === 'function') {
        window.revealReplayControl();
      }
    }
  }

  // A game task may cap guesses (state.max_attempts); daily Цензурки have none.
  // Hints stay available after the last guess.
  function renderGuessLimit(root, state, input, submit) {
    var node = root.querySelector('#censorly-guesses-left');
    var limit = Number(state.max_attempts) || 0;
    if (!limit) {
      if (node) node.hidden = true;
      return;
    }
    var left = Math.max(0, limit - (state.guesses || []).length);
    if (node) {
      node.hidden = !!state.won;
      node.textContent = 'Осталось попыток: ' + left + ' из ' + limit;
      node.classList.toggle('is-out', left === 0);
    }
    if (!state.won && left === 0) {
      if (input) {
        input.disabled = true;
        input.placeholder = 'Попытки закончились';
      }
      if (submit) submit.disabled = true;
    }
  }

  // Guesses made in another tab or on another device: highlight the newest.
  function applySyncedState(root, data) {
    var previous = (root._censorlyState || {}).guesses || [];
    var guesses = data.guesses || [];
    if (guesses.length > previous.length) {
      root.setAttribute('data-active-guess-index', String(guesses.length - 1));
    }
    applyState(root, data);
  }

  function handleReplayFlags(root, data) {
    if (!data) return;
    if (data.reload_required) {
      var feedback = root && root.querySelector('#censorly-feedback');
      if (window.CensorlyReloadRequired) {
        window.CensorlyReloadRequired.show(feedback, window.location.href, document);
      }
      return true;
    }
    if (data.replay_available && typeof window.revealReplayControl === 'function') {
      window.revealReplayControl();
    }
    return false;
  }

  // `transient` messages are one-off results: on the mobile dock they show as
  // a toast instead of a line that grows the dock.
  function setSubmitBusy(submit, on) {
    if (!submit) return;
    var label = on ? 'Проверяем слово' : 'Угадать';
    submit.classList.toggle('is-loading', on);
    submit.setAttribute('aria-busy', on ? 'true' : 'false');
    submit.setAttribute('aria-label', label);
    submit.setAttribute('data-tooltip', label);
    var input = document.getElementById('censorly-word');
    submit.disabled = on || !!(input && input.disabled);
  }

  function setFeedback(root, text, kind, transient) {
    var node = root.querySelector('#censorly-feedback');
    if (!node) return;
    if (text && transient && isNarrowLayout(root)) {
      setFeedback(root, '');
      showToast(root, text, kind);
      return;
    }
    if (!text) {
      node.hidden = true;
      node.textContent = '';
      node.className = 'censorly__feedback';
      return;
    }
    node.hidden = false;
    node.textContent = text;
    node.className = 'censorly__feedback' + (kind ? ' is-' + kind : '');
  }

  // A game task's page plays as the team or personally (data-play-mode); the
  // header keeps its requests on that mode whatever another tab switched to.
  function withPlayMode(headers, root) {
    var mode = root && root.getAttribute('data-play-mode');
    if (mode) headers['X-Interoves-Play-Mode'] = mode;
    return headers;
  }

  function postJson(url, payload, root) {
    var body = Object.assign({}, payload || {});
    var token = contextToken(root);
    var timerRoot = document.querySelector('[data-daily-timer]');
    var timingSessionId = timerRoot && timerRoot.getAttribute('data-timing-session-id');
    var timingStateRevision = timerRoot && Number(
      timerRoot.getAttribute('data-timing-state-revision')
    );
    if (timingSessionId) body.timing_session_id = timingSessionId;
    // Visible time the timer could not confirm (lost heartbeats); the server
    // credits it within its own bounds when the guess revives the lease.
    var dailyTimer = window.interovesDailySolveTimer && window.interovesDailySolveTimer.current;
    var unconfirmedMs = dailyTimer && dailyTimer.unconfirmedMs ? dailyTimer.unconfirmedMs() : 0;
    if (timingSessionId && unconfirmedMs > 0) body.timing_unconfirmed_ms = unconfirmedMs;
    var headers = {
      'Content-Type': 'application/json',
      'X-CSRFToken': csrfToken(),
      'X-Requested-With': 'XMLHttpRequest',
    };
    if (token) headers['X-Interoves-Gameplay-Context'] = token;
    withPlayMode(headers, root);
    var controller = typeof AbortController === 'function' ? new AbortController() : null;
    var timer = null;
    var timeout = new Promise(function (resolve, reject) {
      timer = setTimeout(function () {
        if (controller) {
          try { controller.abort(); } catch (err) {}
        }
        var error = new Error('timeout');
        error.timedOut = true;
        reject(error);
      }, MOVE_TIMEOUT_MS);
    });
    var request = fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: headers,
      body: JSON.stringify(body),
      signal: controller ? controller.signal : undefined,
    }).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        try {
          data = text ? JSON.parse(text) : {};
        } catch (err) {
          data = null;
        }
        if (!data || typeof data !== 'object') {
          var clean = (text || '').replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
          return {
            status: 'error',
            error: clean.slice(0, 240) || ('HTTP ' + res.status),
            __http: res.status,
          };
        }
        data.__http = res.status;
        // game_start / game_complete goals; the backend repeats them until
        // Metrika acknowledges delivery, like in the other daily games.
        if (data.analytics_events && window.interovesAnalytics
            && typeof window.interovesAnalytics.flushPendingGoals === 'function') {
          window.interovesAnalytics.flushPendingGoals(data.analytics_events);
        }
        if (data.daily_timing && document) {
          if (isFinite(timingStateRevision)) {
            data.daily_timing._client_revision = timingStateRevision;
          }
          document.dispatchEvent(new CustomEvent('interoves:daily-timing', {
            detail: data.daily_timing,
          }));
        }
        return data;
      });
    });
    return Promise.race([request, timeout]).finally(function () {
      clearTimeout(timer);
    });
  }

  function secondsSince(at) {
    return at ? Math.round((Date.now() - at) / 1000) : null;
  }

  // What a bug report says about the board: is the text in the DOM, does it
  // take space, is it on screen, and what the last move and redraw were.
  // Text in the DOM with a sane box while the player sees nothing points at
  // the browser's painting, not at this script.
  function censorlyDiagnostics(root) {
    var body = root.querySelector('#censorly-body');
    var rect = body ? body.getBoundingClientRect() : null;
    var state = root._censorlyState || {};
    var lastGuess = root._censorlyLastGuess || null;
    var lastRender = root._censorlyLastRender || null;
    return {
      body: body ? {
        children: body.childElementCount,
        nodes: body.getElementsByTagName('*').length,
        text_chars: (body.textContent || '').length,
        rect: [Math.round(rect.top), Math.round(rect.bottom), Math.round(rect.width)],
        hidden: body.hidden || window.getComputedStyle(body).visibility !== 'visible' ||
          window.getComputedStyle(body).display === 'none',
      } : null,
      tokens: (state.title_tokens || []).length + (state.body_tokens || []).length,
      guesses: (state.guesses || []).length,
      won: !!state.won,
      last_guess: lastGuess ? {
        word: lastGuess.word,
        status: lastGuess.status,
        hits: lastGuess.hits,
        ago_s: secondsSince(lastGuess.at),
      } : null,
      last_render: lastRender ? {
        mode: lastRender.mode,
        patch_fallback: lastRender.patch_fallback,
        changed: lastRender.changed,
        ago_s: secondsSince(lastRender.at),
      } : null,
      scroll_mode: root.getAttribute('data-submit-scroll-mode') || '',
      lengths: root.classList.contains('censorly--show-lengths'),
      endings: root.classList.contains('censorly--show-endings'),
      bars: root.classList.contains('censorly--bars'),
      paused: root.closest('[data-daily-paused]') !== null,
    };
  }

  function boot() {
    var root = document.getElementById('censorly-root');
    if (!root) return;
    var bootEl = document.getElementById('censorly-bootstrap');
    var state = bootEl ? JSON.parse(bootEl.textContent) : {};
    var guessUrl = root.getAttribute('data-guess-url') || state.guess_url;
    var stateUrl = root.getAttribute('data-state-url') || state.state_url;
    var hintUrl = root.getAttribute('data-hint-url') || state.hint_url;
    var hintPenalty = root.getAttribute('data-hint-penalty') || '1';
    var hintConfirm = window.InterovesHintConfirm
      ? window.InterovesHintConfirm.create()
      : { open: function (p) { if (p && p.onConfirm) p.onConfirm(); } };
    var form = root.querySelector('#censorly-form');
    var input = root.querySelector('#censorly-word');
    var historyWrap = root.querySelector('#censorly-history-wrap');
    var historyBtn = root.querySelector('#censorly-history-toggle');
    var lengthsBtn = root.querySelector('#censorly-lengths-toggle');
    var endingsBtn = root.querySelector('#censorly-endings-toggle');
    var scrollToggle = root.querySelector('#censorly-scroll-settings-toggle');
    var scrollMenu = root.querySelector('#censorly-scroll-settings-menu');
    var hintBtn = root.querySelector('#censorly-hint-btn');
    var hintMode = root.querySelector('#censorly-hint-mode');
    var busy = false;
    var hasLocalAction = false;
    var actorSyncInFlight = false;
    var actorSyncPending = false;
    var actorSyncGeneration = 0;
    var actorSyncPromise = null;
    var actorSyncWaiters = [];
    var preferences = readDisplayPreferences();
    var scrollMode = syncScrollSettings(root, scrollMenu, preferences.scrollMode || root.getAttribute('data-scroll-mode'));
    var showEndings = typeof preferences.showEndings === 'boolean'
      ? preferences.showEndings
      : state.show_mask_endings !== false;
    var showLengths = preferences.showLengths === true;

    if (window.InterovesBugDiagnostics) {
      window.InterovesBugDiagnostics.register('censorly', function () {
        return censorlyDiagnostics(root);
      });
    }

    function syncActorState() {
      if (!stateUrl) return Promise.reject(new Error('state unavailable'));
      if (busy) {
        actorSyncPending = true;
        return new Promise(function (resolve, reject) {
          actorSyncWaiters.push({resolve: resolve, reject: reject});
        });
      }
      if (actorSyncInFlight) {
        actorSyncPending = true;
        return actorSyncPromise;
      }
      actorSyncInFlight = true;
      actorSyncPending = false;
      var requestGeneration = actorSyncGeneration;
      actorSyncPromise = fetch(stateUrl, {
        credentials: 'same-origin',
        cache: 'no-store',
        headers: withPlayMode({ 'X-Requested-With': 'XMLHttpRequest' }, root),
      }).then(function (response) {
        if (!response.ok) throw new Error('state unavailable');
        return response.json();
      }).then(function (data) {
        if (!data || data.status !== 'ok') throw new Error('state unavailable');
        if (requestGeneration !== actorSyncGeneration) {
          actorSyncPending = true;
          return;
        }
        if (busy) actorSyncPending = true;
        else {
          var current = root._censorlyState || {};
          var before = JSON.stringify([
            current.guesses || [], current.hints || current.hints_taken || 0,
            current.hinted_lemmas || [], !!current.won,
          ]);
          var after = JSON.stringify([
            data.guesses || [], data.hints || data.hints_taken || 0,
            data.hinted_lemmas || [], !!data.won,
          ]);
          if (before !== after) applySyncedState(root, data);
        }
      }).then(function (data) {
        actorSyncInFlight = false;
        if (actorSyncPending && !busy) {
          actorSyncPending = false;
          return syncActorState().then(function () { return data; });
        }
        return data;
      }, function (error) {
        actorSyncInFlight = false;
        if (actorSyncPending && !busy) {
          actorSyncPending = false;
          return syncActorState();
        }
        throw error;
      });
      actorSyncPromise.then(function () {
        if (actorSyncPending || actorSyncInFlight) return;
        var waiters = actorSyncWaiters.splice(0);
        waiters.forEach(function (waiter) { waiter.resolve(); });
      }, function (error) {
        var waiters = actorSyncWaiters.splice(0);
        waiters.forEach(function (waiter) { waiter.reject(error); });
      });
      return actorSyncPromise;
    }

    function onActorTrackEvent(event) {
      var detail = event && event.detail || {};
      if (String(detail.gameId || '') !== String(root.getAttribute('data-game-id') || '')) return;
      if (detail.taskId && String(detail.taskId) !== String(root.getAttribute('data-task-id') || '')) return;
      actorSyncGeneration += 1;
      syncActorState().catch(function () {});
    }

    document.addEventListener('interoves:track-task-changed', onActorTrackEvent);
    document.addEventListener('interoves:track-synced', function (event) {
      var detail = event && event.detail || {};
      if (!detail.initial || String(detail.gameId || '') !== String(root.getAttribute('data-game-id') || '')) return;
      actorSyncGeneration += 1;
      detail.promise = syncActorState();
    });
    document.addEventListener('interoves:track-resync', function (event) {
      var detail = event && event.detail || {};
      if (String(detail.gameId || '') !== String(root.getAttribute('data-game-id') || '')) return;
      actorSyncGeneration += 1;
      detail.promise = syncActorState();
    });

    // Anonymous pages do not have a Track socket. Reconcile when a player
    // returns to this tab so a guess made in another tab is reflected without
    // polling throughout the whole session.
    if (root.getAttribute('data-authenticated') !== '1') {
      document.addEventListener('visibilitychange', function () {
        if (document.visibilityState !== 'visible') return;
        actorSyncGeneration += 1;
        syncActorState().catch(function () {});
      });
    }

    root.classList.toggle('censorly--show-endings', showEndings);
    root.classList.toggle('censorly--show-lengths', showLengths);
    root._censorlyStatsJump = setupStatsJump(root);
    applyState(root, state);
    syncEndingsToggle(root, endingsBtn, showEndings);
    syncLengthsToggle(root, lengthsBtn, showLengths);
    if (scrollToggle && scrollMenu) {
      scrollToggle.addEventListener('click', function () {
        var open = scrollMenu.hidden;
        scrollMenu.hidden = !open;
        scrollToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        if (open) {
          var selectedOption = scrollMenu.querySelector('[aria-checked="true"]');
          if (selectedOption) selectedOption.focus();
        }
      });
      scrollMenu.addEventListener('click', function (event) {
        var option = event.target.closest('[data-scroll-option]');
        if (!option) return;
        scrollMode = syncScrollSettings(root, scrollMenu, option.getAttribute('data-scroll-option'));
        preferences.scrollMode = scrollMode;
        saveDisplayPreferences(preferences);
        scrollMenu.hidden = true;
        scrollToggle.setAttribute('aria-expanded', 'false');
        scrollToggle.focus();
      });
      scrollMenu.addEventListener('keydown', function (event) {
        if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
        var options = Array.prototype.slice.call(scrollMenu.querySelectorAll('[data-scroll-option]'));
        var currentIndex = options.indexOf(document.activeElement);
        if (!options.length || currentIndex < 0) return;
        event.preventDefault();
        var step = event.key === 'ArrowDown' ? 1 : -1;
        var nextOption = options[(currentIndex + step + options.length) % options.length];
        scrollMode = syncScrollSettings(root, scrollMenu, nextOption.getAttribute('data-scroll-option'));
        preferences.scrollMode = scrollMode;
        saveDisplayPreferences(preferences);
        nextOption.focus();
      });
      document.addEventListener('click', function (event) {
        if (!scrollMenu.hidden && !event.target.closest('.censorly__scroll-settings')) {
          scrollMenu.hidden = true;
          scrollToggle.setAttribute('aria-expanded', 'false');
        }
      });
      document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape' && !scrollMenu.hidden) {
          scrollMenu.hidden = true;
          scrollToggle.setAttribute('aria-expanded', 'false');
          scrollToggle.focus();
        }
      });
    }
    syncMobileKeyboardOffset(root);
    syncTitlePin(root);

    if (stateUrl) {
      // A Track/visibility sync started meanwhile is newer than this snapshot.
      var initialSyncGeneration = actorSyncGeneration;
      fetch(stateUrl, {
        credentials: 'same-origin',
        cache: 'no-store',
        headers: withPlayMode({ 'X-Requested-With': 'XMLHttpRequest' }, root),
      })
        .then(function (r) {
          return r.text().then(function (text) {
            try {
              return text ? JSON.parse(text) : null;
            } catch (err) {
              return null;
            }
          });
        })
        .then(function (data) {
          if (!hasLocalAction && initialSyncGeneration === actorSyncGeneration &&
              data && data.status !== 'error') {
            applySyncedState(root, data);
          }
        })
        .catch(function () {});
    }

    if (historyBtn && historyWrap) {
      // On a narrow component the dock should start in its compact state:
      // only the latest guess stays visible (it still cycles through its
      // occurrences on tap); the full history and its optional controls are
      // available from the history button, but do not cover the article.
      var wasNarrowComponent = null;
      var historyOpen = true;
      function applyHistoryState(isNarrowComponent) {
        historyWrap.hidden = !historyOpen && !isNarrowComponent;
        root.classList.toggle('censorly--history-open', historyOpen);
        historyBtn.setAttribute('aria-pressed', historyOpen ? 'true' : 'false');
        historyBtn.setAttribute('aria-expanded', historyOpen ? 'true' : 'false');
      }
      function syncHistoryLayout() {
        var isNarrowComponent = root.getBoundingClientRect().width <= 919;
        if (wasNarrowComponent !== isNarrowComponent) {
          // Re-enter the compact mode after rotation, and restore the full
          // history panel when returning to the wide layout.
          wasNarrowComponent = isNarrowComponent;
          historyOpen = !isNarrowComponent;
        }
        applyHistoryState(isNarrowComponent);
      }
      syncHistoryLayout();
      window.addEventListener('resize', syncHistoryLayout);
      if (window.ResizeObserver) {
        var historyLayoutObserver = new ResizeObserver(syncHistoryLayout);
        historyLayoutObserver.observe(root);
        root._censorlyHistoryLayoutObserver = historyLayoutObserver;
      }
      historyBtn.addEventListener('click', function () {
        historyOpen = !historyOpen;
        applyHistoryState(!!wasNarrowComponent);
      });
    }

    if (lengthsBtn) {
      lengthsBtn.addEventListener('click', function () {
        var on = !root.classList.contains('censorly--show-lengths');
        syncLengthsToggle(root, lengthsBtn, on);
        preferences.showLengths = on;
        saveDisplayPreferences(preferences);
        // Global toggle wins: drop per-word length overrides.
        root.querySelectorAll('.censorly-tok--mask[data-len-forced]').forEach(function (node) {
          node.removeAttribute('data-len-forced');
        });
      });
    }

    if (endingsBtn) {
      endingsBtn.addEventListener('click', function () {
        var on = !root.classList.contains('censorly--show-endings');
        syncEndingsToggle(root, endingsBtn, on);
        preferences.showEndings = on;
        saveDisplayPreferences(preferences);
      });
    }

    root.addEventListener('click', function (ev) {
      var mask = ev.target.closest('.censorly-tok--mask');
      if (mask && root.contains(mask)) {
        // A word in a collapsed block's title acts on the word only; the
        // block opens from the rest of its title, like a revealed word.
        if (mask.closest('summary')) ev.preventDefault();
        if (root.classList.contains('censorly--hint-pick')) {
          if (mask.dataset.titleLemma === '1') {
            setFeedback(root, 'Нельзя открывать слова, связанные со словами из названия', 'error', true);
            return;
          }
          if (mask.dataset.noHint === '1') {
            setFeedback(root, 'Нельзя открывать слова в скобках первого предложения', 'error', true);
            return;
          }
          runMove(hintUrl, { token_id: Number(mask.dataset.id) }, showHintResult);
          return;
        }
        // Per-token length override (2-state, depends on global toggle).
        var globalOn = root.classList.contains('censorly--show-lengths');
        var cur = mask.dataset.lenForced;
        if (globalOn) {
          // All lengths visible: click hides this word, click again restores.
          if (cur === '0') mask.removeAttribute('data-len-forced');
          else mask.dataset.lenForced = '0';
        } else {
          // Lengths hidden: click shows this word, click again hides.
          if (cur === '1') mask.removeAttribute('data-len-forced');
          else mask.dataset.lenForced = '1';
        }
        return;
      }

      var row = ev.target.closest('#censorly-guess-list tr');
      if (row && root.contains(row)) {
        selectGuessRow(root, row);
      }
    });

    if (input) {
      // Touch: the soft keyboard stays only while the player works with the
      // input itself. Any other tap closes it (iOS keeps focus on taps on
      // plain text, so blur explicitly); the submit button must not steal
      // focus, the post-submit logic decides whether the keyboard stays.
      input.addEventListener('blur', function () {
        if (isTouchDevice()) keyboardClosedAt = Date.now();
      });
      // While a guess is checked the submit button is disabled, so Enter does
      // not even submit the form: say why the next word waits.
      input.addEventListener('keydown', function (ev) {
        if (ev.key !== 'Enter' || !busy || !(input.value || '').trim()) return;
        ev.preventDefault();
        setFeedback(root, 'Проверяем предыдущее слово…', 'info', true);
      });
      var submitBtn = root.querySelector('#censorly-submit');
      if (submitBtn) {
        submitBtn.addEventListener('mousedown', function (ev) {
          if (isTouchDevice() && document.activeElement === input) ev.preventDefault();
        });
      }
      document.addEventListener('click', function (ev) {
        if (!isTouchDevice() || document.activeElement !== input) return;
        if (ev.target.closest && ev.target.closest('#censorly-word, #censorly-submit')) return;
        input.blur();
      }, true);
    }

    // A guess or a hint: one request at a time, newer than any sync in flight.
    // onResult runs for a response the page can show; onDone always runs.
    function runMove(url, payload, onResult, onDone) {
      if (busy) return;
      busy = true;
      actorSyncGeneration += 1;
      hasLocalAction = true;
      postJson(url, payload, root)
        .then(function (data) {
          if (!handleReplayFlags(root, data)) onResult(data);
        })
        .catch(function (error) {
          var timedOut = !!(error && error.timedOut);
          setFeedback(root, timedOut ? 'Сервер не ответил, попробуйте ещё раз' : 'Сеть недоступна', 'error');
          // The server may still have taken the move: let a sync show it.
          if (timedOut) actorSyncPending = true;
        })
        .finally(function () {
          busy = false;
          if (actorSyncPending) syncActorState().catch(function () {});
          if (onDone) onDone();
        });
    }

    function showHintResult(data) {
      if (data.status === 'error') {
        setFeedback(root, data.error || 'Не удалось взять подсказку', 'error');
        return;
      }
      root.classList.remove('censorly--hint-pick');
      if (hintMode) hintMode.hidden = true;
      applyState(root, data);
      if (data.status === 'already_open') focusTokenIds(root, data.active_token_ids);
      var newly = data.newly_revealed || [];
      flashTokenIds(root, newly);
      scrollAfterGuess(root, newly.length ? newly : data.active_token_ids);
      if (data.status === 'already_open') {
        setFeedback(root, data.error || 'Это слово уже открыто', 'info', true);
      } else if (data.status !== 'won') {
        setFeedback(root, data.title_letter ? 'Открыта буква названия' : 'Подсказка открыта', '', true);
      }
    }

    // Show a guess result; return the tokens to scroll to once the keyboard
    // has settled, if there is something new to look at.
    function showGuessResult(data, word) {
      if (data.status === 'limit') {
        setFeedback(root, data.error || 'Попытки закончились', 'error');
        applyState(root, data);
        return null;
      }
      if (data.status === 'invalid' || data.status === 'duplicate' || data.status === 'initially_open' || data.status === 'error') {
        var feedbackKind = data.status === 'initially_open' ? 'info' : 'error';
        var feedbackText = guessFeedbackHelper.feedback(data, word);
        if (data.status === 'duplicate' && Number.isInteger(data.active_guess_index)) {
          feedbackText += ' (#' + (data.active_guess_index + 1) + ')';
        }
        setFeedback(root, feedbackText, feedbackKind, data.status !== 'error');
        if (data.status !== 'error' || hasRenderableState(data)) {
          applyState(root, data);
        }
        if (data.status === 'duplicate' && Number.isInteger(data.active_guess_index)) {
          focusGuess(root, data.active_guess_index, true);
          return guessTokenIds(root, data.active_guess_index);
        }
        return null;
      }
      // already_open adds no history row: keep the selection unless the
      // server names the guess that opened the word.
      if (data.status !== 'already_open' && Array.isArray(data.guesses) && data.guesses.length) {
        root.setAttribute('data-active-guess-index', String(data.guesses.length - 1));
      }
      applyState(root, data);
      var revealTokenIds = null;
      if (data.status === 'already_open') {
        if (Number.isInteger(data.active_guess_index)) {
          focusGuess(root, data.active_guess_index, true);
          revealTokenIds = Array.isArray(data.active_token_ids) && data.active_token_ids.length
            ? data.active_token_ids
            : guessTokenIds(root, data.active_guess_index);
        } else {
          focusTokenIds(root, data.active_token_ids);
          revealTokenIds = data.active_token_ids;
        }
      }
      var newly = data.newly_revealed || [];
      flashTokenIds(root, newly);
      if (newly.length) revealTokenIds = newly;
      if (data.status === 'hit') setFeedback(root, 'Есть совпадения: ' + (data.hits || 0), 'hit', true);
      else if (data.status === 'miss') setFeedback(root, 'Нет в тексте', 'error', true);
      else if (data.status === 'already_open') setFeedback(root, guessFeedbackHelper.feedback(data, word), '', true);
      return revealTokenIds;
    }

    if (hintBtn) {
      hintBtn.addEventListener('click', function () {
        var currentState = root._censorlyState || {};
        if (currentState.won || root.classList.contains('censorly--hint-pick')) {
          root.classList.remove('censorly--hint-pick');
          if (hintMode) hintMode.hidden = true;
          return;
        }
        var pickWord = function () {
          root.classList.add('censorly--hint-pick');
          if (hintMode) hintMode.hidden = false;
          setFeedback(root, 'Кликните скрытое слово (не из названия)', '');
        };
        if (!currentState.can_open_title_letter) {
          hintConfirm.open({ penalty: hintPenalty, pointsLeft: currentState.points, onConfirm: pickWord, trigger: hintBtn });
          return;
        }
        hintConfirm.open({
          title: 'Какую подсказку взять?',
          choices: [
            { label: 'Открыть слово в тексте', penalty: hintPenalty, onConfirm: pickWord },
            {
              label: 'Открыть букву названия',
              penalty: currentState.title_letter_penalty,
              onConfirm: function () {
                runMove(hintUrl, { title_letter: (Number(currentState.title_letters_taken) || 0) + 1 }, showHintResult);
              },
            },
          ],
          penalty: hintPenalty,
          pointsLeft: currentState.points,
          onConfirm: pickWord,
          trigger: hintBtn,
        });
      });
    }

    if (form) {
      form.addEventListener('submit', function (ev) {
        ev.preventDefault();
        if (!input || input.disabled) return;
        var word = (input.value || '').trim();
        if (!word) return;
        if (busy) {
          // The field holds the next word: keep it, say why Enter did nothing.
          setFeedback(root, 'Проверяем предыдущее слово…', 'info', true);
          return;
        }
        var submit = root.querySelector('#censorly-submit');
        var revealTokenIds = null;
        // No response (network, timeout) counts as an error: the word comes back.
        var outcome = 'error';
        setSubmitBusy(submit, true);
        setFeedback(root, '');
        // Empty the field now, not when the answer comes: the player may type
        // the next word meanwhile, and a late `value = ''` would wipe it (and
        // break an Android keyboard's composition mid-word).
        input.value = '';
        runMove(guessUrl, { word: word }, function (data) {
          outcome = (data && data.status) || 'error';
          root._censorlyLastGuess = {
            word: word, status: outcome, hits: data && data.hits, at: Date.now(),
          };
          revealTokenIds = showGuessResult(data, word);
        }, function () {
          setSubmitBusy(submit, false);
          var hasRevealToShow = !!(revealTokenIds && revealTokenIds.length);
          if (input && !input.disabled) {
            var restored = guessFeedbackHelper.restoreValue(outcome, input.value, word);
            if (restored !== null) input.value = restored;
            // Touch: a found word closes the keyboard so the opened text is
            // visible, unless the player already types the next word; a miss
            // keeps it up for the next attempt.
            if (isTouchDevice() && guessFeedbackHelper.shouldCloseKeyboard(hasRevealToShow, input.value)) {
              input.blur();
            } else {
              input.focus();
            }
          }
          if (hasRevealToShow) {
            afterKeyboardSettles(function () {
              scrollAfterGuess(root, revealTokenIds);
            });
          }
        });
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
}());
