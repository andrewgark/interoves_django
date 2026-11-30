/*
 * Support console: подсказки дня (адвент), как в Десяточке.
 *
 *   var hints = SupportDayHints.mount(document.getElementById('sd-hints'), {
 *     defaultPenalty: '0.5', dayPoints: 1, onChange: fn,
 *   });
 *   hints.set(item.hints);   // из detail
 *   hints.read();            // → [{key, id, desc, text, penalty, requires: [key]}]
 *
 * Порядок карточек задаёт номера. Зависимости хранятся ключами (h<id> у
 * сохранённых, n<k> у новых), поэтому переживают перестановку.
 */
(function (global) {
  'use strict';

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function pointsWord(raw) {
    var s = String(raw == null ? '' : raw).replace(',', '.');
    var n = Number(s);
    if (!isFinite(n)) return 'баллов';
    if (!Number.isInteger(n)) return 'балла';
    var mod10 = n % 10;
    var mod100 = n % 100;
    if (mod10 === 1 && mod100 !== 11) return 'балл';
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return 'балла';
    return 'баллов';
  }

  function playersWord(n) {
    var mod10 = n % 10;
    var mod100 = n % 100;
    if (mod10 === 1 && mod100 !== 11) return 'игрок';
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return 'игрока';
    return 'игроков';
  }

  function trimNumber(value) {
    return String(Math.round(value * 1000) / 1000);
  }

  function mount(root, opts) {
    if (!root) return null;
    opts = opts || {};
    var listEl = root.querySelector('[data-hints-list]');
    var emptyEl = root.querySelector('[data-hints-empty]');
    var totalEl = root.querySelector('[data-hints-total]');
    var chainBtn = root.querySelector('[data-hints-chain]');
    var addBtn = root.querySelector('[data-hints-add]');
    var dayPoints = Number(opts.dayPoints) || 0;
    var hints = [];
    var newSeq = 0;

    function byKey(key) {
      for (var i = 0; i < hints.length; i++) if (hints[i].key === key) return hints[i];
      return null;
    }

    function numberOf(key) {
      for (var i = 0; i < hints.length; i++) if (hints[i].key === key) return i + 1;
      return null;
    }

    function changed() {
      if (opts.onChange) opts.onChange();
    }

    function depsHtml(hint) {
      var others = hints.filter(function (other) { return other.key !== hint.key; });
      if (!others.length) return '';
      var chips = others.map(function (other) {
        var on = hint.requires.indexOf(other.key) !== -1;
        var label = '#' + numberOf(other.key) + (other.desc ? ' ' + other.desc : '');
        return '<button type="button" class="support-day-hint__dep' + (on ? ' is-on' : '') + '"' +
          ' data-hint-dep="' + esc(other.key) + '" aria-pressed="' + (on ? 'true' : 'false') + '">' +
          (on ? '<i class="ph ph-check" aria-hidden="true"></i> ' : '') + esc(label) + '</button>';
      }).join('');
      return '<div class="support-day-hint__deps" role="group" aria-label="Открывается только после">' +
        '<span class="support-day-hint__deps-label"><i class="ph ph-lock-simple" aria-hidden="true"></i> Только после</span>' +
        chips +
        (hint.requires.length ? '' : '<span class="support-day-hint__deps-free">пока открывается сразу</span>') +
        '</div>';
    }

    function gateNote(hint) {
      if (!hint.requires.length) return '';
      // Same words as the player's card (all_not_taken_required_hints).
      var numbers = hint.requires.map(numberOf).sort(function (a, b) { return a - b; });
      return 'Доступна только после ' + (numbers.length === 1 ? 'подсказки ' : 'подсказок ') + numbers.join(', ') + '.';
    }

    function cardHtml(hint, index) {
      var n = index + 1;
      var last = index === hints.length - 1;
      var taken = hint.taken
        ? '<span class="support-flag support-day-hint__taken" data-tooltip="Изменение штрафа пересчитает их результат">' +
          'взяли ' + hint.taken + ' ' + playersWord(hint.taken) + '</span>'
        : '';
      var penaltyWord = pointsWord(hint.penalty);
      return '<li class="support-day-hint" data-hint-key="' + esc(hint.key) + '">' +
        '<div class="support-day-hint__head">' +
          '<span class="support-day-hint__num" aria-label="Подсказка номер ' + n + '">#' + n + '</span>' +
          '<input type="text" class="support-day-hint__desc" data-hint-input="desc" maxlength="200"' +
            ' aria-label="Подпись подсказки #' + n + '" placeholder="Подпись, например «про картинку»"' +
            ' value="' + esc(hint.desc) + '">' +
          '<label class="support-day-hint__penalty" data-tooltip="Штраф за подсказку">' +
            '<span aria-hidden="true">−</span>' +
            '<input type="text" inputmode="decimal" data-hint-input="penalty" aria-label="Штраф подсказки #' + n + ', баллов"' +
              ' value="' + esc(hint.penalty) + '">' +
            '<span data-hint-penalty-word>' + penaltyWord + '</span>' +
          '</label>' +
          '<span class="support-day-hint__tools">' +
            '<button type="button" class="support-day-hint__tool" data-hint-move="-1"' + (index === 0 ? ' disabled' : '') +
              ' aria-label="Выше" data-tooltip="Выше"><i class="ph ph-arrow-up" aria-hidden="true"></i></button>' +
            '<button type="button" class="support-day-hint__tool" data-hint-move="1"' + (last ? ' disabled' : '') +
              ' aria-label="Ниже" data-tooltip="Ниже"><i class="ph ph-arrow-down" aria-hidden="true"></i></button>' +
            '<button type="button" class="support-day-hint__tool support-day-hint__tool--danger" data-hint-remove' +
              ' aria-label="Удалить подсказку #' + n + '" data-tooltip="Удалить"><i class="ph ph-x" aria-hidden="true"></i></button>' +
          '</span>' +
        '</div>' +
        '<textarea class="support-advent-code support-day-hint__text" data-hint-input="text" rows="3" spellcheck="false"' +
          ' aria-label="Текст подсказки #' + n + ' (HTML)" placeholder="Текст подсказки (HTML)">' + esc(hint.text) + '</textarea>' +
        '<div class="support-advent-media">' +
          '<button type="button" class="new-btn new-btn--mini new-btn--ghost" data-media-pick data-media-accept="image/*">' +
            '<i class="ph ph-image-square" aria-hidden="true"></i> Картинка</button>' +
          '<button type="button" class="new-btn new-btn--mini new-btn--ghost" data-media-pick data-media-accept="audio/*,.mp3">' +
            '<i class="ph ph-music-notes" aria-hidden="true"></i> Музыка (mp3)</button>' +
          '<span class="support-hint" data-media-status role="status"></span>' +
          taken +
        '</div>' +
        depsHtml(hint) +
        '<details class="support-advent-preview-wrap">' +
          '<summary class="support-hint">Как увидит игрок</summary>' +
          '<div class="support-day-hint__player new-hint">' +
            '<div class="new-hint__head"><strong data-hint-player-title></strong>' +
            '<span class="new-hint__penalty" data-hint-player-penalty></span></div>' +
            '<div class="new-login-hint new-hint-gate-note" data-hint-player-gate></div>' +
            '<div class="new-hint__text" data-hint-player-text></div>' +
          '</div>' +
        '</details>' +
      '</li>';
    }

    function fillPlayer(li, hint, n) {
      li.querySelector('[data-hint-player-title]').textContent =
        'Подсказка #' + n + (hint.desc ? ' (' + hint.desc + ')' : '');
      li.querySelector('[data-hint-player-penalty]').textContent = '−' + (hint.penalty || '0');
      var gate = li.querySelector('[data-hint-player-gate]');
      var note = gateNote(hint);
      gate.textContent = note;
      gate.hidden = !note;
      li.querySelector('[data-hint-player-text]').innerHTML = hint.text;
      var word = li.querySelector('[data-hint-penalty-word]');
      if (word) word.textContent = pointsWord(hint.penalty);
    }

    function renderTotal() {
      if (!totalEl) return;
      if (!hints.length) { totalEl.textContent = ''; return; }
      var sum = 0;
      var bad = false;
      hints.forEach(function (hint) {
        var value = Number(String(hint.penalty).replace(',', '.'));
        if (!isFinite(value) || String(hint.penalty).trim() === '') bad = true;
        else sum += value;
      });
      if (bad) { totalEl.textContent = 'Штраф каждой подсказки — число, 0 для бесплатной.'; return; }
      var text = 'Все подсказки вместе: −' + trimNumber(sum) + ' ' + pointsWord(trimNumber(sum));
      if (dayPoints) {
        text += ' из ' + dayPoints + ' ' + pointsWord(dayPoints) + ' за день';
        text += sum >= dayPoints ? '. Ниже нуля результат не опускается.' : '.';
      }
      totalEl.textContent = text;
    }

    function render() {
      var focused = document.activeElement;
      var focusKey = null;
      var focusInput = null;
      var caret = null;
      if (focused && listEl.contains(focused)) {
        var li = focused.closest('[data-hint-key]');
        focusKey = li && li.getAttribute('data-hint-key');
        focusInput = focused.getAttribute('data-hint-input') || focused.getAttribute('data-hint-move') ||
          (focused.hasAttribute('data-hint-dep') ? 'dep:' + focused.getAttribute('data-hint-dep') : null);
        caret = focused.selectionStart;
      }
      var openPreviews = {};
      listEl.querySelectorAll('[data-hint-key] details[open]').forEach(function (details) {
        openPreviews[details.closest('[data-hint-key]').getAttribute('data-hint-key')] = true;
      });
      listEl.innerHTML = hints.map(cardHtml).join('');
      listEl.querySelectorAll('[data-hint-key]').forEach(function (card) {
        if (openPreviews[card.getAttribute('data-hint-key')]) card.querySelector('details').open = true;
      });
      Array.prototype.forEach.call(listEl.children, function (li, index) { fillPlayer(li, hints[index], index + 1); });
      emptyEl.hidden = hints.length > 0;
      if (chainBtn) chainBtn.hidden = hints.length < 2;
      renderTotal();
      if (focusKey && focusInput) {
        var card = listEl.querySelector('[data-hint-key="' + focusKey + '"]');
        var target = null;
        if (card) {
          if (focusInput.indexOf('dep:') === 0) {
            target = card.querySelector('[data-hint-dep="' + focusInput.slice(4) + '"]');
          } else {
            target = card.querySelector('[data-hint-input="' + focusInput + '"]') ||
              card.querySelector('[data-hint-move="' + focusInput + '"]:not([disabled])') ||
              card.querySelector('[data-hint-move]:not([disabled])');
          }
        }
        if (target) {
          target.focus();
          if (caret != null && target.setSelectionRange) {
            try { target.setSelectionRange(caret, caret); } catch (err) { /* number inputs */ }
          }
        }
      }
    }

    function hintFor(el) {
      var li = el.closest('[data-hint-key]');
      return li ? byKey(li.getAttribute('data-hint-key')) : null;
    }

    listEl.addEventListener('input', function (event) {
      var field = event.target.getAttribute('data-hint-input');
      var hint = field && hintFor(event.target);
      if (!hint) return;
      hint[field] = event.target.value;
      var li = event.target.closest('[data-hint-key]');
      fillPlayer(li, hint, numberOf(hint.key));
      if (field === 'desc') {
        // Chips of the other cards name this hint by its caption.
        listEl.querySelectorAll('[data-hint-dep="' + hint.key + '"]').forEach(function (chip) {
          var on = chip.classList.contains('is-on');
          chip.innerHTML = (on ? '<i class="ph ph-check" aria-hidden="true"></i> ' : '') +
            esc('#' + numberOf(hint.key) + (hint.desc ? ' ' + hint.desc : ''));
        });
      }
      if (field === 'penalty') renderTotal();
      changed();
    });

    listEl.addEventListener('click', function (event) {
      var button = event.target.closest('button');
      if (!button || !listEl.contains(button)) return;
      var hint = hintFor(button);
      if (!hint) return;
      var index = hints.indexOf(hint);
      if (button.hasAttribute('data-hint-move')) {
        var to = index + Number(button.getAttribute('data-hint-move'));
        if (to < 0 || to >= hints.length) return;
        hints.splice(index, 1);
        hints.splice(to, 0, hint);
        render();
        changed();
      } else if (button.hasAttribute('data-hint-remove')) {
        var n = index + 1;
        var dependants = hints.filter(function (other) { return other.requires.indexOf(hint.key) !== -1; });
        var lines = ['Удалить подсказку #' + n + (hint.desc ? ' «' + hint.desc + '»' : '') + '?'];
        if (hint.taken) {
          lines.push('Её уже взяли ' + hint.taken + ' ' + playersWord(hint.taken) +
            ': штраф у них пропадёт после сохранения.');
        }
        if (dependants.length) {
          lines.push('От неё зависят ' + dependants.map(function (d) { return '#' + numberOf(d.key); }).join(', ') +
            ': они станут доступны без неё.');
        }
        if ((hint.taken || dependants.length || hint.text) && !global.confirm(lines.join('\n'))) return;
        hints.splice(index, 1);
        dependants.forEach(function (other) {
          other.requires = other.requires.filter(function (key) { return key !== hint.key; });
        });
        render();
        changed();
      } else if (button.hasAttribute('data-hint-dep')) {
        var key = button.getAttribute('data-hint-dep');
        var at = hint.requires.indexOf(key);
        if (at === -1) hint.requires.push(key);
        else hint.requires.splice(at, 1);
        render();
        changed();
      }
    });

    addBtn.addEventListener('click', function () {
      newSeq += 1;
      var previous = hints[hints.length - 1];
      var hint = {
        key: 'n' + newSeq,
        id: null,
        desc: '',
        text: '',
        penalty: previous ? previous.penalty : String(opts.defaultPenalty || '0'),
        requires: [],
        taken: 0,
      };
      hints.push(hint);
      render();
      var card = listEl.querySelector('[data-hint-key="' + hint.key + '"]');
      if (card) {
        card.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        card.querySelector('[data-hint-input="desc"]').focus();
      }
      changed();
    });

    if (chainBtn) {
      chainBtn.addEventListener('click', function () {
        hints.forEach(function (hint, index) {
          hint.requires = index ? [hints[index - 1].key] : [];
        });
        render();
        changed();
      });
    }

    return {
      set: function (items) {
        newSeq = 0;
        // Another day: its new hints reuse keys n1, n2…, so drop the old cards first.
        listEl.innerHTML = '';
        hints = (items || []).map(function (item) {
          return {
            key: item.key,
            id: item.id,
            desc: item.desc || '',
            text: item.text || '',
            penalty: item.penalty == null ? '0' : String(item.penalty),
            requires: (item.requires || []).slice(),
            taken: item.taken || 0,
          };
        });
        render();
      },
      read: function () {
        return hints.map(function (hint) {
          return {
            key: hint.key,
            id: hint.id,
            desc: hint.desc,
            text: hint.text,
            penalty: String(hint.penalty).trim(),
            requires: hint.requires.slice(),
          };
        });
      },
      // For the media picker: the hint card's textarea and status.
      mediaTarget: function (pick) {
        var li = pick.closest('[data-hint-key]');
        if (!li) return null;
        return {
          textarea: li.querySelector('[data-hint-input="text"]'),
          status: li.querySelector('[data-media-status]'),
        };
      },
    };
  }

  global.SupportDayHints = { mount: mount };
})(window);
