/* Support console: Цензурки (see support_daily_console.js). */
(function () {
  'use strict';

  var DC = window.SupportDailyConsole;
  var U = window.SupportScheduleTabs;
  var esc = DC.esc;
  var $ = function (id) { return document.getElementById(id); };
  var dc;

  /* Wikipedia title suggestions under a search input. */
  function attachTitleSuggestions(input, listbox, suggestUrl) {
    var timer = null;
    var controller = null;
    var activeIndex = -1;
    var requestId = 0;
    function close() {
      requestId += 1;
      clearTimeout(timer);
      if (controller) controller.abort();
      controller = null;
      listbox.hidden = true;
      listbox.innerHTML = '';
      listbox.removeAttribute('aria-busy');
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
      activeIndex = -1;
    }
    function select(title) {
      input.value = title;
      close();
      input.focus();
    }
    function activate(index) {
      var options = listbox.querySelectorAll('[role="option"]');
      if (!options.length) return;
      activeIndex = (index + options.length) % options.length;
      options.forEach(function (option, i) { option.setAttribute('aria-selected', i === activeIndex ? 'true' : 'false'); });
      input.setAttribute('aria-activedescendant', options[activeIndex].id);
      options[activeIndex].scrollIntoView({ block: 'nearest' });
    }
    input.addEventListener('input', function () {
      var query = input.value.trim();
      clearTimeout(timer);
      if (controller) controller.abort();
      controller = null;
      requestId += 1;
      if (query.length < 2) { close(); return; }
      var current = requestId;
      activeIndex = -1;
      listbox.innerHTML = '<div class="support-censorly-suggestions__loading"><span class="support-censorly-suggestions__spinner" aria-hidden="true"></span><span>Загружается…</span></div>';
      listbox.hidden = false;
      listbox.setAttribute('aria-busy', 'true');
      input.setAttribute('aria-expanded', 'true');
      timer = setTimeout(function () {
        controller = new AbortController();
        var url = new URL(suggestUrl, window.location.href);
        url.searchParams.set('q', query);
        fetch(url.toString(), { credentials: 'same-origin', signal: controller.signal })
          .then(function (response) { return response.json(); })
          .then(function (data) {
            if (requestId !== current || input.value.trim() !== query) return;
            var titles = data.titles || [];
            if (!titles.length) { close(); return; }
            listbox.innerHTML = titles.map(function (title, index) {
              return '<button type="button" id="' + listbox.id + '-option-' + index + '" role="option" tabindex="-1" aria-selected="false" class="support-autocomplete-option">' + esc(title) + '</button>';
            }).join('');
            listbox.removeAttribute('aria-busy');
          })
          .catch(function (error) {
            if (requestId !== current || error.name === 'AbortError') return;
            listbox.innerHTML = '<div class="support-censorly-suggestions__error">Не удалось загрузить подсказки</div>';
            listbox.removeAttribute('aria-busy');
          });
      }, 250);
    });
    input.addEventListener('keydown', function (event) {
      var count = listbox.querySelectorAll('[role="option"]').length;
      if (event.key === 'ArrowDown' && !listbox.hidden) { event.preventDefault(); activate(activeIndex + 1); }
      else if (event.key === 'ArrowUp' && !listbox.hidden) { event.preventDefault(); activate(activeIndex <= 0 ? count - 1 : activeIndex - 1); }
      else if (event.key === 'Enter' && activeIndex >= 0 && !listbox.hidden) {
        event.preventDefault();
        var option = listbox.querySelectorAll('[role="option"]')[activeIndex];
        if (option) select(option.textContent);
      } else if (event.key === 'Escape' && !listbox.hidden) { event.stopPropagation(); close(); }
    });
    listbox.addEventListener('click', function (event) {
      var option = event.target.closest('[role="option"]');
      if (option) select(option.textContent);
    });
    document.addEventListener('click', function (event) {
      if (event.target !== input && !listbox.contains(event.target)) close();
    });
    return { close: close };
  }

  /* One article modal both inserts a new day and replaces an article. */
  var articleEl = $('cz-article-modal');
  var articleInput = $('cz-article-input');
  var articleError = $('cz-article-error');
  var article = null;
  var suggestions;
  var articleModal = U.mountModal(articleEl, {
    closeSelector: '[data-cz-article-close]',
    initialFocus: '#cz-article-input',
    onClose: function () { article = null; if (suggestions) suggestions.close(); },
  });
  function openArticle(target, trigger) {
    article = target;
    articleError.hidden = true;
    articleInput.value = target.replaceRow ? (target.replaceRow.wiki_title || '') : '';
    $('cz-article-title').textContent = target.replaceRow
      ? 'Заменить статью в выпуске №' + target.replaceRow.number
      : (target.atNumber >= dc.nextNumber() ? 'Статья в конец расписания' : 'Статья перед выпуском №' + target.atNumber);
    $('cz-article-save').textContent = target.replaceRow ? 'Заменить' : 'Добавить';
    articleModal.open(trigger);
  }
  $('cz-article-save').addEventListener('click', function () {
    if (!article) return;
    var title = articleInput.value.trim();
    if (article.replaceRow && !title) {
      articleError.textContent = 'Укажите статью.';
      articleError.hidden = false;
      return;
    }
    var request = article.replaceRow
      ? dc.post('replace', article.replaceRow.link_id, { title: title })
      : dc.post('create', null, { at_number: article.atNumber, title: title });
    dc.run(function () {
      return request.then(function (data) {
        dc.setRows(data.rows);
        articleModal.close();
      });
    }, { errorEl: articleError });
  });

  dc = DC.mount({
    emptyHint: 'Нажмите «Нагенерить» или «+ В конец».',
    deleteConfirm: function (label) { return 'Убрать ' + label + ' из расписания? Статья останется в пуле.'; },
    item: {
      title: function (row) { return esc(row.wiki_title || row.name); },
      actions: function (row) {
        var attrs = 'data-cz-number="' + esc(row.number) + '"';
        return (row.is_published || row.from_offer ? '' : '<button type="button" class="new-btn new-btn--mini new-btn--ghost" data-cz-replace="' + row.link_id + '">заменить статью</button>') +
          '<button type="button" class="new-btn new-btn--mini new-btn--ghost" ' + attrs + ' data-cz-action="audit" data-tooltip="Проверить матчинг: отчёт придёт в Telegram" aria-label="Проверить матчинг">🔍</button>' +
          '<button type="button" class="new-btn new-btn--mini new-btn--ghost" ' + attrs + ' data-cz-action="refetch" data-tooltip="Скачать текст статьи заново" aria-label="Скачать текст статьи заново">⟳</button>' +
          '<button type="button" class="new-btn new-btn--mini new-btn--ghost" ' + attrs + ' data-cz-action="reset" data-tooltip="Сбросить мой прогресс" aria-label="Сбросить мой прогресс">↺</button>';
      },
    },
    onInsert: function (atNumber, trigger) { openArticle({ atNumber: atNumber }, trigger); },
  });
  var urls = dc.config.censorly || {};
  suggestions = attachTitleSuggestions(articleInput, $('cz-article-suggestions'), dc.config.suggestUrl);

  function partyAction(button) {
    var body = button.hasAttribute('data-cz-number')
      ? { number: button.getAttribute('data-cz-number') }
      : { share_hash: button.getAttribute('data-cz-hash') };
    var action = button.getAttribute('data-cz-action');
    if (action === 'audit') {
      dc.run(function () {
        return U.postJson(urls.audit, body).then(function (data) {
          dc.notify(data.queued
            ? 'Проверка запущена: отчёт придёт в Telegram через пару минут.'
            : 'Проверка этой статьи уже запущена.');
        });
      });
      return;
    }
    var reset = action === 'reset';
    dc.run(function () {
      return U.postJson(reset ? urls.reset : urls.refetch, body).then(function (data) {
        dc.notify(reset
          ? 'Ваш прогресс сброшен' + (data.deleted != null ? ': удалено записей ' + data.deleted : '') + '.'
          : 'Текст статьи скачан заново.');
      });
    });
  }
  dc.onClick('[data-cz-replace]', function (button) {
    var row = dc.row(button.getAttribute('data-cz-replace'));
    if (row) openArticle({ replaceRow: row }, button);
  });
  dc.onClick('[data-cz-action]', partyAction);

  /* Случайные партии. */
  var randomRows = [];
  var randomList = $('cz-random-list');
  function renderRandom() {
    randomList.innerHTML = randomRows.length ? randomRows.map(function (row) {
      var attrs = 'data-cz-hash="' + esc(row.share_hash) + '"';
      return '<div class="support-ladder-item"><span></span><span></span><div class="support-ladder-item__body">' +
        '<div class="support-ladder-item__title">' + esc(row.wiki_title) + '</div>' +
        '<div class="support-ladder-item__meta support-row-meta"><span><code>' + esc(row.share_hash) + '</code></span><span>' +
          row.token_count + ' токенов</span><span>' + esc(row.created_at) + '</span></div></div>' +
        '<div class="support-ladder-item__actions"><a class="new-btn new-btn--mini new-btn--ghost" href="' + esc(row.play_url) + '" target="_blank" rel="noopener">сайт</a>' +
          '<button type="button" class="new-btn new-btn--mini new-btn--ghost" ' + attrs + ' data-cz-action="audit" data-tooltip="Проверить матчинг: отчёт придёт в Telegram" aria-label="Проверить матчинг">🔍</button>' +
          '<button type="button" class="new-btn new-btn--mini new-btn--ghost" ' + attrs + ' data-cz-action="refetch" data-tooltip="Скачать текст статьи заново" aria-label="Скачать текст статьи заново">⟳</button>' +
          '<button type="button" class="new-btn new-btn--mini new-btn--ghost" ' + attrs + ' data-cz-action="reset" data-tooltip="Сбросить мой прогресс" aria-label="Сбросить мой прогресс">↺</button>' +
        '</div></div>';
    }).join('') : '<p class="support-empty">Пока пусто.</p>';
  }
  var randomLoaded = false;
  dc.addTab('random', {
    panel: $('cz-random-panel'),
    onShow: function () {
      if (randomLoaded) return;
      dc.run(function () {
        return U.requestJson(urls.randomList).then(function (data) {
          randomLoaded = true;
          randomRows = data.rows || [];
          renderRandom();
        });
      });
    },
  });
  randomList.addEventListener('click', function (event) {
    var button = event.target.closest('[data-cz-action]');
    if (button) partyAction(button);
  });
  $('cz-random').addEventListener('click', function () {
    dc.run(function () {
      return U.postJson(urls.random, {}).then(function (data) { randomRows.unshift(data.row); renderRandom(); });
    });
  });
  $('cz-title-form').addEventListener('submit', function (event) {
    event.preventDefault();
    dc.run(function () {
      return U.postJson(urls.fromTitle, { title: $('cz-title').value }).then(function (data) {
        randomRows.unshift(data.row);
        renderRandom();
        $('cz-title').value = '';
      });
    });
  });

  /* Предложения игроков. */
  var offers = [];
  var offersList = $('cz-offers-list');
  var offersLoaded = false;
  function setOffers(next) {
    offers = next || [];
    dc.setTabCount('offers', offers.filter(function (o) { return o.status === 'sent'; }).length);
    offersList.innerHTML = offers.length ? offers.map(function (row) {
      var actions = row.status === 'sent'
        ? '<button type="button" class="new-btn new-btn--mini" data-cz-offer-accept="' + row.id + '">в расписание</button>' +
          '<button type="button" class="new-btn new-btn--mini new-btn--ghost" data-cz-offer-reject="' + row.id + '">не брать</button>'
        : '';
      var meta = [esc(row.user_name)];
      if (row.telegram_handle) meta.push('Telegram @' + esc(row.telegram_handle));
      meta.push(esc(row.created_at));
      return '<div class="support-ladder-item"><span></span><div class="support-ladder-item__num">' + esc(row.accepted_number ? '№' + row.accepted_number : '#' + row.id) + '</div>' +
        '<div class="support-ladder-item__body"><div class="support-ladder-item__title">' + esc(row.wiki_title) + ' <span class="support-flag">' + esc(row.status_label) + '</span></div>' +
        '<div class="support-ladder-item__meta support-row-meta">' + meta.map(function (part) { return '<span>' + part + '</span>'; }).join('') + '</div>' +
        (row.comment ? '<div class="support-ladder-item__preview">' + esc(row.comment) + '</div>' : '') +
        (row.admin_note ? '<div class="support-hint">Заметка: ' + esc(row.admin_note) + '</div>' : '') + DC.duplicatesHtml(row.duplicates) + '</div>' +
        '<div class="support-ladder-item__actions"><a class="new-btn new-btn--mini new-btn--ghost" href="' + esc(row.play_url) + '" target="_blank" rel="noopener">превью</a>' + actions + '</div></div>';
    }).join('') : '<p class="support-empty">Пока нет предложений.</p>';
  }
  dc.addTab('offers', {
    panel: $('cz-offers-panel'),
    onShow: function () {
      if (offersLoaded) return;
      dc.run(function () {
        return U.requestJson(urls.offers).then(function (data) { offersLoaded = true; setOffers(data.offers); });
      });
    },
  });
  offersList.addEventListener('click', function (event) {
    var accept = event.target.closest('[data-cz-offer-accept]');
    var reject = event.target.closest('[data-cz-offer-reject]');
    if (accept) {
      dc.run(function () {
        return U.postJson(urls.offerAccept.replace('{id}', accept.getAttribute('data-cz-offer-accept')), {}).then(function (data) {
          setOffers(data.offers);
          dc.setRows(data.rows);
          dc.notify('Предложение принято: выпуск №' + data.number + '.');
        });
      });
    } else if (reject) {
      var note = window.prompt('Почему не берём (автор увидит, необязательно):', '');
      if (note === null) return;
      dc.run(function () {
        return U.postJson(urls.offerReject.replace('{id}', reject.getAttribute('data-cz-offer-reject')), { note: note }).then(function (data) {
          setOffers(data.offers);
        });
      });
    }
  });
})();
