/* «Мои Салатики»: решения по предложениям находок от игроков. */
(function () {
  'use strict';

  var section = document.getElementById('find-suggestions');
  var bootstrapEl = document.getElementById('salad-find-suggestions-bootstrap');
  if (!section || !bootstrapEl) return;
  var listEl = section.querySelector('[data-find-suggestions-list]');
  var urlTpl = section.getAttribute('data-decide-url-tpl') || '';
  var items = [];
  try { items = JSON.parse(bootstrapEl.textContent || '[]') || []; } catch (error) { items = []; }

  function csrf() {
    var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    if (match) return decodeURIComponent(match[1]);
    var input = document.querySelector('input[name=csrfmiddlewaretoken]');
    return input ? input.value : '';
  }

  function decideUrl(id) {
    return urlTpl.replace('/0/', '/' + id + '/');
  }

  function render() {
    listEl.textContent = '';
    section.hidden = !items.length;
    items.forEach(function (item) {
      var row = document.createElement('div');
      row.className = 'salad-find-review__item';
      row.setAttribute('data-find-suggestion', String(item.id));

      var head = document.createElement('div');
      var word = document.createElement('span');
      word.className = 'salad-find-review__word';
      word.textContent = item.word;
      head.appendChild(word);
      head.appendChild(document.createTextNode(' в салатике ' + item.title));
      row.appendChild(head);

      var meta = document.createElement('div');
      meta.className = 'salad-find-review__meta';
      meta.textContent = 'Сейчас: ' + String(item.current_label || '').toLowerCase() +
        '. Предлагают: ' + String(item.votes_text || '—').toLowerCase() + '.';
      if (item.page_path) {
        meta.appendChild(document.createTextNode(' '));
        var link = document.createElement('a');
        link.href = item.page_path;
        link.target = '_blank';
        link.rel = 'noopener';
        link.textContent = 'Открыть салатик';
        meta.appendChild(link);
      }
      row.appendChild(meta);

      (item.comments || []).forEach(function (comment) {
        var note = document.createElement('div');
        note.className = 'salad-find-review__comment';
        var label = document.createElement('span');
        label.className = 'salad-find-review__comment-label';
        label.textContent = String(comment.label || '') + ': ';
        note.appendChild(label);
        note.appendChild(document.createTextNode('«' + String(comment.text || '') + '»'));
        row.appendChild(note);
      });

      if (item.note) {
        var note = document.createElement('div');
        note.className = 'salad-find-review__meta';
        note.textContent = item.note + '.';
        row.appendChild(note);
      }

      var actions = document.createElement('div');
      actions.className = 'salad-find-review__actions';
      row.setAttribute('data-find-current', String(item.current || ''));
      (item.options || []).forEach(function (option) {
        var button = document.createElement('button');
        button.type = 'button';
        button.className = 'new-btn new-btn--mini salad-find-modal__option is-' + option.category;
        button.setAttribute('data-decision', option.category);
        button.textContent = option.label;
        actions.appendChild(button);
      });
      var reject = document.createElement('button');
      reject.type = 'button';
      reject.className = 'new-btn new-btn--mini new-btn--ghost';
      reject.setAttribute('data-decision', 'reject');
      reject.textContent = 'Отклонить';
      actions.appendChild(reject);
      row.appendChild(actions);

      var status = document.createElement('div');
      status.className = 'salad-find-review__meta';
      status.setAttribute('data-find-status', '');
      status.setAttribute('aria-live', 'polite');
      row.appendChild(status);
      listEl.appendChild(row);
    });
  }

  listEl.addEventListener('click', function (event) {
    var button = event.target.closest('[data-decision]');
    if (!button || button.disabled) return;
    var row = button.closest('[data-find-suggestion]');
    var id = Number(row.getAttribute('data-find-suggestion'));
    var decision = button.getAttribute('data-decision');
    if (decision === 'answer' && !window.confirm('Сделать слово ответом? Салатик изменится у всех, кто его уже решил.')) {
      return;
    }
    if (decision !== 'reject' && row.getAttribute('data-find-current') === 'answer' &&
        !window.confirm('Убрать слово из ответов? Салатик изменится у всех, кто его уже решил.')) {
      return;
    }
    var buttons = row.querySelectorAll('[data-decision]');
    buttons.forEach(function (other) { other.disabled = true; });
    var status = row.querySelector('[data-find-status]');
    status.textContent = 'Сохраняем…';
    fetch(decideUrl(id), {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
      body: JSON.stringify({ decision: decision })
    }).then(function (response) {
      return response.json().catch(function () { return null; }).then(function (data) {
        if (!response.ok || !data || !data.ok) throw new Error((data && data.error) || 'Не получилось');
        return data;
      });
    }).then(function (data) {
      status.textContent = data.message || 'Готово';
      window.setTimeout(function () {
        items = items.filter(function (item) { return item.id !== id; });
        render();
      }, 1500);
    }).catch(function (error) {
      status.textContent = error.message || 'Не получилось';
      buttons.forEach(function (other) { other.disabled = false; });
    });
  });

  render();
})();
