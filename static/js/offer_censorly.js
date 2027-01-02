(function () {
  'use strict';
  var config = document.getElementById('censorly-offer-config');
  var input = document.getElementById('censorly-wiki-title');
  if (!config || !input) return;

  var offers = JSON.parse(document.getElementById('censorly-offers-bootstrap').textContent || '[]');
  var suggestions = document.getElementById('censorly-wiki-suggestions');
  var offerList = document.getElementById('censorly-offer-list');
  var status = document.getElementById('censorly-create-status');
  var submit = document.getElementById('censorly-create-submit');
  var comment = document.getElementById('censorly-offer-comment');
  var timer = null;
  var controller = null;
  var busy = false;
  var activeIndex = -1;
  // Что известно про статьи из подсказок: {название: {text, short, url, blocks}}.
  var notes = {};
  var nothingFound = '';

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
      return {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[ch];
    });
  }
  function csrf() {
    var token = document.querySelector('input[name=csrfmiddlewaretoken]');
    return token ? token.value : '';
  }
  function requestJson(url, options) {
    options = options || {};
    return fetch(url, Object.assign({credentials: 'same-origin'}, options)).then(function (response) {
      return response.json().then(function (data) {
        if (!response.ok || !data || data.ok === false) throw new Error((data && data.error) || ('HTTP ' + response.status));
        return data;
      });
    });
  }
  function setStatus(message, isError) {
    status.textContent = message || '';
    status.classList.toggle('new-field-error', !!isError);
  }
  function showNote(note) {
    setStatus(note ? note.text : nothingFound, !!(note && note.blocks));
    if (note && note.url) {
      status.insertAdjacentHTML('beforeend', ' <a href="' + esc(note.url) + '" target="_blank" rel="noopener">Открыть</a>');
    }
  }
  function closeSuggestions() {
    suggestions.hidden = true;
    suggestions.innerHTML = '';
    input.setAttribute('aria-expanded', 'false');
    activeIndex = -1;
  }
  function selectTitle(title) {
    input.value = title;
    closeSuggestions();
    var note = notes[title];
    submit.disabled = !title.trim() || busy || !!(note && note.blocks);
    showNote(note);
    input.focus();
  }
  function showSuggestions(titles) {
    if (!titles.length) {
      closeSuggestions();
      return;
    }
    suggestions.innerHTML = titles.map(function (title, index) {
      return '<button type="button" role="option" aria-selected="false" class="support-ladder-item support-censorly-suggestion" data-title-index="' + index + '" data-title="' + esc(title) + '">' + esc(title) +
        (notes[title] ? ' <span class="support-flag">' + esc(notes[title].short) + '</span>' : '') + '</button>';
    }).join('');
    suggestions.hidden = false;
    input.setAttribute('aria-expanded', 'true');
  }
  function markActive(index) {
    var options = suggestions.querySelectorAll('[role="option"]');
    if (!options.length) return;
    activeIndex = (index + options.length) % options.length;
    options.forEach(function (option, i) {
      option.setAttribute('aria-selected', i === activeIndex ? 'true' : 'false');
    });
    options[activeIndex].scrollIntoView({block: 'nearest'});
  }
  function search() {
    var query = input.value.trim();
    if (query.length < 2) {
      closeSuggestions();
      return;
    }
    if (controller) controller.abort();
    controller = new AbortController();
    var url = new URL(config.dataset.suggestUrl, window.location.href);
    url.searchParams.set('q', query);
    requestJson(url.toString(), {signal: controller.signal})
      .then(function (data) {
        if (input.value.trim() !== query) return;
        notes = data.notes || {};
        nothingFound = data.nothing_found || '';
        showSuggestions(data.titles || []);
      })
      .catch(function (error) {
        if (error.name !== 'AbortError' && input.value.trim() === query) closeSuggestions();
      });
  }
  function upsert(offer) {
    offers = offers.filter(function (o) { return o.id !== offer.id; });
    offers.unshift(offer);
    renderOffers();
  }
  function postJson(url, body) {
    return requestJson(url, {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf()},
      body: JSON.stringify(body || {})
    });
  }
  // Бездна (static/js/abyss_author.js): выложить можно черновик, отправленную
  // или «не выбранную»; снятая становится «не выбранной».
  var abyss = window.InterovesAbyssAuthor({
    enabled: config.dataset.abyssEnabled === '1',
    urlTpl: config.dataset.abyssUrl || '',
    postJson: postJson,
    onOffer: upsert,
    canPublish: function (o) { return o.status === 'draft' || o.status === 'sent' || o.status === 'rejected'; },
    confirm: {
      publish: 'Выложить Цензурку в Бездну? Её увидят все, а в ежедневные она уже не попадёт.',
      withdraw: 'Убрать Цензурку из Бездны?'
    }
  });
  var withdraw = window.InterovesOfferWithdraw({
    kind: 'censorly',
    postJson: postJson,
    onOffer: upsert,
    question: abyss.enabled
      ? 'Отозвать предложение? Оно вернётся в черновики, редактор его не увидит. Выложить Цензурку в Бездну можно и потом.'
      : 'Отозвать предложение? Оно вернётся в черновики, редактор его не увидит.'
  });
  var DRAFT_HINT = 'Редактор её пока не видит. Откройте и посмотрите, как она вышла, а потом решите, куда её отправить.';
  function renderOffers() {
    offerList.innerHTML = offers.length ? offers.map(function (offer) {
      var number = offer.accepted_number ? '№' + esc(offer.accepted_number) : '#' + offer.id;
      var draft = offer.status === 'draft';
      return '<div class="support-ladder-item"><div class="support-ladder-item__num">' + number + '</div>' +
        '<div class="support-ladder-item__body"><div class="support-ladder-item__title">' + esc(offer.wiki_title) +
        ' <span class="support-flag">' + esc(abyss.flag(offer)) + '</span></div><div class="support-ladder-item__meta">' +
        esc(offer.created_at || '') + (offer.admin_note ? ' — ' + esc(offer.admin_note) : '') + '</div>' +
        (draft ? '<div class="support-ladder-item__meta">' + esc(DRAFT_HINT) + '</div>' : abyss.hintHtml(offer)) +
        (offer.comment ? '<div class="support-ladder-item__preview">' + esc(offer.comment) + '</div>' : '') + '</div>' +
        '<div class="support-ladder-item__actions">' +
        (draft ? '<button type="button" class="new-btn new-btn--mini" data-censorly-send="' + offer.id + '">Предложить в ежедневные</button>' : '') +
        abyss.actionsHtml(offer) + withdraw.buttonHtml(offer) +
        '<a class="new-btn new-btn--mini new-btn--ghost" href="' + esc(offer.play_url) + '" target="_blank" rel="noopener">' +
        (draft ? 'Посмотреть' : 'Решить') + '</a></div></div>';
    }).join('') : '<p class="support-empty">Пока нет предложений. Выберите статью выше.</p>';
  }
  var sending = false;
  function send(button) {
    if (sending) return;
    var id = parseInt(button.dataset.censorlySend, 10);
    var offer = offers.find(function (o) { return o.id === id; });
    abyss.confirmSend('Предложить «' + (offer ? offer.wiki_title : 'Цензурку') + '» в ежедневные?').then(function (body) {
      if (!body) return null;
      sending = true;
      button.disabled = true;
      return postJson(config.dataset.sendUrl.replace('/0/send/', '/' + id + '/send/'), body).then(function (data) {
        upsert(data.offer);
      });
    }).catch(function (error) {
      button.disabled = false;
      window.alert(error.message);
    }).finally(function () {
      sending = false;
    });
  }
  offerList.addEventListener('click', function (event) {
    var button = event.target.closest('[data-censorly-send]');
    if (button) {
      send(button);
      return;
    }
    if (withdraw.handleClick(event)) return;
    abyss.handleClick(event);
  });

  input.setAttribute('aria-expanded', 'false');
  submit.disabled = true;
  renderOffers();
  input.addEventListener('input', function () {
    submit.disabled = !input.value.trim() || busy;
    setStatus('');
    clearTimeout(timer);
    timer = setTimeout(search, 250);
  });
  input.addEventListener('keydown', function (event) {
    if (event.key === 'ArrowDown' && !suggestions.hidden) {
      event.preventDefault(); markActive(activeIndex + 1);
    } else if (event.key === 'ArrowUp' && !suggestions.hidden) {
      event.preventDefault(); markActive(activeIndex <= 0 ? suggestions.querySelectorAll('[role="option"]').length - 1 : activeIndex - 1);
    } else if (event.key === 'Enter' && activeIndex >= 0 && !suggestions.hidden) {
      event.preventDefault(); selectTitle(suggestions.querySelectorAll('[role="option"]')[activeIndex].dataset.title);
    } else if (event.key === 'Escape') {
      closeSuggestions();
    }
  });
  suggestions.addEventListener('click', function (event) {
    var option = event.target.closest('[data-title-index]');
    if (option) selectTitle(option.dataset.title);
  });
  document.addEventListener('click', function (event) {
    if (!suggestions.contains(event.target) && event.target !== input) closeSuggestions();
  });
  submit.addEventListener('click', function () {
    if (busy || !input.value.trim()) return;
    busy = true;
    submit.disabled = true;
    submit.classList.add('is-loading');
    submit.setAttribute('aria-busy', 'true');
    setStatus('Загружаем статью и собираем Цензурку…');
    requestJson(config.dataset.createUrl, {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf()},
      body: JSON.stringify({title: input.value.trim(), comment: comment.value.trim()})
    }).then(function (data) {
      upsert(data.offer);
      input.value = '';
      comment.value = '';
      closeSuggestions();
      setStatus({
        draft: 'Цензурка создана. Посмотрите, как она вышла, и предложите её в ежедневные, если нравится.',
        accepted: 'Эта Цензурка уже принята в ежедневное расписание.',
        sent: 'Эта Цензурка уже отправлена редактору.'
      }[data.offer.status] || 'Эта Цензурка уже есть в списке ниже.');
    }).catch(function (error) {
      setStatus(error.message, true);
    }).finally(function () {
      busy = false;
      submit.classList.remove('is-loading');
      submit.removeAttribute('aria-busy');
      submit.disabled = !input.value.trim();
    });
  });
})();
