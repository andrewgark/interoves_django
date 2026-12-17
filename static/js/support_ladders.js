/* Support console: Лесенки (see support_daily_console.js). */
(function () {
  'use strict';

  var DC = window.SupportDailyConsole;
  var esc = DC.esc;
  var $ = function (id) { return document.getElementById(id); };

  /* Players' votes on a clue: likes and dislikes, part of them for an earlier text. */
  function clueVotes(votes) {
    if (!votes || !(votes.likes || votes.dislikes)) return '';
    var tip = 'Оценки игроков: лайков ' + votes.likes + ', дизлайков ' + votes.dislikes;
    var old = (votes.old_likes || 0) + (votes.old_dislikes || 0);
    if (old) {
      tip += '. Из них за прежний текст подсказки: лайков ' + (votes.old_likes || 0) +
        ', дизлайков ' + (votes.old_dislikes || 0);
    }
    var bad = votes.dislikes >= 5 && votes.dislikes > votes.likes;
    return '<span class="ladder-clue-votes' + (bad ? ' ladder-clue-votes--bad' : '') + (old ? ' ladder-clue-votes--old' : '') +
      '" data-votes="' + esc(JSON.stringify(votes)) + '" data-tooltip="' + esc(tip) + '" tabindex="0">' +
      '<span class="ladder-clue-votes__up">▲' + votes.likes + '</span>' +
      '<span class="ladder-clue-votes__down">▼' + votes.dislikes + '</span>' +
    '</span>';
  }

  /* Word rows: word, emoji and the hint leading to the next word. */
  function renderWords(prefix, words, hints, emojis, votes) {
    var box = $(prefix + '-words');
    words = words && words.length ? words.slice() : ['', ''];
    while (words.length < 2) words.push('');
    hints = hints || [];
    emojis = emojis || [];
    votes = votes || [];
    box.innerHTML = words.map(function (word, i) {
      var hint = i < words.length - 1
        ? '<span class="ladder-hint-cell">' +
            '<input type="text" class="ladder-hint" placeholder="подсказка к следующему слову" value="' + esc(hints[i] || '') + '">' +
            clueVotes(votes[i]) +
          '</span>'
        : '<span class="support-hint">последнее слово</span>';
      return '<div class="support-ladder-word-row">' +
        '<span class="support-cell-mono">' + (i + 1) + '</span>' +
        '<input type="text" class="ladder-word" placeholder="СЛОВО" value="' + esc(word) + '" autocomplete="off">' +
        '<input type="text" class="ladder-emoji" placeholder="эмодзи" value="' + esc(emojis[i] || '') + '" maxlength="16" autocomplete="off" aria-label="Эмодзи строки ' + (i + 1) + '">' +
        hint +
        '<button type="button" class="new-btn new-btn--mini new-btn--ghost new-btn--icon" data-ladder-remove="' + i + '" data-tooltip="Удалить слово" aria-label="Удалить слово"' +
          (words.length <= 2 ? ' disabled' : '') + '>×</button>' +
      '</div>';
    }).join('');
  }

  function readWords(prefix) {
    var rows = Array.prototype.slice.call($(prefix + '-words').querySelectorAll('.support-ladder-word-row'));
    var out = { words: [], hints: [], emojis: [] };
    var votes = [];
    rows.forEach(function (row, i) {
      out.words.push(row.querySelector('.ladder-word').value.trim());
      out.emojis.push(row.querySelector('.ladder-emoji').value.trim());
      if (i < rows.length - 1) {
        out.hints.push(row.querySelector('.ladder-hint').value.trim());
        var badge = row.querySelector('.ladder-clue-votes');
        votes.push(badge ? JSON.parse(badge.getAttribute('data-votes')) : null);
      }
    });
    // Not sent to the server: only carries the votes across a re-render.
    Object.defineProperty(out, 'votes', { value: votes, enumerable: false });
    return out;
  }

  ['dc-edit', 'dc-offer'].forEach(function (prefix) {
    var box = $(prefix + '-words');
    box.addEventListener('click', function (event) {
      var button = event.target.closest('[data-ladder-remove]');
      if (!button || button.disabled) return;
      var cur = readWords(prefix);
      var index = parseInt(button.getAttribute('data-ladder-remove'), 10);
      if (cur.words.length <= 2) return;
      cur.words.splice(index, 1);
      cur.emojis.splice(index, 1);
      cur.hints.splice(Math.min(index, cur.hints.length - 1), 1);
      cur.votes.splice(Math.min(index, cur.votes.length - 1), 1);
      renderWords(prefix, cur.words, cur.hints, cur.emojis, cur.votes);
    });
  });
  document.querySelectorAll('[data-ladder-add]').forEach(function (button) {
    button.addEventListener('click', function () {
      var prefix = button.getAttribute('data-ladder-add');
      var cur = readWords(prefix);
      cur.words.push('');
      cur.hints.push('');
      cur.votes.push(null);
      renderWords(prefix, cur.words, cur.hints, cur.emojis, cur.votes);
    });
  });

  function fillContent(prefix, data) {
    $(prefix + '-intro').value = data.intro || '';
    $(prefix + '-author').value = data.author || '';
    $(prefix + '-mixed-script').checked = !!data.mixed_script;
    var important = $(prefix + '-intro-important');
    if (important) important.checked = !!data.intro_is_important;
    var title = $(prefix + '-title');
    if (title) title.value = data.title || '';
    renderWords(prefix, data.words, data.hints, data.emojis, data.hint_votes);
  }

  function readContent(prefix) {
    var body = readWords(prefix);
    body.intro = $(prefix + '-intro').value;
    body.author = $(prefix + '-author').value;
    body.mixed_script = $(prefix + '-mixed-script').checked;
    var important = $(prefix + '-intro-important');
    if (important) body.intro_is_important = important.checked;
    var title = $(prefix + '-title');
    if (title) body.title = title.value;
    return body;
  }

  var editor;
  var dc = DC.mount({
    item: {
      preview: function (row) { return esc(row.words_preview || ''); },
      meta: function (row) {
        var parts = [];
        if (row.author) parts.push(esc(row.author));
        parts.push(row.word_count + ' сл.');
        if (row.mixed_script) parts.push('<span class="support-ladder-item__mixed" data-tooltip="Разрешены и кириллица, и латиница">кир+лат</span>');
        if (row.intro_is_important) parts.push('<span class="support-ladder-item__mixed" data-tooltip="Важное замечание в тексте перед Лесенкой">⚠ важно</span>');
        return parts;
      },
    },
    onEdit: function (linkId, trigger, item) { editor.open(linkId, trigger, item); },
  });
  editor = DC.mountEditor(dc, {
    initialFocus: '#dc-edit-intro',
    publishedNote: 'уже вышла: правки увидят все',
    fill: function (item) { fillContent('dc-edit', item); },
    read: function () { return readContent('dc-edit'); },
  });
  DC.mountOffers(dc, {
    noun: 'Лесенку',
    modalTitle: function () { return 'Лесенка автора'; },
    title: function (offer) { return esc(offer.author || offer.user_name || 'Лесенка'); },
    preview: function (offer) { return esc(offer.words_preview || '') + (offer.word_count ? ', ' + offer.word_count + ' сл.' : ''); },
    fill: function (offer) { fillContent('dc-offer', offer); },
    read: function () { return readContent('dc-offer'); },
  });
})();
