(function () {
  'use strict';
  var T = function (text) { return typeof window !== 'undefined' && window.interovesUi ? window.interovesUi.t(text) : text; };
  var isEn = function () { return typeof window !== 'undefined' && window.interovesUi && window.interovesUi.isEnglish; };

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (c) {
      return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
    });
  }
  function seconds(value) {
    if (value == null || value === '' || !Number.isFinite(Number(value))) return '—';
    var n = Math.max(0, Math.round(Number(value)));
    return Math.floor(n / 60) + ':' + String(n % 60).padStart(2, '0');
  }
  function metric(label, value) {
    return '<div class="new-daily-statistics__metric"><strong>' + esc(value) + '</strong><span>' + esc(label) + '</span></div>';
  }
  function attemptsNumber(value) {
    return value == null ? '—' : String(value).replace('.', isEn() ? '.' : ',');
  }
  // One tile for the player's result against the median (lower is better).
  function achievementLabel(achievement) {
    return '<span class="new-daily-statistics__achievement"><i class="ph-fill ph-' + esc(achievement.icon) + '" aria-hidden="true"></i> ' + esc(T(achievement.text)) + '</span>';
  }
  function comparisonMetric(item, kind, format, achievement) {
    var isTime = kind === 'time';
    var mine = isTime ? Math.round(Number(item.value)) : Number(item.value);
    var median = isTime ? Math.round(Number(item.median)) : Number(item.median);
    var tone = mine < median ? 'is-better' : mine > median ? 'is-worse' : 'is-equal';
    var sign = mine < median ? '<' : mine > median ? '>' : '=';
    var label;
    if (achievement) label = T(achievement.text);
    else if (item.better_percent != null) {
      label = isTime ? T('Быстрее') + ' ' + item.better_percent + '% ' + T('игроков') : T('Меньше попыток, чем у') + ' ' + item.better_percent + '%';
    } else label = isTime ? T('Ваше время и медиана') : T('Ваши попытки и медиана');
    var hint = (isTime ? T('Ваше время') + ' ' : T('Ваши попытки:') + ' ') + format(item.value) + ', ' + T('медиана') + ' ' + format(item.median);
    return '<div class="new-daily-statistics__metric new-daily-statistics__metric--compare ' + tone + '" data-tooltip="' + esc(hint) + '" tabindex="0" aria-label="' + esc(hint + '. ' + label) + '">' +
      '<strong><span class="new-daily-statistics__mine">' + esc(format(item.value)) + '</span>' +
      '<span class="new-daily-statistics__versus"><i aria-hidden="true">' + sign + '</i>' + esc(format(item.median)) + '</span></strong>' +
      (achievement ? achievementLabel(achievement) : '<span>' + esc(label) + '</span>') + '</div>';
  }
  function perfectMetric(item, achievement) {
    var label = achievement ? T(achievement.text) : T('Без лишних попыток!');
    var hint = T('Идеально! Меньше попыток не бывает');
    return '<div class="new-daily-statistics__metric new-daily-statistics__metric--compare is-perfect" data-tooltip="' + esc(hint) + '" tabindex="0" aria-label="' + esc(attemptsNumber(item.value) + ' ' + attemptWord(item.value) + '. ' + label + ' ' + hint) + '">' +
      '<strong><i class="ph-fill ph-target" aria-hidden="true"></i><span class="new-daily-statistics__mine">' + esc(attemptsNumber(item.value)) + '</span></strong>' +
      '<span>' + esc(label) + '</span></div>';
  }
  function achievement(data, codes) {
    return (data.achievements || []).filter(function (x) { return codes.indexOf(x.code) !== -1; })[0] || null;
  }
  function timeMetric(data, summary) {
    var item = (data.comparison || {}).time;
    if (item) return comparisonMetric(item, 'time', seconds, achievement(data, ['fastest']));
    if (data.personal_time_seconds != null) return metric(T('Ваше время'), seconds(data.personal_time_seconds));
    return metric(T('Медиана времени'), seconds(summary.median_time_seconds));
  }
  function attemptsMetric(data, summary) {
    var item = (data.comparison || {}).attempts;
    if (item && item.perfect) return perfectMetric(item, achievement(data, ['perfect']));
    if (item) return comparisonMetric(item, 'attempts', attemptsNumber, achievement(data, ['fewest_attempts']));
    return metric(T('Медиана попыток'), attemptsNumber(summary.median_attempts));
  }
  function section(title, content) {
    return content ? '<section class="new-daily-statistics__section"><h3>' + esc(title) + '</h3>' + content + '</section>' : '';
  }
  function percent(value) {
    return decimal(value == null ? 0 : value) + '%';
  }
  function decimal(value) {
    var n = Number(value);
    if (!Number.isFinite(n)) return '0';
    return n.toFixed(1).replace(/\.0$/, '').replace('.', isEn() ? '.' : ',');
  }
  function playerWord(value) {
    var n = Math.abs(Number(value)) % 100;
    var last = n % 10;
    if (isEn()) return Math.abs(Number(value)) === 1 ? 'player' : 'players';
    if (n >= 11 && n <= 19) return 'игроков';
    if (last === 1) return 'игрок';
    if (last >= 2 && last <= 4) return 'игрока';
    return 'игроков';
  }
  function attemptWord(value) {
    var n = Math.abs(Number(value)) % 100;
    var last = n % 10;
    if (isEn()) return Math.abs(Number(value)) === 1 ? 'attempt' : 'attempts';
    if (n >= 11 && n <= 19) return 'попыток';
    if (last === 1) return 'попытка';
    if (last >= 2 && last <= 4) return 'попытки';
    return 'попыток';
  }
  function popularity(items) {
    return (items || []).map(function (x) {
      var rareLabel = x.near ? 'Почти ответ' : 'Находка вне зачёта';
      var tooltip = x.rare ? ' data-tooltip="' + rareLabel + '" aria-label="' + rareLabel + '" tabindex="0"' : '';
      var cls = x.rare ? ' is-rare' + (x.near ? ' is-near' : '') : '';
      return '<li class="new-daily-statistics__guess' + cls + '"><span class="new-daily-statistics__finding-pill' + cls + '"' + tooltip + '><span>' + esc(x.word) + '</span><small>(' + esc(x.players) + ')</small></span></li>';
    }).join('');
  }
  function saladWords(items) {
    var words = items || [];
    var maxOrder = words.reduce(function (max, item) {
      return Math.max(max, Number(item.average_order) || 0);
    }, 0);
    return words.map(function (item) {
      var order = Number(item.average_order);
      var hasOrder = item.average_order != null && item.average_order !== '' && Number.isFinite(order);
      var width = hasOrder && maxOrder > 0 ? Math.max(4, Math.round(order / maxOrder * 100)) : 0;
      var tone = hasOrder ? ' is-solved' : ' is-missing';
      var complexityLabel = hasOrder ? decimal(order) : '—';
      return '<li class="new-daily-statistics__salad-word' + (hasOrder ? '' : ' is-missing') + '">' +
        '<span class="new-daily-statistics__word-pill' + tone + '">' + esc(item.word) + '</span>' +
        '<div class="new-daily-statistics__salad-bar"><i style="--bar-width:' + width + '%"></i></div>' +
        '<strong class="new-daily-statistics__complexity-value">' + esc(complexityLabel) + '</strong>' +
        '<span class="new-daily-statistics__hint-rate" data-tooltip="Доля игроков, взявших подсказку к этому слову" tabindex="0"><i class="ph ph-lightbulb" aria-hidden="true"></i> ' + esc(percent(item.hint_percent)) + '</span>' +
        '</li>';
    }).join('');
  }
  function longWords(items) {
    return (items || []).map(function (item) {
      var kind = item.kind || 'missing';
      var label = kind === 'rare' ? 'Находка вне зачёта' : kind === 'near' ? 'Почти ответ' : kind === 'extra' ? 'Находка не по теме' : kind === 'answer' ? 'Ответ' : 'Не найдено';
      var cls = kind === 'rare' ? ' is-rare' : kind === 'near' ? ' is-rare is-near' : kind === 'answer' ? ' is-answer' : kind === 'missing' ? ' is-missing' : '';
      return '<li class="new-daily-statistics__guess"><span class="new-daily-statistics__finding-pill' + cls + '" data-tooltip="' + esc(label) + '">' + esc(item.word) + '</span></li>';
    }).join('');
  }
  function ladderWords(items) {
    var words = (items || []).filter(function (item) { return !item.given; });
    var maxSeconds = words.reduce(function (max, item) {
      return Math.max(max, Number(item.median_time_seconds) || 0);
    }, 0);
    var maxLastPercent = words.reduce(function (max, item) {
      return Math.max(max, Number(item.last_percent) || 0);
    }, 0);
    return words.map(function (item) {
      var value = Number(item.median_time_seconds);
      var hasTime = item.median_time_seconds != null && item.median_time_seconds !== '' && Number.isFinite(value) && value >= 0;
      var width = hasTime && maxSeconds > 0 ? Math.max(4, Math.round(value / maxSeconds * 100)) : 0;
      var label = hasTime ? seconds(value) : '—';
      var lastPercent = percent(item.last_percent);
      var lastValue = Number(item.last_percent);
      var lastWidth = lastValue > 0 && maxLastPercent > 0
        ? Math.max(4, Math.round(lastValue / maxLastPercent * 100))
        : 0;
      return '<li class="new-daily-statistics__ladder-word' + (hasTime ? '' : ' is-missing') + '">' +
        '<span class="new-daily-statistics__word-pill' + (hasTime ? '' : ' is-missing') + '">' + esc(item.word) + '</span>' +
        '<strong data-tooltip="Время перед вводом слова" tabindex="0"><i class="ph ph-hourglass" aria-hidden="true"></i> ' + esc(label) + '</strong>' +
        '<span class="new-daily-statistics__ladder-last" data-tooltip="Доля игроков, отгадавших это слово последним" tabindex="0"><i class="ph ph-flag-checkered" aria-hidden="true"></i> ' + esc(lastPercent) + '</span>' +
        '<span class="new-daily-statistics__hint-rate" data-tooltip="Доля игроков, взявших подсказку к этому слову" tabindex="0"><i class="ph ph-lightbulb" aria-hidden="true"></i> ' + esc(percent(item.hint_percent)) + '</span>' +
        '<div class="new-daily-statistics__ladder-bar" data-tooltip="Сложность слова" tabindex="0"><i style="--bar-width:' + width + '%"></i></div>' +
        '<div class="new-daily-statistics__ladder-last-bar" data-tooltip="Доля игроков, отгадавших это слово последним" tabindex="0"><i style="--bar-width:' + lastWidth + '%"></i></div>' +
        '</li>';
    }).join('');
  }
  function histogram(items) {
    var rows = items || [];
    if (!rows.length) return '';
    var accessibleRows = rows.map(function (x) {
      var label = String(x.label == null ? x.attempts : x.label);
      var count = Number(x.count) || 0;
      return '<li><span>' + esc(label) + '</span><span>' + esc(count + ' ' + playerWord(count) + ' (' + percent(x.percent) + ')') + '</span></li>';
    }).join('');
    return '<div class="new-daily-statistics__histogram"><canvas data-attempts-chart role="img" aria-label="' + esc(T('Распределение попыток')) + '"></canvas><div data-attempts-chart-fallback hidden></div><ul class="new-visually-hidden" data-attempts-chart-data>' + accessibleRows + '</ul></div>';
  }
  function renderHistogramFallback(root, rows) {
    var canvas = root.querySelector('[data-attempts-chart]');
    var fallback = root.querySelector('[data-attempts-chart-fallback]');
    if (!canvas || !fallback) return;
    var max = rows.reduce(function (value, item) { return Math.max(value, Number(item.count) || 0); }, 0);
    var chartWidth = 900;
    var chartHeight = 220;
    var left = 8;
    var bottom = 190;
    var plotHeight = 166;
    var slot = (chartWidth - left * 2) / rows.length;
    var accent = window.getComputedStyle(root).getPropertyValue('--accent').trim() || '#7c3aed';
    var muted = window.getComputedStyle(root).getPropertyValue('--muted').trim() || '#697386';
    var bars = rows.map(function (item, index) {
      var count = Number(item.count) || 0;
      var label = String(item.label == null ? item.attempts : item.label);
      var height = max ? count / max * plotHeight : 0;
      var x = left + index * slot + slot * .2;
      var width = Math.max(2, slot * .6);
      var y = bottom - height;
      var showLabel = index === 0 || index === rows.length - 1 || index % 5 === 0;
      return '<rect x="' + x.toFixed(2) + '" y="' + y.toFixed(2) + '" width="' + width.toFixed(2) + '" height="' + height.toFixed(2) + '" rx="3" fill="' + esc(accent) + '"><title>' + esc(label + ': ' + count + ' ' + playerWord(count) + ' (' + percent(item.percent) + ')') + '</title></rect>' +
        (showLabel ? '<text x="' + (x + width / 2).toFixed(2) + '" y="210" text-anchor="middle" fill="' + esc(muted) + '">' + esc(label) + '</text>' : '');
    }).join('');
    fallback.innerHTML = '<svg viewBox="0 0 ' + chartWidth + ' ' + chartHeight + '" preserveAspectRatio="none" role="img" aria-label="' + esc(T('Распределение попыток')) + '">' +
      '<line x1="' + left + '" y1="' + bottom + '" x2="' + (chartWidth - left) + '" y2="' + bottom + '" stroke="' + esc(muted) + '" stroke-opacity=".35"></line>' + bars + '</svg>';
    canvas.hidden = true;
    fallback.hidden = false;
  }
  function renderHistogram(root, items, attempt) {
    var canvas = root.querySelector('[data-attempts-chart]');
    if (!canvas) return;
    var rows = items || [];
    if (!window.Chart) {
      if ((attempt || 0) < 20) {
        window.setTimeout(function () { renderHistogram(root, rows, (attempt || 0) + 1); }, 250);
      } else {
        renderHistogramFallback(root, rows);
        console.warn('Chart.js unavailable; using the histogram fallback.');
      }
      return;
    }
    if (root.__dailyHistogram) root.__dailyHistogram.destroy();
    var styles = window.getComputedStyle(root);
    var accent = styles.getPropertyValue('--accent').trim() || '#7c3aed';
    var border = styles.getPropertyValue('--border').trim() || '#d8dbe2';
    var muted = styles.getPropertyValue('--muted').trim() || '#697386';
    try {
      root.__dailyHistogram = new window.Chart(canvas, {
      type: 'bar',
      data: {
        labels: rows.map(function (x) { return String(x.label == null ? x.attempts : x.label); }),
        datasets: [{
          data: rows.map(function (x) { return Number(x.count) || 0; }),
          backgroundColor: accent,
          borderRadius: 3,
          borderSkipped: false,
          barPercentage: .62,
          categoryPercentage: .92,
          maxBarThickness: 12
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        interaction: { mode: 'index', intersect: false },
        layout: { padding: { top: 6, right: 2, bottom: 0, left: 2 } },
        plugins: {
          legend: { display: false },
          tooltip: {
            displayColors: false,
            callbacks: {
              title: function (contexts) {
                var item = rows[contexts[0].dataIndex];
                return String(item.label == null ? item.attempts : item.label);
              },
              label: function (context) {
                var item = rows[context.dataIndex];
                var count = Number(item.count) || 0;
                return count + ' ' + playerWord(count) + ' (' + percent(item.percent) + ')';
              }
            }
          }
        },
        scales: {
          x: {
            grid: { display: false },
            border: { color: border },
            ticks: {
              color: muted,
              font: { size: 11 },
              maxRotation: 0,
              autoSkip: false,
              callback: function (value, index) {
                return index === 0 || index === rows.length - 1 || index % 5 === 0 ? this.getLabelForValue(value) : '';
              }
            }
          },
          y: { beginAtZero: true, display: false, grid: { color: border } }
        }
      }
      });
    } catch (error) {
      renderHistogramFallback(root, rows);
      console.error('Unable to render the attempts histogram.', error);
    }
  }
  // Криптики and the advent hunt: one answer a day, the same statistics.
  function isSingleAnswer(data) {
    return data.kind === 'cryptic' || data.kind === 'advent';
  }
  function hasAttempts(data) {
    return data.kind === 'alphabet' || data.kind === 'censorly' || isSingleAnswer(data);
  }
  function render(root, data) {
    var summary = data.summary || {};
    var html = '<h2 class="new-daily-statistics__title">' + esc(T('Статистика')) + '</h2>';
    if (data.exclusion_notice) {
      html += '<p class="new-daily-statistics__exclusion" role="note">' + esc(data.exclusion_notice) + '</p>';
    }
    // A day without hints (every advent day, a cryptic without a breakdown) has four tiles.
    var noHints = isSingleAnswer(data) && summary.without_hints_percent == null;
    html += '<div class="new-daily-statistics__summary new-daily-statistics__summary--' + esc(data.kind || '') +
      (noHints ? ' new-daily-statistics__summary--no-hints' : '') + '">' +
      metric(T('Решили'), summary.solved || data.solved || 0) +
      timeMetric(data, summary);
    if (hasAttempts(data)) html += attemptsMetric(data, summary);
    if (isSingleAnswer(data)) html += metric(T('С первой попытки'), percent(summary.first_try_percent));
    if (!noHints) {
      html += metric(T('Без подсказок'), percent(summary.without_hints_percent));
    }
    html += '</div>';
    if (data.kind === 'salad') {
      html += section('Сложность слов', '<p class="new-daily-statistics__hint">Сложность считается как среднее значение порядкового номера, под которым это слово было найдено.</p><ul class="new-daily-statistics__list new-daily-statistics__list--salad">' + saladWords(data.words) + '</ul>');
      if ((data.popular_findings || []).length) html += '<div class="new-daily-statistics__salad-findings">' + section('Популярные находки', '<ul class="new-daily-statistics__list new-daily-statistics__list--guesses">' + popularity(data.popular_findings) + '</ul>') + '</div>';
      if ((data.long_words || []).length) {
        html += '<div class="new-daily-statistics__salad-long"><h3>Длинные находки</h3>' +
          '<ul class="new-daily-statistics__list new-daily-statistics__list--guesses">' + longWords(data.long_words) + '</ul></div>';
      }
    } else if (data.kind === 'ladder') {
      html += section('Сложность слов', '<p class="new-daily-statistics__hint">Медианное активное время от предыдущего успешно разгаданного слова игрока до этого слова. И процент решений, закончивших Лесенку на этом слове.</p><ul class="new-daily-statistics__list new-daily-statistics__list--ladder">' + ladderWords(data.words) + '</ul>');
    } else if (data.kind === 'alphabet') {
      html += '<div class="new-daily-statistics__body">' +
        section('Распределение попыток', histogram(data.distribution)) +
        ((data.guesses || []).length ? section('Популярные догадки', '<ul class="new-daily-statistics__list new-daily-statistics__list--guesses">' + popularity(data.guesses) + '</ul>') : '') +
        ((data.above_words || []).length ? section('Слово сверху перед взятием', '<ul class="new-daily-statistics__list new-daily-statistics__list--guesses">' + popularity(data.above_words) + '</ul>') : '') +
        ((data.below_words || []).length ? section('Слово снизу перед взятием', '<ul class="new-daily-statistics__list new-daily-statistics__list--guesses">' + popularity(data.below_words) + '</ul>') : '') +
        '</div>';
    } else if (isSingleAnswer(data)) {
      html += '<div class="new-daily-statistics__body">' +
        section(T('Распределение попыток'), histogram(data.distribution)) +
        ((data.guesses || []).length ? section(T('Популярные неверные ответы'), '<ul class="new-daily-statistics__list new-daily-statistics__list--guesses">' + popularity(data.guesses) + '</ul>') : '') +
        '</div>';
    } else if (data.kind === 'censorly') {
      html += '<div class="new-daily-statistics__body">' +
        section(T('Распределение попыток'), histogram(data.distribution)) +
        ((data.popular_words || []).length ? section('Популярные слова', '<ul class="new-daily-statistics__list new-daily-statistics__list--guesses">' + popularity(data.popular_words) + '</ul>') : '') +
        ((data.last_words || []).length ? section('Последняя догадка перед победой', '<ul class="new-daily-statistics__list new-daily-statistics__list--guesses">' + popularity(data.last_words) + '</ul>') : '') +
        '</div>';
    }
    root.innerHTML = html;
    root.hidden = false;
    shareAchievements(root, data);
    if (hasAttempts(data)) {
      window.requestAnimationFrame(function () { renderHistogram(root, data.distribution); });
    }
  }
  // The same phrases go into «Ваш результат», its copied text and the story card.
  function resultBlock(root) {
    var layout = root.closest('.new-daily-results-layout');
    return (layout && layout.querySelector('[data-raddle-result]')) || document.querySelector('[data-raddle-result]');
  }
  function shareAchievements(root, data) {
    var actions = window.DailyShareActions;
    var block = resultBlock(root);
    if (!actions || typeof actions.setAchievements !== 'function' || !block) return;
    actions.setAchievements(block, (data.achievements || []).map(function (x) { return x.emoji + ' ' + T(x.text); }));
  }
  function boot(root) {
    if (root.__dailyStatisticsBooted) return;
    root.__dailyStatisticsBooted = true;
    var requested = false;
    var staleRetries = 3;
    function load() {
      fetch(root.getAttribute('data-statistics-url'), {credentials: 'same-origin', headers: {'X-Requested-With': 'XMLHttpRequest'}})
        .then(function (response) { if (!response.ok) throw new Error('statistics unavailable'); return response.json(); })
        .then(function (data) {
          render(root, data);
          // A just-finished player may get the previous cached generation;
          // ask again so the cohort figures and achievements include them.
          if (data._stale && staleRetries > 0 && root.isConnected) {
            staleRetries -= 1;
            window.setTimeout(load, 2500);
          }
        })
        .catch(function () { requested = false; });
    }
    function tryLoad() {
      if (!root.isConnected) return;
      var result = document.querySelector('[data-raddle-result]:not([hidden])');
      if (!result || requested) return;
      requested = true;
      load();
    }
    tryLoad();
    var timer = window.setInterval(tryLoad, 300);
    window.setTimeout(function () { window.clearInterval(timer); }, 30000);
    // Games often take >30s; also load when the result card is unhidden.
    var result = document.querySelector('[data-raddle-result]');
    if (result && window.MutationObserver) {
      new MutationObserver(function () { tryLoad(); }).observe(result, {
        attributes: true,
        attributeFilter: ['hidden'],
      });
    }
  }
  document.querySelectorAll('[data-daily-statistics]').forEach(boot);
  if (window.MutationObserver) {
    new MutationObserver(function (mutations) {
      mutations.forEach(function (mutation) {
        Array.prototype.forEach.call(mutation.addedNodes, function (node) {
          if (node.nodeType !== 1) return;
          if (node.matches && node.matches('[data-daily-statistics]')) boot(node);
          if (node.querySelectorAll) node.querySelectorAll('[data-daily-statistics]').forEach(boot);
        });
      });
    }).observe(document.body, {childList: true, subtree: true});
  }
}());
