/* Салатик: «Предложить как находку».
 *
 * Кнопка у выделенного слова и клик по плашкам находок (не по теме, вне
 * зачёта, почти ответ), а в решённом салатике и по плашкам ответов,
 * открывают один попап: игрок выбирает категорию и может
 * коротко объяснить почему, предложение уходит админу (ежедневные) или автору
 * салатика. «?» в попапе раскрывает гайд по категориям (тот же, что в правилах).
 *
 * Работает на всех салатиках страницы через делегирование: доска
 * (new_word_salad.js) сообщает о выделении событием «wordsalad:selection»,
 * а включает всё атрибут data-find-suggest-url на корне доски.
 */
(function (global) {
  'use strict';

  var MIN_LENGTH = 1;
  var COMMENT_MAX_LENGTH = 300;
  // accusative: «Предложить как …». tooltipAttr: объяснение категории на корне доски.
  var CATEGORIES = [
    { key: 'extra', label: 'Находка не по теме', accusative: 'Находку не по теме', tooltipAttr: 'data-extra-tooltip' },
    { key: 'near', label: 'Почти ответ', accusative: 'Почти ответ', tooltipAttr: 'data-near-tooltip' },
    { key: 'rare', label: 'Находка вне зачёта', accusative: 'Находку вне зачёта', tooltipAttr: 'data-rare-tooltip' },
    { key: 'answer', label: 'Ответ', accusative: 'Ответ', tooltipAttr: '' }
  ];

  function normalizeWord(value) {
    return String(value || '').toUpperCase().replace(/Ё/g, 'Е').replace(/[^0-9A-ZА-ЯԱ-Ֆև]/g, '');
  }

  function cleanComment(value) {
    return String(value || '').replace(/\s+/g, ' ').trim().slice(0, COMMENT_MAX_LENGTH);
  }

  function optionsFor(current) {
    return CATEGORIES.filter(function (item) { return item.key !== current; });
  }

  function pillCategory(pill) {
    if (!pill) return '';
    if (pill.classList.contains('new-word-salad__extra')) return 'extra';
    if (pill.classList.contains('is-near')) return 'near';
    if (pill.classList.contains('new-word-salad__rare')) return 'rare';
    return '';
  }

  function enabledRoot(node) {
    var root = node && node.closest ? node.closest('[data-word-salad-root]') : null;
    if (!root || !root.getAttribute('data-find-suggest-url')) return null;
    if (root.closest('.support-preview-readonly')) return null;
    return root;
  }

  // Категория уже найденного слова: по плашкам на доске.
  function foundCategory(root, word) {
    var pills = root.querySelectorAll('.new-word-salad__extra, .new-word-salad__rare');
    for (var i = 0; i < pills.length; i += 1) {
      if (normalizeWord(pills[i].textContent) === word) return pillCategory(pills[i]);
    }
    return '';
  }

  // Все ответы открыты: только тогда плашку ответа можно предложить в другую категорию.
  function boardComplete(root) {
    if (root.getAttribute('data-word-salad-complete') === '1') return true;
    var rows = root.querySelectorAll('.new-word-salad__word');
    return rows.length > 0 && !root.querySelector('.new-word-salad__word:not(.is-solved)');
  }

  function answerRowWord(row) {
    var mask = row.querySelector('.new-word-salad__mask');
    return normalizeWord(row.getAttribute('data-word-normalized') || (mask ? mask.textContent : ''));
  }

  function categoryTooltip(root, item) {
    if (!item.tooltipAttr) return '';
    var holder = root.querySelector('[' + item.tooltipAttr + ']');
    return holder ? holder.getAttribute(item.tooltipAttr) || '' : '';
  }

  function guideTemplate(root) {
    return root.querySelector('template[data-salad-find-guide]') ||
      global.document.querySelector('template[data-salad-find-guide]');
  }

  function fieldValue(root, name) {
    var input = root.querySelector('input[name="' + name + '"]');
    if (input) return input.value || '';
    var any = global.document.querySelector('input[name="' + name + '"]');
    return any ? any.value || '' : '';
  }

  var modal = null;
  var state = null;

  function ensureModal() {
    if (modal) return modal;
    var doc = global.document;
    modal = doc.createElement('div');
    modal.className = 'new-rules-modal salad-find-modal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('aria-labelledby', 'salad-find-title');
    modal.hidden = true;
    modal.innerHTML =
      '<div class="new-rules-overlay" data-salad-find-close></div>' +
      '<div class="new-rules-modal__box pal-card salad-find-modal__box" tabindex="-1">' +
        '<button type="button" class="new-rules-modal__close" aria-label="Закрыть" data-salad-find-close>×</button>' +
        '<div class="salad-find-modal__head">' +
          '<h2 id="salad-find-title" class="salad-find-modal__title"></h2>' +
          '<button type="button" class="salad-find-modal__help" data-salad-find-help aria-expanded="false" aria-controls="salad-find-guide" aria-label="Что значат категории" data-tooltip="Что значат категории"><i class="ph ph-question" aria-hidden="true"></i></button>' +
        '</div>' +
        '<div class="salad-find-modal__guide" id="salad-find-guide" data-salad-find-guide-panel hidden></div>' +
        '<label class="salad-find-modal__comment">' +
          '<span class="salad-find-modal__comment-label">Почему? <span class="salad-find-modal__comment-optional">Необязательно</span></span>' +
          '<textarea rows="2" maxlength="' + COMMENT_MAX_LENGTH + '" data-salad-find-comment placeholder="Например: слово по теме, просто редкое"></textarea>' +
        '</label>' +
        '<div class="salad-find-modal__options" data-salad-find-options></div>' +
        '<p class="salad-find-modal__status" data-salad-find-status aria-live="polite"></p>' +
      '</div>';
    doc.body.appendChild(modal);
    modal.addEventListener('click', function (event) {
      if (event.target.closest('[data-salad-find-close]')) {
        close();
        return;
      }
      if (event.target.closest('[data-salad-find-help]')) {
        toggleGuide();
        return;
      }
      var option = event.target.closest('[data-salad-find-category]');
      if (option && !option.disabled) send(option.getAttribute('data-salad-find-category'));
    });
    doc.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && modal && modal.classList.contains('is-open')) close();
    });
    return modal;
  }

  function open(root, request) {
    var box = ensureModal();
    state = { root: root, request: request, busy: false, done: false };
    var title = box.querySelector('.salad-find-modal__title');
    title.textContent = request.fromPill
      ? 'Вы уверены, что хотите предложить другую категорию для слова ' + request.word + '?'
      : 'Вы уверены, что хотите предложить слово ' + request.word + ' как находку?';
    var options = box.querySelector('[data-salad-find-options]');
    options.innerHTML = '';
    optionsFor(request.current).forEach(function (item) {
      var button = global.document.createElement('button');
      button.type = 'button';
      button.className = 'new-btn salad-find-modal__option is-' + item.key;
      button.setAttribute('data-salad-find-category', item.key);
      button.textContent = 'Предложить как ' + item.accusative;
      var tip = categoryTooltip(root, item);
      if (tip) button.setAttribute('data-tooltip', tip);
      options.appendChild(button);
    });
    var comment = box.querySelector('[data-salad-find-comment]');
    comment.value = '';
    comment.disabled = false;
    var help = box.querySelector('[data-salad-find-help]');
    var guide = box.querySelector('[data-salad-find-guide-panel]');
    var template = guideTemplate(root);
    guide.innerHTML = '';
    if (template) guide.appendChild(template.content.cloneNode(true));
    help.hidden = !template;
    setGuideOpen(false);
    setStatus('', false);
    box.hidden = false;
    box.classList.add('is-open');
    // Focus the dialog itself: a focused option would pop its tooltip right away.
    box.querySelector('.salad-find-modal__box').focus();
  }

  function setGuideOpen(open) {
    var help = modal.querySelector('[data-salad-find-help]');
    var guide = modal.querySelector('[data-salad-find-guide-panel]');
    guide.hidden = !open;
    help.setAttribute('aria-expanded', open ? 'true' : 'false');
    help.classList.toggle('is-active', !!open);
  }

  function toggleGuide() {
    var guide = modal.querySelector('[data-salad-find-guide-panel]');
    setGuideOpen(guide.hidden);
  }

  function close() {
    if (!modal) return;
    modal.classList.remove('is-open');
    modal.hidden = true;
    var root = state && state.root;
    var opener = state && state.request && state.request.opener;
    state = null;
    if (opener && opener.isConnected) {
      opener.focus();
      return;
    }
    var button = root && root.querySelector('[data-salad-find-suggest]');
    if (button && !button.hidden) button.focus();
  }

  function setStatus(text, isError) {
    var status = modal.querySelector('[data-salad-find-status]');
    status.textContent = text || '';
    status.classList.toggle('is-error', !!isError);
  }

  function setBusy(busy) {
    modal.querySelectorAll('[data-salad-find-category]').forEach(function (button) {
      button.disabled = !!busy;
    });
    modal.querySelector('[data-salad-find-comment]').disabled = !!busy;
  }

  function send(category) {
    if (!state || state.busy || state.done) return;
    var root = state.root;
    var request = state.request;
    var body = {
      category: category,
      comment: cleanComment(modal.querySelector('[data-salad-find-comment]').value),
      gameplay_context: fieldValue(root, 'gameplay_context')
    };
    if (request.path) body.path = request.path; else body.word = request.word;
    state.busy = true;
    setBusy(true);
    setStatus('Отправляем…', false);
    var current = state;
    global.fetch(root.getAttribute('data-find-suggest-url'), {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': fieldValue(root, 'csrfmiddlewaretoken')
      },
      body: JSON.stringify(body)
    }).then(function (response) {
      return response.json().catch(function () { return null; }).then(function (data) {
        if (!response.ok || !data || !data.ok) {
          throw new Error((data && data.error) || 'Не получилось отправить');
        }
        return data;
      });
    }).then(function (data) {
      if (state !== current) return;
      current.done = true;
      setStatus((data.message || 'Отправлено') + '. Спасибо!', false);
      global.setTimeout(function () { if (state === current) close(); }, 1400);
    }).catch(function (error) {
      if (state !== current) return;
      current.busy = false;
      setBusy(false);
      setStatus(error && error.message ? error.message : 'Не получилось отправить', true);
    });
  }

  function onSelection(event) {
    var root = enabledRoot(event.target);
    if (!root) return;
    var button = root.querySelector('[data-salad-find-suggest]');
    if (!button) return;
    var detail = event.detail || {};
    var word = normalizeWord(detail.word);
    var path = Array.isArray(detail.path) ? detail.path : [];
    var show = path.length > 0 && word.length >= MIN_LENGTH;
    button.hidden = !show;
    button._saladFind = show ? { word: word, path: path.slice() } : null;
  }

  function onClick(event) {
    var target = event.target;
    var suggestButton = target.closest ? target.closest('[data-salad-find-suggest]') : null;
    if (suggestButton) {
      var root = enabledRoot(suggestButton);
      var selection = suggestButton._saladFind;
      if (!root || !selection) return;
      event.preventDefault();
      open(root, {
        word: selection.word,
        path: selection.path,
        current: foundCategory(root, selection.word),
        fromPill: false
      });
      return;
    }
    if (openFromPill(target)) event.preventDefault();
  }

  // A found pill, or an answer of a solved salad: open the popup; true if opened.
  function openFromPill(target) {
    // The votes sit in the row of their answer (salad_word_votes.js).
    if (!target || !target.closest || target.closest('[data-word-vote]')) return false;
    var answerRow = target.closest('.new-word-salad__word.is-solved');
    if (answerRow) {
      var answerRoot = enabledRoot(answerRow);
      var answer = answerRoot && boardComplete(answerRoot) ? answerRowWord(answerRow) : '';
      if (!answer) return false;
      open(answerRoot, {
        word: answer, path: null, current: 'answer', fromPill: true,
        opener: answerRow.querySelector('.new-word-salad__pill')
      });
      return true;
    }
    var pill = target.closest('.new-word-salad__extra, .new-word-salad__rare');
    if (!pill || !pill.closest('[data-word-salad-extras-list], [data-word-salad-rares-list], [data-word-salad-nears-list]')) return false;
    var pillRoot = enabledRoot(pill);
    var word = normalizeWord(pill.textContent);
    if (!pillRoot || !word) return false;
    open(pillRoot, { word: word, path: null, current: pillCategory(pill), fromPill: true, opener: pill });
    return true;
  }

  // Enter or Space on a focused pill opens the popup, as a click does.
  function onKeydown(event) {
    if (event.key !== 'Enter' && event.key !== ' ' && event.key !== 'Spacebar') return;
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
    var target = event.target;
    if (!target || !target.getAttribute || target.getAttribute('tabindex') !== '0') return;
    if (modal && modal.contains(target)) return;
    if (openFromPill(target)) event.preventDefault();
  }

  function init() {
    global.document.addEventListener('wordsalad:selection', onSelection);
    global.document.addEventListener('click', onClick);
    global.document.addEventListener('keydown', onKeydown);
  }

  if (global.document) {
    init();
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      normalizeWord: normalizeWord,
      optionsFor: optionsFor,
      pillCategory: pillCategory,
      cleanComment: cleanComment
    };
  }
})(typeof window !== 'undefined' ? window : globalThis);
