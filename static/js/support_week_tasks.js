/* Support console: Задания недели (see support_daily_console.js). */
(function () {
  'use strict';

  var DC = window.SupportDailyConsole;
  var U = window.SupportScheduleTabs;
  var esc = DC.esc;
  var $ = function (id) { return document.getElementById(id); };
  var dc;
  var editor;
  var banned;
  var poolGames = null;
  var poolPromise = null;

  function forgetPool() { poolGames = null; poolPromise = null; }

  function loadPool() {
    if (poolGames) return Promise.resolve(poolGames);
    if (!poolPromise) {
      poolPromise = dc.get('pool').then(function (data) {
        poolGames = data.games || [];
        return poolGames;
      }, function (err) { poolPromise = null; throw err; });
    }
    return poolPromise;
  }

  function findCircle(tgId) {
    tgId = parseInt(tgId, 10);
    var games = poolGames || [];
    for (var i = 0; i < games.length; i += 1) {
      var circles = games[i].circles || [];
      for (var j = 0; j < circles.length; j += 1) {
        if (circles[j].task_group_id === tgId) return { game: games[i], circle: circles[j] };
      }
    }
    return null;
  }

  function option(value, label) {
    var node = document.createElement('option');
    node.value = value;
    node.textContent = label;
    return node;
  }

  /* Десяточка → круг → подмножество. Returns {get(), ready} for the host. */
  function mountPicker(host, preselect) {
    host.innerHTML = '';
    var selects = {};
    [['game', 'Десяточка'], ['circle', 'Круг (task group)'], ['unit', 'Подмножество']].forEach(function (pair) {
      var label = document.createElement('label');
      label.className = 'support-ladders-field';
      label.innerHTML = '<span>' + pair[1] + '</span>';
      var select = document.createElement('select');
      select.className = 'support-wt-select';
      label.appendChild(select);
      host.appendChild(label);
      selects[pair[0]] = select;
    });
    var hint = document.createElement('p');
    hint.className = 'support-hint';
    host.appendChild(hint);

    function unit() {
      var found = findCircle(selects.circle.value);
      return found ? (found.circle.units || [])[parseInt(selects.unit.value, 10)] : null;
    }
    function updateHint() {
      var u = unit();
      hint.textContent = u ? [u.display_name, u.already_scheduled ? 'уже стоит в расписании' : ''].filter(Boolean).join(', ') : '';
    }
    function fillCircles() {
      selects.circle.innerHTML = '';
      selects.circle.appendChild(option('', 'выберите'));
      selects.unit.innerHTML = '';
      var game = (poolGames || []).find(function (g) { return g.game_id === selects.game.value; });
      (game ? game.circles || [] : []).forEach(function (c) {
        selects.circle.appendChild(option(String(c.task_group_id), (c.gtg_number ? c.gtg_number + '. ' : '') + (c.gtg_name || ('tg ' + c.task_group_id))));
      });
      updateHint();
    }
    function fillUnits() {
      selects.unit.innerHTML = '';
      var found = findCircle(selects.circle.value);
      (found ? found.circle.units || [] : []).forEach(function (u, index) {
        var parts = [u.label || 'подмножество'];
        if (u.task_numbers) parts.push('задания ' + u.task_numbers.join(', '));
        if (u.already_scheduled) parts.push('уже в очереди');
        selects.unit.appendChild(option(String(index), parts.join(', ')));
      });
      updateHint();
    }
    selects.game.addEventListener('change', fillCircles);
    selects.circle.addEventListener('change', fillUnits);
    selects.unit.addEventListener('change', updateHint);

    var ready = loadPool().then(function (games) {
      selects.game.innerHTML = '';
      selects.game.appendChild(option('', 'выберите'));
      games.forEach(function (g) { selects.game.appendChild(option(g.game_id, g.label + ' (' + g.game_id + ')')); });
      var found = preselect && preselect.source_task_group_id ? findCircle(preselect.source_task_group_id) : null;
      if (!found) return;
      selects.game.value = found.game.game_id;
      fillCircles();
      selects.circle.value = String(preselect.source_task_group_id);
      fillUnits();
      var index = (found.circle.units || []).findIndex(function (u) {
        var want = preselect.source_major == null ? '' : String(preselect.source_major);
        return (u.major == null ? '' : String(u.major)) === want;
      });
      selects.unit.value = String(Math.max(0, index));
      updateHint();
    });
    return {
      ready: ready,
      get: function () {
        var u = unit();
        if (!u) return null;
        var payload = { source_task_group_id: parseInt(selects.circle.value, 10), major: u.major == null || u.major === '' ? null : String(u.major) };
        if (u.task_numbers != null) payload.task_numbers = u.task_numbers.slice();
        return payload;
      },
    };
  }

  /* Create: random source or a picked one. */
  var createEl = $('wt-create-modal');
  var createModal = U.mountModal(createEl, { closeSelector: '[data-wt-create-close]' });
  var createAt = null;
  var createPicker = null;
  function createMode() {
    var checked = createEl.querySelector('input[name=wt-create-mode]:checked');
    return checked ? checked.value : 'random';
  }
  createEl.querySelectorAll('input[name=wt-create-mode]').forEach(function (radio) {
    radio.addEventListener('change', function () {
      var host = $('wt-create-picker');
      $('wt-create-error').hidden = true;
      host.hidden = createMode() !== 'pick';
      if (!host.hidden && !createPicker) {
        createPicker = mountPicker(host);
        createPicker.ready.catch(function (err) { showError('wt-create-error', err); });
      }
    });
  });
  function showError(id, err) {
    $(id).textContent = (err && err.message) || String(err);
    $(id).hidden = false;
  }
  function openCreate(atNumber, trigger) {
    createAt = atNumber;
    createPicker = null;
    $('wt-create-sub').textContent = 'Вставка на №' + atNumber + '.';
    $('wt-create-name').value = '';
    $('wt-create-error').hidden = true;
    createEl.querySelector('input[name=wt-create-mode][value=random]').checked = true;
    $('wt-create-picker').hidden = true;
    $('wt-create-picker').innerHTML = '';
    createModal.open(trigger);
  }
  $('wt-create-save').addEventListener('click', function () {
    if (createAt == null) return;
    var body = { at_number: createAt };
    var name = $('wt-create-name').value.trim();
    if (name) body.name = name;
    if (createMode() === 'pick') {
      var picked = createPicker && createPicker.get();
      if (!picked) { showError('wt-create-error', 'Выберите десяточку, круг и подмножество'); return; }
      Object.assign(body, picked);
    }
    dc.run(function () {
      return dc.post('create', null, body).then(function (data) {
        forgetPool();
        dc.setRows(data.rows);
        createModal.close();
        editor.open(data.item.link_id, null, data.item);
      });
    }, { errorEl: $('wt-create-error') });
  });

  dc = DC.mount({
    emptyHint: 'Нажмите «Нагенерить» или «+ В конец».',
    item: {
      preview: function (row) {
        return row.source_url
          ? '<a class="new-link-dotted" href="' + esc(row.source_url) + '" target="_blank" rel="noopener" data-tooltip="Открыть в исходной десяточке">' + esc(row.source_label || 'источник') + '</a>'
          : esc(row.source_label || '');
      },
    },
    onInsert: openCreate,
    onEdit: function (linkId, trigger, item) { editor.open(linkId, trigger, item); },
    onBanned: function (list) { forgetPool(); banned.set(list); },
    onGenerated: forgetPool,
  });

  var editPicker = null;
  editor = DC.mountEditor(dc, {
    initialFocus: '#wt-edit-name',
    fill: function (item, ctx) {
      editPicker = null;
      $('wt-edit-name').value = item.name || '';
      $('wt-edit-source-label').textContent = item.source_label || '—';
      var link = $('wt-edit-source-link');
      link.hidden = !item.source_url;
      link.href = item.source_url || '#';
      $('wt-edit-source-block').hidden = ctx.published;
      $('wt-edit-source-locked').hidden = !ctx.published;
      var change = $('wt-edit-change-source');
      var host = $('wt-edit-picker');
      change.checked = false;
      host.hidden = true;
      host.innerHTML = '';
      change.onchange = function () {
        host.hidden = !change.checked;
        if (change.checked && !editPicker) {
          editPicker = mountPicker(host, { source_task_group_id: item.source_task_group_id, source_major: item.source_major });
          editPicker.ready.catch(function (err) { showError('dc-edit-error', err); });
        }
      };
    },
    read: function () {
      var body = { name: $('wt-edit-name').value };
      if ($('wt-edit-change-source').checked && !$('wt-edit-source-block').hidden) {
        var picked = editPicker && editPicker.get();
        if (!picked) { showError('dc-edit-error', 'Выберите новый источник'); return null; }
        Object.assign(body, picked);
      }
      return body;
    },
    afterSave: forgetPool,
  });

  banned = DC.mountBanned(dc, {
    label: function (item) {
      return (item.label || ('tg ' + item.task_group_id)) +
        (item.task_numbers && item.task_numbers.length ? ', задания ' + item.task_numbers.join(', ') : '');
    },
    unbanBody: function (item) { return { task_group_id: item.task_group_id, task_numbers: item.task_numbers }; },
  });
})();
