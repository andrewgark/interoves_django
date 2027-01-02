/*
 * Ответ порошка в форме автора и редактора: галочка «раскидан между 3 и 4
 * строчками» и отдельные поля для каждой строки. Сохраняется одно спрятанное
 * поле: «сины» или «апель / сины», с середины слова — «-пель / сины»
 * (games.daily.catalog.poroshki.answer_parts).
 */
(function (root) {
  'use strict';

  function join(parts) {
    if (!parts.split) return parts.tail;
    return (parts.glued ? '-' : '') + parts.head.trim() + ' / ' + parts.tail.trim();
  }

  function parse(text) {
    text = text || '';
    var at = text.indexOf('/');
    if (at === -1) return { split: false, head: '', glued: false, tail: text };
    var head = text.slice(0, at).trim();
    var glued = head.charAt(0) === '-';
    return { split: true, head: glued ? head.slice(1).trim() : head, glued: glued, tail: text.slice(at + 1).trim() };
  }

  // ``box`` — [data-split-answer]; ``onToggle(split)`` — для того, что стоит вне блока.
  function mount(box, onToggle) {
    function one(name) { return box.querySelector('[data-split-' + name + ']'); }
    var value = one('value');
    var on = one('on');
    var head = one('head');
    var glued = one('glued');
    var tail = one('tail');
    var inputs = [on, head, glued, tail];

    function toggle() {
      one('fields').hidden = !on.checked;
      one('label-one').hidden = on.checked;
      one('label-two').hidden = !on.checked;
      if (onToggle) onToggle(on.checked);
    }
    inputs.forEach(function (input) {
      input.addEventListener('input', function () {
        value.value = join({ split: on.checked, head: head.value, glued: glued.checked, tail: tail.value });
        toggle();
        value.dispatchEvent(new Event('input'));
      });
    });

    var form = {
      // После того как страница записала спрятанное поле или закрыла его от правки.
      fill: function () {
        var parts = parse(value.value);
        on.checked = parts.split;
        head.value = parts.head;
        glued.checked = parts.glued;
        tail.value = parts.tail;
        inputs.forEach(function (input) { input.disabled = value.disabled; });
        toggle();
      },
    };
    value.splitAnswer = form;
    return form;
  }

  var api = { join: join, parse: parse, mount: mount };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.SplitAnswerForm = api;
})(typeof window !== 'undefined' ? window : this);
