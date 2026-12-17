(function (global) {
  'use strict';

  var LETTER_RE = /[А-ЯЁA-Z0-9]/g;
  var CELL_COUNT = 16;

  function normalizeLetter(value) {
    var letters = String(value || '').toUpperCase().replace(/Ё/g, 'Е').match(LETTER_RE);
    return letters && letters.length ? letters[0].replace('Ё', 'Е') : '';
  }

  function normalizeWord(value) {
    return String(value || '').toUpperCase().replace(/Ё/g, 'Е').replace(/[^А-ЯA-Z0-9]/g, '');
  }

  /*
   * The letters a cell's input event leaves to place from that cell on. A cell
   * holds one letter but takes more: on a phone the tap puts the caret after
   * the old letter (the select() on focus does not survive it), so with
   * maxlength=1 a filled cell refused every new letter and only Backspace
   * worked. What the player typed (event data) replaces the old letter; a
   * fast keyboard or a whole composed word spreads over the next cells.
   */
  function typedLetters(value, data) {
    var all = normalizeWord(value);
    var typed = normalizeWord(data);
    if (all.length > 1 && typed) return typed.split('');
    return all.split('');
  }

  function parseGrid(value) {
    var cells;
    if (Array.isArray(value)) {
      cells = value.map(function (cell) { return normalizeLetter(cell); });
    } else {
      cells = (String(value || '').toUpperCase().replace(/Ё/g, 'Е').match(LETTER_RE) || [])
        .map(function (ch) { return ch.replace('Ё', 'Е'); });
    }
    var result = [];
    var i;
    for (i = 0; i < CELL_COUNT; i += 1) {
      result.push(cells[i] || '');
    }
    return result;
  }

  function formatGridText(grid) {
    var cells = parseGrid(grid);
    var rows = [];
    var row;
    for (row = 0; row < 4; row += 1) {
      rows.push(cells.slice(row * 4, row * 4 + 4).join(' '));
    }
    return rows.join('\n');
  }

  function transformGrid(grid, operation) {
    var source = parseGrid(grid);
    var result = Array.from({ length: CELL_COUNT }, function () { return ''; });
    var row;
    var col;
    var targetRow;
    var targetCol;
    for (row = 0; row < 4; row += 1) {
      for (col = 0; col < 4; col += 1) {
        targetRow = row;
        targetCol = col;
        if (operation === 'rotate-counterclockwise') {
          targetRow = 3 - col;
          targetCol = row;
        } else if (operation === 'rotate-clockwise') {
          targetRow = col;
          targetCol = 3 - row;
        } else if (operation === 'flip-horizontal') {
          targetCol = 3 - col;
        } else if (operation === 'flip-vertical') {
          targetRow = 3 - row;
        }
        result[targetRow * 4 + targetCol] = source[row * 4 + col];
      }
    }
    return result;
  }

  function parseWords(value) {
    if (Array.isArray(value)) {
      return value.map(function (word) { return String(word || '').trim(); }).filter(Boolean);
    }
    return String(value || '').split(/\r?\n/).map(function (line) {
      return line.trim();
    }).filter(Boolean);
  }

  function neighbours(index) {
    var row = Math.floor(index / 4);
    var col = index % 4;
    var result = [];
    var other;
    for (other = 0; other < CELL_COUNT; other += 1) {
      if (other === index) continue;
      var otherRow = Math.floor(other / 4);
      var otherCol = other % 4;
      if (Math.max(Math.abs(row - otherRow), Math.abs(col - otherCol)) <= 1) {
        result.push(other);
      }
    }
    return result;
  }

  function findPaths(grid, word, active, limit) {
    var target = normalizeWord(word);
    var activeSet = {};
    var source = active == null ? Array.from({ length: CELL_COUNT }, function (_, i) { return i; }) : active;
    source.forEach(function (index) { activeSet[index] = true; });
    var result = [];
    limit = limit == null ? 1 : limit;

    function visit(index, position, used, path) {
      if (result.length >= limit) return;
      if (grid[index] !== target[position]) return;
      used = used.concat([index]);
      path = path.concat([index]);
      if (position === target.length - 1) {
        result.push(path);
        return;
      }
      neighbours(index).forEach(function (nxt) {
        if (activeSet[nxt] && used.indexOf(nxt) === -1) {
          visit(nxt, position + 1, used, path);
        }
      });
    }

    if (!target) return result;
    Object.keys(activeSet).map(Number).sort(function (a, b) { return a - b; }).forEach(function (index) {
      if (result.length < limit) visit(index, 0, [], []);
    });
    return result;
  }

  function allWordsSolvable(grid, words, active) {
    return words.every(function (word) {
      return findPaths(grid, word, active, 1).length > 0;
    });
  }

  function validateLive(gridValue, wordsValue, rareWordsValue, nearWordsValue) {
    var grid = parseGrid(gridValue);
    var words = parseWords(wordsValue);
    var errors = [];
    var missingWords = [];
    var removableCells = [];
    if (grid.some(function (cell) { return !cell; })) {
      errors.push('Сетка должна содержать ровно 16 букв (4×4).');
      return { ok: false, errors: errors, missingWords: missingWords, removableCells: removableCells };
    }
    if (!words.length) {
      errors.push('Добавьте хотя бы одно слово.');
      return { ok: false, errors: errors, missingWords: missingWords, removableCells: removableCells };
    }
    var normalized = words.map(normalizeWord);
    if (normalized.some(function (word) { return !word; })) {
      errors.push('Каждая строка слов должна содержать буквы или цифры.');
      return { ok: false, errors: errors, missingWords: missingWords, removableCells: removableCells };
    }
    if (new Set(normalized).size !== normalized.length) {
      errors.push('Загаданные слова не должны повторяться.');
      return { ok: false, errors: errors, missingWords: missingWords, removableCells: removableCells };
    }
    words.forEach(function (word) {
      if (!findPaths(grid, word, null, 1).length) missingWords.push(word);
    });
    if (missingWords.length) {
      errors.push('Для каждого слова должна существовать хотя бы одна дорожка.');
    }
    var cell;
    for (cell = 0; cell < CELL_COUNT; cell += 1) {
      var active = [];
      var other;
      for (other = 0; other < CELL_COUNT; other += 1) {
        if (other !== cell) active.push(other);
      }
      if (allWordsSolvable(grid, words, active)) removableCells.push(cell);
    }
    if (removableCells.length) {
      errors.push('Букву в клетке ' + (removableCells[0] + 1) + ' можно убрать уже в начальной сетке.');
    }
    // Optional side words: rare finds and near-answers share the same checks.
    function checkSideWords(value, text) {
      var side = parseWords(value);
      var sideNormalized = side.map(normalizeWord);
      if (sideNormalized.some(function (word) { return !word; })) {
        errors.push(text.blankLine);
        return [];
      }
      if (new Set(sideNormalized).size !== sideNormalized.length) {
        errors.push(text.duplicate);
        return [];
      }
      var overlap = sideNormalized.filter(function (word) { return normalized.indexOf(word) >= 0; });
      if (overlap.length) {
        errors.push(text.overlap + overlap.join(', ') + '.');
      }
      var missingSide = [];
      side.forEach(function (word) {
        if (!findPaths(grid, word, null, 1).length) missingSide.push(word);
      });
      if (missingSide.length) {
        errors.push(text.missing);
        missingWords = missingWords.concat(missingSide);
      }
      return sideNormalized;
    }
    var rareNormalized = checkSideWords(rareWordsValue, {
      blankLine: 'Каждая строка находок вне зачёта должна содержать буквы или цифры.',
      duplicate: 'Находки вне зачёта не должны повторяться.',
      overlap: 'Находка вне зачёта не должна совпадать с ответом: ',
      missing: 'Каждую находку вне зачёта должно быть можно собрать на сетке.'
    });
    var nearNormalized = checkSideWords(nearWordsValue, {
      blankLine: 'Каждая строка «Почти ответов» должна содержать буквы или цифры.',
      duplicate: 'Слова «Почти ответ» не должны повторяться.',
      overlap: 'Слово «Почти ответ» не должно совпадать с обязательным ответом: ',
      missing: 'Для каждого слова «Почти ответ» должна существовать хотя бы одна дорожка.'
    });
    var bothSides = nearNormalized.filter(function (word) { return rareNormalized.indexOf(word) >= 0; });
    if (bothSides.length) {
      errors.push('Слово не может быть одновременно находкой вне зачёта и «Почти ответом»: ' + bothSides.join(', ') + '.');
    }
    return {
      ok: !errors.length,
      errors: errors,
      missingWords: missingWords,
      removableCells: removableCells
    };
  }

  function mount(host, options) {
    options = options || {};
    if (!host) return null;
    host.innerHTML = '';
    host.classList.add('ws-grid-editor');
    var cells = parseGrid(options.grid);
    var inputs = [];
    var destroyed = false;
    var transformButtons = [];
    var row;
    var board = document.createElement('div');
    board.className = 'ws-grid-editor__board';
    host.appendChild(board);
    for (row = 0; row < 4; row += 1) {
      var rowEl = document.createElement('div');
      rowEl.className = 'ws-grid-editor__row';
      var col;
      for (col = 0; col < 4; col += 1) {
        var index = row * 4 + col;
        var input = document.createElement('input');
        input.type = 'text';
        input.autocomplete = 'off';
        input.spellcheck = false;
        input.autocapitalize = 'characters';
        input.inputMode = 'text';
        input.className = 'ws-grid-editor__cell';
        input.setAttribute('aria-label', 'Клетка ' + (index + 1));
        input.value = cells[index] || '';
        input.dataset.index = String(index);
        rowEl.appendChild(input);
        inputs.push(input);
      }
      board.appendChild(rowEl);
    }

    var toolbar = document.createElement('div');
    toolbar.className = 'ws-grid-editor__controls';
    toolbar.setAttribute('role', 'toolbar');
    toolbar.setAttribute('aria-label', 'Преобразования сетки');
    [
      ['rotate-clockwise', 'ph-arrow-clockwise', 'Повернуть по часовой стрелке'],
      ['rotate-counterclockwise', 'ph-arrow-counter-clockwise', 'Повернуть против часовой стрелки'],
      ['flip-horizontal', 'ph-arrows-left-right', 'Отразить горизонтально'],
      ['flip-vertical', 'ph-arrows-down-up', 'Отразить вертикально']
    ].forEach(function (control) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'ws-grid-editor__control';
      button.dataset.operation = control[0];
      button.title = control[2];
      button.setAttribute('aria-label', control[2]);
      button.innerHTML = '<i class="ph ' + control[1] + '" aria-hidden="true"></i>';
      button.addEventListener('click', function () {
        writeGrid(transformGrid(readGrid(), control[0]));
        emitChange();
      });
      toolbar.appendChild(button);
      transformButtons.push(button);
    });
    host.appendChild(toolbar);

    function readGrid() {
      return inputs.map(function (input) { return normalizeLetter(input.value); });
    }

    function writeGrid(next) {
      parseGrid(next).forEach(function (letter, index) {
        inputs[index].value = letter;
      });
    }

    function emitChange() {
      if (destroyed || typeof options.onChange !== 'function') return;
      options.onChange(readGrid(), formatGridText(readGrid()));
    }

    function focusIndex(index) {
      if (index < 0 || index >= inputs.length) return;
      inputs[index].focus();
      inputs[index].select();
    }

    // Puts the letters typed into a cell there and into the cells after it.
    function commitCell(input, data) {
      var index = Number(input.dataset.index);
      var letters = typedLetters(input.value, data).slice(0, CELL_COUNT - index);
      if (letters.length <= 1) {
        input.value = letters[0] || '';
      } else {
        var next = readGrid();
        letters.forEach(function (ch, offset) { next[index + offset] = ch; });
        writeGrid(next);
      }
      return letters.length ? Math.min(index + letters.length, CELL_COUNT - 1) : null;
    }

    // Composition state per editor: an Android keyboard composes even single
    // letters, and rewriting a field mid-composition breaks it.
    var composing = false;

    function onInput(event) {
      var input = event.target;
      // Leave a composing cell alone, focus included: moving on mid-composition
      // commits the letter here and the keyboard types it again in the next
      // cell. compositionend places the letters and moves on.
      if (composing || (event && event.isComposing)) return;
      moveAfter(input, commitCell(input, event && event.data));
      emitChange();
    }

    // On to the cell after the placed letters, if the player is still here.
    function moveAfter(input, target) {
      var index = Number(input.dataset.index);
      if (target === null || target === index) return;
      if (document.activeElement !== input) return;
      focusIndex(target);
    }

    function onCompositionStart() {
      composing = true;
    }

    function onCompositionEnd(event) {
      composing = false;
      var input = event.target;
      moveAfter(input, commitCell(input, event && event.data));
      emitChange();
    }

    function onKeydown(event) {
      var input = event.target;
      var index = Number(input.dataset.index);
      if (event.key === 'Backspace' && !input.value && index > 0) {
        event.preventDefault();
        inputs[index - 1].value = '';
        focusIndex(index - 1);
        emitChange();
        return;
      }
      if (event.key === 'ArrowLeft') {
        event.preventDefault();
        focusIndex(index - 1);
      } else if (event.key === 'ArrowRight') {
        event.preventDefault();
        focusIndex(index + 1);
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        focusIndex(index - 4);
      } else if (event.key === 'ArrowDown') {
        event.preventDefault();
        focusIndex(index + 4);
      }
    }

    function onPaste(event) {
      var text = (event.clipboardData && event.clipboardData.getData('text')) || '';
      var letters = (String(text).toUpperCase().replace(/Ё/g, 'Е').match(LETTER_RE) || [])
        .map(function (ch) { return ch.replace('Ё', 'Е'); });
      if (!letters.length) return;
      event.preventDefault();
      var start = Number(event.target.dataset.index) || 0;
      if (letters.length >= CELL_COUNT && start === 0) {
        writeGrid(letters.slice(0, CELL_COUNT));
        focusIndex(CELL_COUNT - 1);
      } else {
        var next = readGrid();
        letters.slice(0, CELL_COUNT - start).forEach(function (ch, offset) {
          next[start + offset] = ch;
        });
        writeGrid(next);
        focusIndex(Math.min(start + letters.length, CELL_COUNT - 1));
      }
      emitChange();
    }

    function onFocus(event) {
      event.target.select();
    }

    inputs.forEach(function (input) {
      input.addEventListener('input', onInput);
      input.addEventListener('compositionstart', onCompositionStart);
      input.addEventListener('compositionend', onCompositionEnd);
      input.addEventListener('keydown', onKeydown);
      input.addEventListener('paste', onPaste);
      input.addEventListener('focus', onFocus);
    });

    return {
      getGrid: readGrid,
      getGridText: function () { return formatGridText(readGrid()); },
      setGrid: function (value) {
        writeGrid(value);
        emitChange();
      },
      highlightRemovable: function (indexes) {
        var marked = {};
        (indexes || []).forEach(function (index) { marked[index] = true; });
        inputs.forEach(function (input, index) {
          input.classList.toggle('is-removable', !!marked[index]);
        });
      },
      setDisabled: function (value) {
        inputs.forEach(function (input) { input.disabled = !!value; });
        transformButtons.forEach(function (button) { button.disabled = !!value; });
      },
      destroy: function () {
        destroyed = true;
        inputs.forEach(function (input) {
          input.removeEventListener('input', onInput);
          input.removeEventListener('compositionstart', onCompositionStart);
          input.removeEventListener('compositionend', onCompositionEnd);
          input.removeEventListener('keydown', onKeydown);
          input.removeEventListener('paste', onPaste);
          input.removeEventListener('focus', onFocus);
        });
        host.innerHTML = '';
      }
    };
  }

  // «Почти ответ» candidates: forms of the answers that the grid lets a player
  // trace. The server lemmatizes; this shows them as buttons that append a
  // form to the near-answers field and fire its input event, so validation and
  // autosave run as after typing.
  //   opts.nearField    the near-answers textarea
  //   opts.readPayload  () -> {grid_text, words_text, rare_words_text, near_words_text}
  //   opts.request      (payload) -> Promise of {ok, candidates: [{word, answer}]}
  function mountNearSuggestions(host, opts) {
    var timer = 0;
    var sequence = 0;
    var lastKey = '';

    function render(candidates) {
      host.textContent = '';
      host.hidden = !candidates.length;
      if (!candidates.length) return;
      var label = document.createElement('span');
      label.className = 'ws-near-suggest__label';
      label.textContent = 'Другие формы ответов есть на сетке. Добавить в «Почти ответ»?';
      host.appendChild(label);
      candidates.forEach(function (candidate) {
        var button = document.createElement('button');
        button.type = 'button';
        button.className = 'new-btn new-btn--mini new-btn--ghost ws-near-suggest__word';
        button.textContent = '+ ' + candidate.word;
        var source = document.createElement('small');
        source.textContent = ' ← ' + candidate.answer;
        button.appendChild(source);
        button.addEventListener('click', function () { add(candidate.word); });
        host.appendChild(button);
      });
    }

    function add(word) {
      var field = opts.nearField;
      if (!field || field.disabled) return;
      var value = field.value.replace(/\s+$/, '');
      field.value = value ? value + '\n' + word : word;
      field.dispatchEvent(new Event('input', { bubbles: true }));
      refresh(true);
    }

    function load() {
      if (opts.nearField && opts.nearField.disabled) {
        // A sent offer is read-only: nothing to add to.
        lastKey = '';
        render([]);
        return;
      }
      var payload = opts.readPayload();
      var key = JSON.stringify(payload);
      if (key === lastKey) return;
      lastKey = key;
      var current = ++sequence;
      Promise.resolve(opts.request(payload)).then(function (data) {
        if (current !== sequence) return;
        render(data && data.ok && Array.isArray(data.candidates) ? data.candidates : []);
      }).catch(function () {
        if (current === sequence) render([]);
      });
    }

    function refresh(now) {
      window.clearTimeout(timer);
      if (now) {
        load();
        return;
      }
      timer = window.setTimeout(load, 400);
    }

    host.hidden = true;
    return {
      refresh: refresh,
      clear: function () {
        window.clearTimeout(timer);
        sequence += 1;
        lastKey = '';
        render([]);
      }
    };
  }

  global.WordSaladGridEditor = {
    mount: mount,
    mountNearSuggestions: mountNearSuggestions,
    validateLive: validateLive,
    parseGrid: parseGrid,
    parseWords: parseWords,
    formatGridText: formatGridText,
    transformGrid: transformGrid,
    findPaths: findPaths,
    normalizeWord: normalizeWord,
    typedLetters: typedLetters
  };
})(typeof window !== 'undefined' ? window : global);
