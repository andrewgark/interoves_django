/*
 * Salad: likes and dislikes of found answers.
 *
 * With a mouse the two arrows beside an answer vote at once. On a touch screen
 * they are too small to hit, so a tap on the counts opens the same two as large
 * buttons. The server draws the arrows only for answers it has credited.
 */
(function (global) {
  'use strict';

  var doc = global.document;
  var inFlight = Object.create(null);
  var pop = null;
  var opener = null;

  function isTouch() {
    return !!(global.matchMedia && global.matchMedia('(pointer: coarse)').matches);
  }

  function place(vote) {
    var root = vote.closest('[data-word-salad-root]');
    var row = vote.closest('.new-word-salad__word');
    var url = root && root.getAttribute('data-word-like-url');
    var word = row && row.getAttribute('data-word-normalized');
    return url && word ? { url: url, word: word } : null;
  }

  // The card may have been swapped since the click: find the votes again.
  function votesOf(target) {
    return Array.prototype.filter.call(doc.querySelectorAll('[data-word-vote]'), function (vote) {
      var other = place(vote);
      return other && other.url === target.url && other.word === target.word;
    });
  }

  function apply(vote, data) {
    vote.querySelectorAll('[data-word-vote-side]').forEach(function (button) {
      var up = button.getAttribute('data-word-vote-side') === 'up';
      var n = (up ? data.likes : data.dislikes) || 0;
      button.classList.toggle('is-active', !!(up ? data.liked : data.disliked));
      button.querySelector('.new-vote__count').textContent = String(n);
      button.setAttribute('aria-label', (up ? 'Хорошее слово, лайков: ' : 'Плохое слово, дизлайков: ') + n);
    });
    vote.classList.toggle('is-empty', !data.likes && !data.dislikes);
  }

  function setBusy(target, busy) {
    votesOf(target).forEach(function (vote) {
      vote.querySelectorAll('button').forEach(function (button) { button.disabled = busy; });
    });
  }

  function showFailure(target, side) {
    votesOf(target).forEach(function (vote) {
      var button = vote.querySelector('[data-word-vote-side="' + side + '"]');
      if (!button) return;
      var tip = button.getAttribute('data-tooltip');
      button.classList.add('is-failed');
      button.setAttribute('data-tooltip', 'Не удалось сохранить');
      global.setTimeout(function () {
        button.classList.remove('is-failed');
        if (tip) button.setAttribute('data-tooltip', tip);
        else button.removeAttribute('data-tooltip');
      }, 2000);
    });
  }

  function send(target, side, remove) {
    var key = target.url + ' ' + target.word;
    if (inFlight[key] || !global.interovesPostReaction) return;
    inFlight[key] = true;
    setBusy(target, true);
    var delta = remove ? -1 : 1;
    global.interovesPostReaction(
      target.url, side === 'up' ? delta : 0, side === 'down' ? delta : 0, { word: target.word }
    ).then(function (data) {
      votesOf(target).forEach(function (vote) { apply(vote, data); });
      if (global.InterovesVoteStack) global.InterovesVoteStack.refresh();
    }).catch(function () {
      showFailure(target, side);
    }).then(function () {
      delete inFlight[key];
      setBusy(target, false);
    });
  }

  function close(returnFocus) {
    if (!pop) return;
    pop.remove();
    pop = null;
    if (returnFocus && opener && opener.isConnected) opener.focus();
    opener = null;
  }

  function open(vote, target, from) {
    close(false);
    opener = from;
    pop = doc.createElement('div');
    pop.className = 'new-word-vote-pop';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Оценка слова ' + target.word);
    var title = doc.createElement('div');
    title.className = 'new-word-vote-pop__word';
    var mask = vote.closest('.new-word-salad__word').querySelector('.new-word-salad__mask');
    title.textContent = mask ? mask.textContent.trim() : target.word;
    var big = doc.createElement('div');
    big.className = 'new-vote new-word-vote-pop__sides';
    big.setAttribute('data-lead', vote.getAttribute('data-lead') || 'none');
    vote.querySelectorAll('[data-word-vote-side]').forEach(function (button) {
      var copy = button.cloneNode(true);
      copy.removeAttribute('data-tooltip');
      big.appendChild(copy);
    });
    pop.appendChild(title);
    pop.appendChild(big);
    pop._target = target;
    doc.body.appendChild(pop);
    var anchor = vote.getBoundingClientRect();
    var box = pop.getBoundingClientRect();
    var left = anchor.left + anchor.width / 2 - box.width / 2;
    left = Math.max(8, Math.min(doc.documentElement.clientWidth - box.width - 8, left));
    var nav = doc.querySelector('.new-nav');
    var top = anchor.top - box.height - 8;
    if (top < (nav ? Math.max(0, nav.getBoundingClientRect().bottom) : 0) + 4) top = anchor.bottom + 8;
    pop.style.left = left + global.scrollX + 'px';
    pop.style.top = top + global.scrollY + 'px';
    big.querySelector('button').focus({ preventScroll: true });
  }

  // A tap opens the large buttons; the arrows' own hints would cover them.
  doc.addEventListener('pointerdown', function (event) {
    var vote = event.pointerType === 'touch' && event.target.closest && event.target.closest('[data-word-vote]');
    if (!vote || !isTouch()) return;
    vote.querySelectorAll('button[data-tooltip]').forEach(function (button) {
      button.removeAttribute('data-tooltip');
    });
  }, true);

  doc.addEventListener('click', function (event) {
    var at = event.target;
    if (!at || !at.closest) return;
    var button = at.closest('[data-word-vote-side]');
    if (pop && pop.contains(at)) {
      if (!button) return;
      var chosen = pop._target;
      close(true);
      send(chosen, button.getAttribute('data-word-vote-side'), button.classList.contains('is-active'));
      return;
    }
    var vote = at.closest('[data-word-vote]');
    var wasOpenFor = pop && vote && opener && vote.contains(opener);
    close(false);
    if (!vote || wasOpenFor) return;
    var first = vote.querySelector('[data-word-vote-side]');
    var target = first && place(vote);
    if (!target) return;
    event.preventDefault();
    if (isTouch()) {
      if (!first.disabled) open(vote, target, button || first);
    } else if (button) {
      send(target, button.getAttribute('data-word-vote-side'), button.classList.contains('is-active'));
    }
  });

  doc.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && pop) close(true);
  });
  global.addEventListener('resize', function () { close(false); });
})(window);
