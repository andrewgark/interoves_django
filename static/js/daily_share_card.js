'use strict';

(function (root) {
  var WIDTH = 1080;
  var HEIGHT = 1920;
  var VERSION = '7';
  var FONT = "DejaVu Sans, Noto Sans, Segoe UI, Arial, sans-serif";
  var LOGO_SIZE = 56;
  var LOGO_GAP = 16;
  var LOGO_DATA_URI = 'data:image/png;base64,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';

  var PALETTE = {
    bg: '#F7F4EF',
    ink: '#1A1A1A',
    muted: '#5C6560',
    accent: '#2F6F4E',
    accentSoft: '#1F6F5E',
    cell: '#FFFFFF',
    line: '#D7D0C6',
    green: '#2F9E6B',
    yellow: '#C9A227',
    red: '#C45C4A',
    given: '#1F6F5E',
    givenFill: '#E4EFE8',
    empty: '#E7E1D8',
    gaveUp: '#A39C93',
    noticeFill: '#EFECE7',
    prize: '#C9A227',
    prizeFill: '#FBF1D2',
    prizeInk: '#7A5B0B',
  };

  var KIND_COLORS = {
    ladder: '#2F6F4E',
    salad: '#2F6F4E',
    alphabetty: '#3B6EA5',
    censorly: '#6B5424',
    cryptic: '#6B45B5',
    poroshki: '#8A4F7D',
    advent: '#1F6B4A',
  };

  var cache = { key: '', blob: null };

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&apos;');
  }

  function mulberry32(seed) {
    var a = seed >>> 0;
    return function () {
      a |= 0;
      a = (a + 0x6D2B79F5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function wrapText(text, maxChars) {
    var words = String(text || '').split(/\s+/).filter(Boolean);
    var lines = [];
    var current = '';
    words.forEach(function (word) {
      var trial = current ? current + ' ' + word : word;
      if (trial.length <= maxChars) {
        current = trial;
      } else {
        if (current) lines.push(current);
        current = word;
      }
    });
    if (current) lines.push(current);
    return lines.length ? lines : [''];
  }

  function textLines(x, y, lines, attrs) {
    return lines.map(function (line, i) {
      return '<text x="' + x + '" y="' + (y + i * (attrs.lh || 48)) + '" ' + attrs.prop + '>' +
        esc(line) + '</text>';
    }).join('');
  }

  function roundedRect(x, y, w, h, r, fill, extra) {
    return '<rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + h +
      '" rx="' + r + '" ry="' + r + '" fill="' + fill + '" ' + (extra || '') + '/>';
  }

  function stateFill(state) {
    if (state === 'green') return PALETTE.green;
    if (state === 'yellow') return PALETTE.yellow;
    if (state === 'red') return PALETTE.red;
    if (state === 'given') return PALETTE.givenFill;
    return PALETTE.empty;
  }

  function stateStroke(state) {
    if (state === 'given') return PALETTE.given;
    if (state === 'empty') return PALETTE.line;
    return 'none';
  }

  function saladFill(hintCount) {
    var n = Math.max(0, Number(hintCount) || 0);
    if (n <= 0) return PALETTE.green;
    if (n === 1) return PALETTE.yellow;
    if (n === 2) return '#D0893B';
    return PALETTE.red;
  }

  function kindAccent(kind) {
    return KIND_COLORS[kind] || PALETTE.accent;
  }

  function decoBackground(payload) {
    var kind = payload.kind || payload.game_kind;
    var accent = kindAccent(kind);
    var rng = mulberry32(Number(payload.seed) || 0);
    var parts = [
      '<rect width="' + WIDTH + '" height="' + HEIGHT + '" fill="' + PALETTE.bg + '"/>',
      '<rect width="' + WIDTH + '" height="10" fill="' + accent + '"/>',
    ];
    if (kind === 'ladder') {
      var i;
      for (i = 0; i < 7; i += 1) {
        var y = 280 + i * 210;
        var w = 420 + rng() * 280;
        var x = rng() < 0.5 ? -80 : WIDTH - w + 80;
        parts.push(roundedRect(x, y, w, 96, 18, accent, 'opacity="0.06"'));
      }
    } else if (kind === 'salad') {
      var i;
      for (i = 0; i < 6; i += 1) {
        var size = 90 + rng() * 140;
        var sx = rng() < 0.5 ? -40 : WIDTH - size + 40;
        var sy = 300 + rng() * 1180;
        parts.push(roundedRect(sx, sy, size, size, 22, accent, 'opacity="0.06"'));
      }
    } else if (kind === 'censorly') {
      censorlyDecor(parts, rng);
    } else if (kind === 'cryptic') {
      crypticDecor(parts, rng, accent);
    } else if (kind === 'poroshki') {
      poroshkiDecor(parts, rng, accent);
    } else if (kind === 'advent') {
      adventDecor(parts, rng, accent);
    } else {
      alphabettyDecor(parts, payload, rng, accent);
    }
    return parts.join('');
  }

  function censorlyDecor(parts, rng) {
    var ink = '#1A1A1A';
    var i;
    parts.push('<rect width="' + WIDTH + '" height="10" fill="' + ink + '"/>');
    parts.push('<rect y="10" width="' + WIDTH + '" height="5" fill="' + PALETTE.yellow + '"/>');
    for (i = 0; i < 9; i += 1) {
      var w = 140 + rng() * 260;
      var h = 16 + rng() * 14;
      var x = rng() < 0.5 ? -36 : WIDTH - w + 36;
      var y = 240 + rng() * 1280;
      parts.push(roundedRect(x, y, w, h, 3, ink, 'opacity="0.08"'));
    }
  }

  // Corners of a crossword: small grids of white and filled cells off the edges.
  function crypticDecor(parts, rng, accent) {
    var cell = 54;
    var spots = [
      { x: -cell * 1.6, y: 300 + rng() * 120 },
      { x: WIDTH - cell * 3.4, y: 760 + rng() * 160 },
      { x: -cell * 1.2, y: 1240 + rng() * 140 },
    ];
    spots.forEach(function (spot) {
      var r;
      var c;
      for (r = 0; r < 5; r += 1) {
        for (c = 0; c < 5; c += 1) {
          var x = spot.x + c * cell;
          var y = spot.y + r * cell;
          var dark = rng() < 0.3;
          parts.push(
            '<rect x="' + x.toFixed(1) + '" y="' + y.toFixed(1) + '" width="' + cell + '" height="' + cell +
            '" fill="' + (dark ? accent : 'none') + '" stroke="' + accent + '" stroke-width="3" opacity="' +
            (dark ? '0.08' : '0.10') + '"/>'
          );
        }
      }
    });
  }

  // Grains of rice scattered off the edges: short rounded strokes at random angles.
  function poroshkiDecor(parts, rng, accent) {
    var i;
    for (i = 0; i < 34; i += 1) {
      var left = rng() < 0.5;
      var x = left ? rng() * 150 - 20 : WIDTH - rng() * 150 + 20;
      var y = 240 + rng() * 1320;
      var len = 26 + rng() * 18;
      var angle = Math.round(rng() * 180);
      parts.push(
        '<rect x="' + (x - len / 2).toFixed(1) + '" y="' + (y - 7).toFixed(1) + '" width="' + len.toFixed(1) +
        '" height="14" rx="7" fill="' + accent + '" opacity="0.09" transform="rotate(' + angle + ' ' +
        x.toFixed(1) + ' ' + y.toFixed(1) + ')"/>'
      );
    }
  }

  // Snow and a few fir trees along the edges; a red stripe under the green one.
  function adventDecor(parts, rng, accent) {
    var i;
    parts.push('<rect y="10" width="' + WIDTH + '" height="5" fill="' + PALETTE.red + '"/>');
    for (i = 0; i < 46; i += 1) {
      var r = 4 + rng() * 9;
      parts.push(
        '<circle cx="' + (rng() * WIDTH).toFixed(1) + '" cy="' + (220 + rng() * 1340).toFixed(1) +
        '" r="' + r.toFixed(1) + '" fill="' + accent + '" opacity="' + (0.05 + rng() * 0.07).toFixed(2) + '"/>'
      );
    }
    for (i = 0; i < 4; i += 1) {
      var h = 170 + rng() * 120;
      var w = h * 0.62;
      var x = i % 2 ? WIDTH - w * 0.55 : -w * 0.45;
      var y = 380 + i * 300 + rng() * 80;
      var tiers = '';
      var t;
      for (t = 0; t < 3; t += 1) {
        var top = y + t * h * 0.24;
        var half = w * (0.3 + t * 0.1);
        tiers += 'M' + (x + w / 2).toFixed(1) + ' ' + top.toFixed(1) +
          ' L' + (x + w / 2 + half).toFixed(1) + ' ' + (top + h * 0.42).toFixed(1) +
          ' L' + (x + w / 2 - half).toFixed(1) + ' ' + (top + h * 0.42).toFixed(1) + ' Z ';
      }
      parts.push('<path d="' + tiers + '" fill="' + accent + '" opacity="0.09"/>');
    }
  }

  function alphabettyDecor(parts, payload, rng, accent) {
    var letters = 'АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ';
    var variant = Number(payload.variant);
    if (!isFinite(variant)) variant = (Number(payload.seed) || 0) % 3;
    variant = ((variant % 3) + 3) % 3;
    var count = variant === 1 ? 12 : variant === 2 ? 20 : 9;
    var i;
    if (variant === 1) {
      var cx = WIDTH / 2;
      var cy = 980;
      var radius = 340;
      for (i = 0; i < count; i += 1) {
        var ang = (Math.PI * 2 * i) / count - Math.PI / 2;
        var ch = letters.charAt((Number(payload.seed) + i * 7) % letters.length);
        parts.push(
          '<text x="' + (cx + Math.cos(ang) * radius) + '" y="' + (cy + Math.sin(ang) * radius) +
          '" text-anchor="middle" font-family="' + FONT + '" font-size="92" font-weight="700" fill="' +
          accent + '" opacity="0.14">' + esc(ch) + '</text>'
        );
      }
      return;
    }
    if (variant === 2) {
      var cols = 5;
      var rows = 4;
      var startX = 140;
      var startY = 620;
      for (i = 0; i < cols * rows; i += 1) {
        var col = i % cols;
        var row = Math.floor(i / cols);
        var letter = letters.charAt((Number(payload.seed) + i * 3) % letters.length);
        parts.push(
          '<text x="' + (startX + col * 180) + '" y="' + (startY + row * 210) +
          '" font-family="' + FONT + '" font-size="120" font-weight="700" fill="' +
          accent + '" opacity="' + (0.07 + (i % 3) * 0.03) + '">' + esc(letter) + '</text>'
        );
      }
      return;
    }
    for (i = 0; i < count; i += 1) {
      var ch2 = letters.charAt((Number(payload.seed) + i * 11) % letters.length);
      var x = 80 + rng() * 880;
      var y = 520 + rng() * 980;
      var size = 140 + rng() * 180;
      parts.push(
        '<text x="' + x + '" y="' + y + '" font-family="' + FONT + '" font-size="' + size +
        '" font-weight="700" fill="' + accent + '" opacity="' + (0.06 + rng() * 0.08) +
        '" transform="rotate(' + (rng() * 36 - 18) + ' ' + x + ' ' + y + ')">' +
        esc(ch2) + '</text>'
      );
    }
  }

  // «⚡ Быстрее всех!»-style lines from the daily statistics, one pill each;
  // «🏳️ Пришлось сдаться» (payload.notice) is a grey pill above them.
  function achievementPills(payload, y, parts) {
    var pills = [];
    if (typeof payload.notice === 'string' && payload.notice) {
      pills.push({ line: payload.notice, fill: PALETTE.noticeFill, stroke: PALETTE.gaveUp, ink: PALETTE.muted });
    }
    (Array.isArray(payload.achievements) ? payload.achievements : [])
      .filter(function (line) { return typeof line === 'string' && line; })
      .slice(0, 2)
      .forEach(function (line) {
        pills.push({ line: line, fill: PALETTE.prizeFill, stroke: PALETTE.prize, ink: PALETTE.prizeInk });
      });
    pills.forEach(function (pill) {
      var fontSize = 38;
      var width = Math.min(WIDTH - 160, Math.round(Array.from(pill.line).length * fontSize * 0.6 + 96));
      var height = 76;
      parts.push(roundedRect(
        (WIDTH - width) / 2, y, width, height, height / 2, pill.fill,
        'stroke="' + pill.stroke + '" stroke-width="3"'
      ));
      parts.push(
        '<text x="' + (WIDTH / 2) + '" y="' + (y + height / 2 + fontSize * 0.36) +
        '" text-anchor="middle" font-family="' + FONT + '" font-size="' + fontSize +
        '" font-weight="700" fill="' + pill.ink + '">' + esc(pill.line) + '</text>'
      );
      y += height + 18;
    });
    return pills.length ? y + 14 : y;
  }

  function headerBlock(payload, accent) {
    var dateLines = wrapText(payload.date_label || '', 28);
    var headlineLines = wrapText(payload.headline || '', 28);
    var y = 210;
    var parts = [];
    if (dateLines[0]) {
      parts.push(textLines(WIDTH / 2, y, dateLines, {
        lh: 42,
        prop: 'text-anchor="middle" font-family="' + FONT + '" font-size="32" fill="' + PALETTE.muted + '"',
      }));
      y += dateLines.length * 42 + 40;
    } else {
      y += 24;
    }
    parts.push(textLines(WIDTH / 2, y, headlineLines, {
      lh: 70,
      prop: 'text-anchor="middle" font-family="' + FONT + '" font-size="54" font-weight="700" fill="' + accent + '"',
    }));
    y += headlineLines.length * 70 + 28;
    y = achievementPills(payload, y, parts);
    var metadata = [];
    var english = (payload.locale || 'ru') === 'en';
    if (payload.theme) metadata.push((english ? 'Theme: ' : 'Тема: ') + payload.theme);
    if (payload.author) metadata.push((english ? 'Author: ' : 'Автор: ') + payload.author);
    if (payload.intro) metadata.push(payload.intro);
    metadata.forEach(function (text) {
      var lines = wrapText(text, 42).slice(0, 4);
      parts.push(textLines(WIDTH / 2, y, lines, {
        lh: 42,
        prop: 'text-anchor="middle" font-family="' + FONT + '" font-size="32" fill="' + PALETTE.muted + '"',
      }));
      y += lines.length * 42 + 12;
    });
    return { svg: parts.join(''), bottom: y };
  }

  function footerBlock(payload) {
    var statsLines = wrapText(payload.stats_line || '', 34);
    var y = 1588;
    var parts = [];
    if (statsLines[0]) {
      parts.push(textLines(WIDTH / 2, y, statsLines, {
        lh: 40,
        prop: 'text-anchor="middle" font-family="' + FONT + '" font-size="30" fill="' + PALETTE.muted + '"',
      }));
      y += statsLines.length * 40 + 36;
    }
    var brand = payload.brand || 'interoves.com';
    var fontSize = 34;
    var maxTextW = WIDTH - 120 - LOGO_SIZE - LOGO_GAP;
    var estimated = function (size) {
      return Math.max(brand.length, 1) * size * 0.56;
    };
    while (fontSize > 22 && estimated(fontSize) > maxTextW) fontSize -= 2;
    var textW = Math.max(200, estimated(fontSize));
    var groupW = LOGO_SIZE + LOGO_GAP + textW;
    var x0 = Math.max(48, (WIDTH - groupW) / 2);
    var logoY = 1720;
    if (LOGO_DATA_URI) {
      parts.push(
        '<image href="' + LOGO_DATA_URI + '" x="' + x0 + '" y="' + logoY +
        '" width="' + LOGO_SIZE + '" height="' + LOGO_SIZE + '"/>'
      );
    }
    parts.push(
      '<text x="' + (x0 + LOGO_SIZE + LOGO_GAP) + '" y="' + (logoY + 38) +
      '" text-anchor="start" font-family="' + FONT + '" font-size="' + fontSize +
      '" font-weight="700" fill="' + PALETTE.ink + '">' + esc(brand) + '</text>'
    );
    return parts.join('');
  }

  function ladderVisual(payload, top, bottom) {
    var steps = payload.steps || [];
    if (!steps.length) return '';
    var areaH = Math.max(240, bottom - top);
    var gap = steps.length > 10 ? 8 : 12;
    var stepH = Math.min(78, Math.floor((areaH - gap * (steps.length - 1)) / steps.length));
    stepH = Math.max(36, stepH);
    var maxLen = 1;
    steps.forEach(function (step) {
      maxLen = Math.max(maxLen, Number(step.length) || 1);
    });
    var minW = 280;
    var maxW = 820;
    var totalH = steps.length * stepH + (steps.length - 1) * gap;
    var y0 = top + Math.max(0, (areaH - totalH) / 2);
    var parts = [];
    steps.forEach(function (step, i) {
      var t = (Number(step.length) || 1) / maxLen;
      var w = Math.round(minW + (maxW - minW) * t);
      var x = (WIDTH - w) / 2;
      var y = y0 + i * (stepH + gap);
      var fill = stateFill(step.state);
      var stroke = stateStroke(step.state);
      var extra = stroke === 'none' ? '' : 'stroke="' + stroke + '" stroke-width="5"';
      parts.push(roundedRect(x, y, w, stepH, Math.min(16, stepH / 3), fill, extra));
      if (step.label) {
        var label = String(step.label);
        var fontSize = Math.min(stepH * 0.52, w / Math.max(1, label.length * 0.62));
        fontSize = Math.max(16, fontSize);
        var textFill = step.state === 'given' ? PALETTE.given : PALETTE.ink;
        parts.push(
          '<text x="' + (x + w / 2) + '" y="' + (y + stepH * 0.68) +
          '" text-anchor="middle" font-family="' + FONT + '" font-size="' + fontSize.toFixed(1) +
          '" font-weight="700" fill="' + textFill + '">' + esc(label) + '</text>'
        );
      }
    });
    return parts.join('');
  }

  function saladVisual(payload, top, bottom) {
    var letters = payload.grid || [];
    var results = payload.word_results || [];
    var count = results.length || Number(payload.word_count) || 0;
    if (!letters.length && !count) return '';
    var areaH = Math.max(240, bottom - top);
    var cell = 148;
    var gap = 16;
    var gridSize = cell * 4 + gap * 3;
    var tileGap = 12;
    var tile = count
      ? Math.min(64, Math.floor((820 - tileGap * Math.max(0, count - 1)) / Math.max(1, count)))
      : 0;
    tile = count ? Math.max(24, tile) : 0;
    var between = letters.length && count ? 40 : 0;
    var totalH = (letters.length ? gridSize : 0) + between + (count ? tile : 0);
    var y0 = top + Math.max(0, (areaH - totalH) / 2);
    var parts = [];
    var r;
    var c;
    if (letters.length) {
      var gx = (WIDTH - gridSize) / 2;
      for (r = 0; r < 4; r += 1) {
        for (c = 0; c < 4; c += 1) {
          var cx = gx + c * (cell + gap);
          var cy = y0 + r * (cell + gap);
          var letter = String(letters[r * 4 + c] || '');
          parts.push(roundedRect(
            cx,
            cy,
            cell,
            cell,
            24,
            PALETTE.cell,
            'stroke="' + PALETTE.line + '" stroke-width="4"'
          ));
          if (letter) {
            parts.push(
              '<text x="' + (cx + cell / 2) + '" y="' + (cy + cell * 0.68) +
              '" text-anchor="middle" font-family="' + FONT + '" font-size="' +
              Math.round(cell * 0.48) + '" font-weight="700" fill="' + PALETTE.ink + '">' +
              esc(letter) + '</text>'
            );
          }
        }
      }
    }
    if (count) {
      var rowW = count * tile + (count - 1) * tileGap;
      var tx = (WIDTH - rowW) / 2;
      var ty = y0 + (letters.length ? gridSize + between : 0);
      var i;
      for (i = 0; i < count; i += 1) {
        var item = results[i] || { hint_count: 0 };
        parts.push(roundedRect(
          tx + i * (tile + tileGap),
          ty,
          tile,
          tile,
          tile * 0.28,
          saladFill(item.hint_count),
          ''
        ));
      }
    }
    return parts.join('');
  }

  function attemptsWord(payload) {
    if (payload.attempts_word) return String(payload.attempts_word);
    var n = Math.max(0, Number(payload.attempts) || 0);
    if ((payload.locale || 'ru') === 'en') return n === 1 ? 'try' : 'tries';
    var n10 = n % 10;
    var n100 = n % 100;
    if (n10 === 1 && n100 !== 11) return 'попытка';
    if (n10 >= 2 && n10 <= 4 && n100 !== 12 && n100 !== 13 && n100 !== 14) return 'попытки';
    return 'попыток';
  }

  function censorlyRuns(raw) {
    var out = [];
    (raw || []).forEach(function (run) {
      if (!run) return;
      if (run.kind === 'mask') {
        var n = Math.max(1, Number(run.length) || 1);
        out.push({
          kind: 'mask',
          length: n,
          ending: String(run.ending || ''),
          title: !!run.title,
        });
        return;
      }
      if (run.kind === 'break') {
        out.push({ kind: 'break' });
        return;
      }
      var text = String(run.text || '');
      if (text) out.push({ kind: 'text', text: text });
    });
    return out;
  }

  function censorlyIsSpace(ch) {
    return /[\s\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]/.test(ch);
  }

  var CENSORLY_FONT = 'DejaVu Sans Mono, Liberation Mono, Consolas, monospace';
  var CENSORLY_CELL = 0.6;

  function censorlyRunWidth(run, fontSize) {
    if (run.kind === 'mask') {
      var lock = run.title ? fontSize * 0.68 : 0;
      return lock + run.length * fontSize * CENSORLY_CELL;
    }
    if (run.kind === 'break') return 0;
    return String(run.text || '').length * fontSize * CENSORLY_CELL;
  }

  function wrapCensorlyRuns(runs, maxWidth, fontSize) {
    var lines = [];
    var line = [];
    var used = 0;
    function pushLine() {
      if (!line.length) return;
      lines.push(line);
      line = [];
      used = 0;
    }
    runs.forEach(function (run) {
      if (run.kind === 'break') {
        pushLine();
        lines.push([run]);
        return;
      }
      var placed = run;
      if (!line.length && run.kind === 'text') {
        var trimmed = String(run.text).replace(/^[\s\u00a0\u2000-\u200a\u202f]+/, '');
        if (!trimmed) return;
        if (trimmed !== run.text) placed = { kind: 'text', text: trimmed };
      }
      var w = censorlyRunWidth(placed, fontSize);
      if (line.length && used + w > maxWidth) {
        pushLine();
        if (placed.kind === 'text') {
          var next = String(placed.text).replace(/^[\s\u00a0\u2000-\u200a\u202f]+/, '');
          if (!next) return;
          if (next !== placed.text) placed = { kind: 'text', text: next };
          w = censorlyRunWidth(placed, fontSize);
        }
      }
      line.push(placed);
      used += w;
    });
    pushLine();
    return lines;
  }

  function lineRunWidth(line, fontSize) {
    var width = 0;
    line.forEach(function (run) { width += censorlyRunWidth(run, fontSize); });
    return width;
  }

  function fitCensorlyRuns(runs, maxWidth, fontSize, maxLines) {
    var ellipsis = { kind: 'text', text: '…' };
    var ellW = censorlyRunWidth(ellipsis, fontSize);
    var lines = wrapCensorlyRuns(runs, maxWidth, fontSize);
    if (!lines.length) return [];

    function trimLine(line) {
      var next = line.slice();
      while (next.length && lineRunWidth(next, fontSize) + ellW > maxWidth) next.pop();
      next.push(ellipsis);
      return next;
    }

    if (lines.length <= maxLines) {
      var last = lines[lines.length - 1];
      if (lineRunWidth(last, fontSize) + ellW <= maxWidth) {
        last.push(ellipsis);
        return lines;
      }
      if (lines.length < maxLines) {
        lines.push([ellipsis]);
        return lines;
      }
      lines[lines.length - 1] = trimLine(last);
      return lines;
    }
    var kept = lines.slice(0, maxLines);
    kept[maxLines - 1] = trimLine(kept[maxLines - 1]);
    return kept;
  }

  function planCensorlyBody(runs, maxWidth, fontSize, maxPx, lineH, paraGap) {
    var wrapped = wrapCensorlyRuns(runs, maxWidth, fontSize);
    var ellipsis = { kind: 'text', text: '…' };
    var ellW = censorlyRunWidth(ellipsis, fontSize);
    var items = [];
    var used = 0;
    var pending = 0;
    var i;
    for (i = 0; i < wrapped.length; i += 1) {
      var line = wrapped[i];
      if (line.length === 1 && line[0].kind === 'break') {
        pending = paraGap;
        continue;
      }
      var extra = pending;
      pending = 0;
      if (items.length && used + extra + lineH > maxPx) break;
      items.push({ line: line.slice(), extra: extra });
      used += extra + lineH;
    }
    if (!items.length) return items;
    var last = items[items.length - 1];
    if (lineRunWidth(last.line, fontSize) + ellW <= maxWidth) {
      last.line.push(ellipsis);
    } else {
      var trimmed = last.line.slice();
      while (trimmed.length && lineRunWidth(trimmed, fontSize) + ellW > maxWidth) trimmed.pop();
      trimmed.push(ellipsis);
      last.line = trimmed;
    }
    return items;
  }

  function censorlyLock(x, baseline, fontSize) {
    var s = fontSize * 0.58;
    var left = x + fontSize * 0.08;
    var bodyH = s * 0.58;
    var bodyY = baseline - fontSize * 0.32 - bodyH * 0.42;
    var top = bodyY - s * 0.42;
    var color = '#6B5424';
    return (
      '<rect x="' + (left + s * 0.16).toFixed(1) + '" y="' + bodyY.toFixed(1) +
      '" width="' + (s * 0.68).toFixed(1) + '" height="' + bodyH.toFixed(1) +
      '" rx="' + Math.max(1, s * 0.1).toFixed(1) + '" fill="' + color + '"/>' +
      '<path d="M' + (left + s * 0.28).toFixed(1) + ' ' + (bodyY + 1).toFixed(1) +
      ' V' + (top + s * 0.22).toFixed(1) +
      ' A' + (s * 0.22).toFixed(1) + ' ' + (s * 0.22).toFixed(1) + ' 0 0 1 ' +
      (left + s * 0.72).toFixed(1) + ' ' + (top + s * 0.22).toFixed(1) +
      ' V' + (bodyY + 1).toFixed(1) +
      '" fill="none" stroke="' + color + '" stroke-width="' + Math.max(1.6, s * 0.14).toFixed(1) +
      '" stroke-linecap="round"/>'
    );
  }

  function drawCensorlyText(text, cursor, baseline, fontSize, ink) {
    var parts = [];
    var cell = fontSize * CENSORLY_CELL;
    var buf = '';
    function flush() {
      if (!buf) return;
      parts.push(
        '<text xml:space="preserve" x="' + cursor.toFixed(1) + '" y="' + baseline.toFixed(1) +
        '" font-family="' + CENSORLY_FONT + '" font-size="' + fontSize +
        '" fill="' + ink + '">' + esc(buf) + '</text>'
      );
      cursor += buf.length * cell;
      buf = '';
    }
    var i;
    for (i = 0; i < text.length; i += 1) {
      var ch = text.charAt(i);
      if (censorlyIsSpace(ch)) {
        flush();
        cursor += cell;
      } else {
        buf += ch;
      }
    }
    flush();
    return { svg: parts.join(''), cursor: cursor };
  }

  function drawCensorlyLine(line, x, baseline, fontSize, ink, clipState) {
    var parts = [];
    var cursor = x;
    var cell = fontSize * CENSORLY_CELL;
    line.forEach(function (run) {
      if (run.kind === 'break') return;
      if (run.kind === 'text') {
        var drawn = drawCensorlyText(run.text, cursor, baseline, fontSize, ink);
        parts.push(drawn.svg);
        cursor = drawn.cursor;
        return;
      }
      if (run.title) {
        parts.push(censorlyLock(cursor, baseline, fontSize));
        cursor += fontSize * 0.68;
      }
      var barW = Math.max(cell, run.length * cell);
      var barH = fontSize * 0.92;
      var barY = baseline - fontSize * 0.78;
      var radius = Math.max(1.5, fontSize * 0.04);
      var clipId = 'censorly-bar-' + (clipState.n++);
      parts.push(roundedRect(cursor, barY, barW, barH, radius, ink, ''));
      if (run.ending) {
        parts.push(
          '<clipPath id="' + clipId + '"><rect x="' + cursor.toFixed(1) + '" y="' + barY.toFixed(1) +
          '" width="' + barW.toFixed(1) + '" height="' + barH.toFixed(1) + '" rx="' +
          radius.toFixed(1) + '"/></clipPath>'
        );
        parts.push(
          '<text x="' + (cursor + barW).toFixed(1) + '" y="' + baseline.toFixed(1) +
          '" text-anchor="end" font-family="' + CENSORLY_FONT + '" font-size="' + fontSize +
          '" fill="#FFFFFF" clip-path="url(#' + clipId + ')">' + esc(run.ending) + '</text>'
        );
      }
      cursor += barW;
    });
    return parts.join('');
  }

  function censorlyVisual(payload, top, bottom) {
    var titleRuns = censorlyRuns(payload.article_title_runs);
    var leadRuns = censorlyRuns(payload.article_lead_runs);
    if (!titleRuns.length && !leadRuns.length) return '';
    var marginX = 72;
    var cardX = marginX;
    var cardW = WIDTH - marginX * 2;
    var areaTop = top + 8;
    var maxCardH = Math.max(320, bottom - areaTop - 8);
    var padX = 48;
    var padY = 40;
    var innerW = cardW - padX * 2;
    var titleSize = 52;
    var titleLines = [];
    if (titleRuns.length) {
      while (titleSize > 36) {
        titleLines = wrapCensorlyRuns(titleRuns, innerW, titleSize);
        if (titleLines.length <= 3) break;
        titleSize -= 4;
      }
      if (titleLines.length > 4) {
        titleLines = fitCensorlyRuns(titleRuns, innerW, titleSize, 4);
      }
    }
    var titleLh = Math.round(titleSize * 1.28);
    var bodySize = 30;
    var bodyLh = Math.round(bodySize * 1.34);
    var paraGap = Math.round(bodySize * 0.72);
    var titleAscent = Math.round(titleSize * 0.82);
    var afterTitle = leadRuns.length && titleLines.length ? Math.round(titleSize * 0.85) : titleLh;
    var titleBlock = titleLines.length
      ? titleAscent + (titleLines.length - 1) * titleLh + (leadRuns.length ? afterTitle : Math.round(titleSize * 0.28))
      : 0;
    var innerBudget = maxCardH - padY * 2;
    var maxBodyPx = Math.max(bodyLh, innerBudget - titleBlock);
    var bodyPlan = leadRuns.length
      ? planCensorlyBody(leadRuns, innerW, bodySize, maxBodyPx, bodyLh, paraGap)
      : [];
    var bodyHeight = 0;
    bodyPlan.forEach(function (item) { bodyHeight += item.extra + bodyLh; });
    var contentH = titleBlock + bodyHeight;
    var cardH = Math.min(maxCardH, Math.max(contentH + padY * 2, 420));
    var cardY = areaTop + Math.max(0, Math.floor((maxCardH - cardH) / 2));
    var x = cardX + padX;
    var clipState = { n: 0 };
    var parts = [
      '<defs>',
      '<filter id="censorly-sheet" x="-15%" y="-15%" width="130%" height="130%">' +
      '<feDropShadow dx="0" dy="14" stdDeviation="18" flood-color="#1A1A1A" flood-opacity="0.10"/>' +
      '</filter>',
      '<clipPath id="censorly-clip"><rect x="' + (cardX + 8) + '" y="' + (cardY + 8) +
      '" width="' + (cardW - 16) + '" height="' + (cardH - 16) + '" rx="22"/></clipPath>',
      '</defs>',
      roundedRect(cardX + 18, cardY + 18, cardW, cardH, 28, PALETTE.empty, ''),
      roundedRect(
        cardX, cardY, cardW, cardH, 28, '#FFFFFF',
        'stroke="' + PALETTE.line + '" stroke-width="2" filter="url(#censorly-sheet)"'
      ),
      '<g clip-path="url(#censorly-clip)">',
    ];
    var y = cardY + padY + titleAscent;
    var lastTitleBaseline = y;
    titleLines.forEach(function (line) {
      parts.push(drawCensorlyLine(line, x, y, titleSize, PALETTE.ink, clipState));
      lastTitleBaseline = y;
      y += titleLh;
    });
    var bodyBase = titleLines.length ? lastTitleBaseline + afterTitle : y;
    var bodyY = bodyBase;
    bodyPlan.forEach(function (item) {
      bodyY += item.extra;
      parts.push(drawCensorlyLine(item.line, x, bodyY, bodySize, PALETTE.ink, clipState));
      bodyY += bodyLh;
    });
    parts.push('</g>');
    return parts.join('');
  }

  var SERIF = 'DejaVu Serif, Noto Serif, Georgia, Times New Roman, serif';

  // Rough advance width of a serif line, in em: narrow letters and spaces count less.
  function serifWidth(text, fontSize) {
    var w = 0;
    Array.from(String(text || '')).forEach(function (ch) {
      if (ch === ' ') w += 0.3;
      else if (/[.,:;!'’|()\-]/.test(ch)) w += 0.32;
      else if (/[ШЩЖМЮшщжмю]/.test(ch)) w += 0.82;
      else if (/[А-ЯЁA-Z]/.test(ch)) w += 0.68;
      else w += 0.55;
    });
    return w * fontSize;
  }

  function wrapByWidth(words, maxWidth, fontSize) {
    var lines = [];
    var current = [];
    words.forEach(function (word) {
      var trial = current.concat([word]).join(' ');
      if (current.length && serifWidth(trial, fontSize) > maxWidth) {
        lines.push(current);
        current = [word];
      } else {
        current.push(word);
      }
    });
    if (current.length) lines.push(current);
    return lines;
  }

  function crypticCellFill(hints, gaveUp) {
    // «Сдаться»: ответ не найден самим, клетки серые.
    if (gaveUp) return PALETTE.gaveUp;
    var n = Math.max(0, Number(hints) || 0);
    if (n <= 0) return PALETTE.green;
    if (n === 1) return PALETTE.yellow;
    return PALETTE.red;
  }

  // Empty answer cells by the enumeration: «2-3» is two cells, a hyphen, three.
  function crypticCells(payload, centerX, y, maxWidth) {
    var groups = Array.isArray(payload.answer_groups) ? payload.answer_groups : [];
    if (!groups.length) return { svg: '', height: 0 };
    var sepW = function (s) { return s * 0.62; };
    var gapFor = function (s) { return Math.max(4, Math.round(s * 0.09)); };
    var widthOf = function (row, s) {
      var n = 0;
      row.forEach(function (g) { n += Math.max(1, Number(g[0]) || 1); });
      var rowSeps = row.length - 1;
      var gap = gapFor(s);
      return n * s + (n - rowSeps - 1) * gap + rowSeps * (sepW(s) + gap * 2);
    };
    // The largest cell (up to 92) at which every row fits.
    var fitSize = function (rowList) {
      var s = 92;
      while (s > 12 && rowList.some(function (row) { return widthOf(row, s) > maxWidth; })) s -= 2;
      return s;
    };
    var rows = [groups];
    var size = fitSize(rows);
    if (size < 44 && groups.length > 1) {
      // Long answers: one word per row, so the cells stay readable.
      rows = groups.map(function (g) { return [g]; });
      size = fitSize(rows);
    }
    var gap = gapFor(size);
    var fill = crypticCellFill(payload.hint_count, payload.gave_up);
    var parts = [];
    var rowY = y;
    rows.forEach(function (row) {
      var x = centerX - widthOf(row, size) / 2;
      row.forEach(function (g, gi) {
        var n = Math.max(1, Number(g[0]) || 1);
        var k;
        for (k = 0; k < n; k += 1) {
          parts.push(roundedRect(x.toFixed(1), rowY, size, size, Math.round(size * 0.16), fill, ''));
          x += size + (k < n - 1 ? gap : 0);
        }
        if (gi < row.length - 1) {
          x += gap;
          if (g[1] === '-') {
            parts.push(roundedRect(
              (x + sepW(size) * 0.18).toFixed(1), (rowY + size / 2 - size * 0.05).toFixed(1),
              (sepW(size) * 0.64).toFixed(1), (size * 0.1).toFixed(1), size * 0.05, PALETTE.muted, ''
            ));
          }
          x += sepW(size) + gap;
        }
      });
      rowY += size + gap * 2;
    });
    return { svg: parts.join(''), height: rowY - y - gap * 2 };
  }

  function crypticVisual(payload, top, bottom) {
    var accent = kindAccent('cryptic');
    var clue = String(payload.clue || '');
    var enumText = payload.enumeration ? '(' + payload.enumeration + ')' : '';
    if (!clue && !enumText) return '';
    var marginX = 72;
    var cardW = WIDTH - marginX * 2;
    var padX = 60;
    var innerW = cardW - padX * 2;
    var areaTop = top + 8;
    var maxCardH = Math.max(420, bottom - areaTop - 8);
    var words = clue.split(/\s+/).filter(Boolean);
    if (enumText) words.push(enumText);
    var fontSize = 64;
    var lines = wrapByWidth(words, innerW, fontSize);
    while (fontSize > 34 && lines.length > 5) {
      fontSize -= 4;
      lines = wrapByWidth(words, innerW, fontSize);
    }
    if (lines.length > 7) {
      // Cut the clue, never the enumeration after it.
      lines = lines.slice(0, 7);
      lines[6].push('…');
      if (enumText) lines[6].push(enumText);
    }
    var lh = Math.round(fontSize * 1.3);
    var markSize = 30;
    var markBlock = markSize + 42;
    var clueH = lines.length * lh;
    var cellsProbe = crypticCells(payload, WIDTH / 2, 0, innerW);
    var cellsGap = cellsProbe.height ? 64 : 0;
    var padY = 64;
    var contentH = markBlock + clueH + cellsGap + cellsProbe.height;
    var cardH = Math.min(maxCardH, contentH + padY * 2);
    var cardX = marginX;
    var cardY = areaTop + Math.max(0, Math.floor((maxCardH - cardH) / 2));
    var parts = [
      '<defs><filter id="cryptic-sheet" x="-15%" y="-15%" width="130%" height="130%">' +
      '<feDropShadow dx="0" dy="14" stdDeviation="18" flood-color="#1A1A1A" flood-opacity="0.10"/>' +
      '</filter></defs>',
      roundedRect(cardX + 18, cardY + 18, cardW, cardH, 28, PALETTE.empty, ''),
      roundedRect(
        cardX, cardY, cardW, cardH, 28, '#FFFFFF',
        'stroke="' + PALETTE.line + '" stroke-width="2" filter="url(#cryptic-sheet)"'
      ),
      roundedRect(cardX, cardY + 48, 10, cardH - 96, 5, accent, ''),
    ];
    var y = cardY + padY;
    parts.push(
      '<text x="' + (WIDTH / 2) + '" y="' + (y + markSize * 0.8) + '" text-anchor="middle" font-family="' + FONT +
      '" font-size="' + markSize + '" font-weight="700" letter-spacing="6" fill="' + accent + '">' +
      esc((payload.locale || 'ru') === 'en' ? 'CLUE' : 'ЗАГАДКА') + '</text>'
    );
    y += markBlock;
    lines.forEach(function (line, i) {
      var baseline = y + i * lh + fontSize * 0.95;
      var last = line[line.length - 1];
      var hasEnum = enumText && last === enumText && i === lines.length - 1;
      var main = (hasEnum ? line.slice(0, -1) : line).join(' ');
      parts.push(
        '<text x="' + (WIDTH / 2) + '" y="' + baseline.toFixed(1) + '" text-anchor="middle" font-family="' + SERIF +
        '" font-size="' + fontSize + '" fill="' + PALETTE.ink + '">' + esc(main) +
        (hasEnum ? '<tspan fill="' + PALETTE.muted + '">' + (main ? ' ' : '') + esc(enumText) + '</tspan>' : '') +
        '</text>'
      );
    });
    y += clueH + cellsGap;
    parts.push(crypticCells(payload, WIDTH / 2, Math.round(y), innerW).svg);
    return parts.join('');
  }

  // Порошок: three lines on a sheet and two syllable pills for the hidden fourth,
  // green without hints, yellow or red with them, grey after «Сдаться».
  function poroshkiVisual(payload, top, bottom) {
    var accent = kindAccent('poroshki');
    var poem = Array.isArray(payload.lines) ? payload.lines.filter(Boolean) : [];
    if (!poem.length) return '';
    var marginX = 72;
    var cardW = WIDTH - marginX * 2;
    var padX = 72;
    var innerW = cardW - padX * 2;
    var areaTop = top + 8;
    var maxCardH = Math.max(420, bottom - areaTop - 8);
    var fontSize = 60;
    // serifWidth runs a little short for lowercase Cyrillic; left-aligned lines
    // show it at the right edge, so they wrap with a margin to spare.
    var wrapW = innerW * 0.88;
    var wrapped = function (size) {
      var out = [];
      poem.forEach(function (line) {
        wrapByWidth(String(line).split(/\s+/).filter(Boolean), wrapW, size).forEach(function (words, i) {
          out.push({ text: words.join(' '), cont: i > 0 });
        });
      });
      return out;
    };
    var rows = wrapped(fontSize);
    while (fontSize > 40 && rows.length > poem.length) {
      fontSize -= 4;
      rows = wrapped(fontSize);
    }
    var lh = Math.round(fontSize * 1.45);
    var markSize = 30;
    var markBlock = markSize + 48;
    var pillH = Math.round(fontSize * 1.05);
    var pillW = Math.round(fontSize * 1.9);
    var pillGap = Math.round(fontSize * 0.3);
    var padY = 64;
    var contentH = markBlock + rows.length * lh + 18 + pillH;
    var cardH = Math.min(maxCardH, contentH + padY * 2);
    var cardX = marginX;
    var cardY = areaTop + Math.max(0, Math.floor((maxCardH - cardH) / 2));
    var textX = cardX + padX;
    var parts = [
      '<defs><filter id="poroshok-sheet" x="-15%" y="-15%" width="130%" height="130%">' +
      '<feDropShadow dx="0" dy="14" stdDeviation="18" flood-color="#1A1A1A" flood-opacity="0.10"/>' +
      '</filter></defs>',
      roundedRect(cardX + 18, cardY + 18, cardW, cardH, 28, PALETTE.empty, ''),
      roundedRect(
        cardX, cardY, cardW, cardH, 28, '#FFFFFF',
        'stroke="' + PALETTE.line + '" stroke-width="2" filter="url(#poroshok-sheet)"'
      ),
      roundedRect(cardX, cardY + 48, 10, cardH - 96, 5, accent, ''),
    ];
    var y = cardY + padY;
    parts.push(
      '<text x="' + textX + '" y="' + (y + markSize * 0.8) + '" font-family="' + FONT +
      '" font-size="' + markSize + '" font-weight="700" letter-spacing="6" fill="' + accent + '">ПОРОШОК</text>'
    );
    y += markBlock;
    rows.forEach(function (row, i) {
      parts.push(
        '<text x="' + (textX + (row.cont ? fontSize : 0)) + '" y="' + (y + i * lh + fontSize * 0.95).toFixed(1) +
        '" font-family="' + SERIF + '" font-size="' + fontSize + '" fill="' + PALETTE.ink + '">' + esc(row.text) + '</text>'
      );
    });
    y += rows.length * lh + 18;
    var fill = crypticCellFill(payload.hint_count, payload.gave_up);
    parts.push(roundedRect(textX, y, pillW, pillH, pillH / 2, fill, ''));
    parts.push(roundedRect(textX + pillW + pillGap, y, pillW, pillH, pillH / 2, fill, ''));
    return parts.join('');
  }

  function alphabettyVisual(payload, top, bottom) {
    var accent = kindAccent(payload.kind || 'alphabetty');
    var cy = (top + bottom) / 2;
    if (payload.attempts == null || payload.attempts === '') return '';
    var count = String(payload.attempts);
    var word = attemptsWord(payload);
    var fontSize = count.length > 3 ? 56 : 84;
    var wordSize = 32;
    return (
      '<circle cx="' + (WIDTH / 2) + '" cy="' + cy + '" r="176" fill="none" stroke="' +
      accent + '" stroke-width="10" opacity="0.35"/>' +
      '<text x="' + (WIDTH / 2) + '" y="' + (cy - 6) +
      '" text-anchor="middle" font-family="' + FONT + '" font-size="' + fontSize +
      '" font-weight="700" fill="' + PALETTE.ink + '">' +
      esc(count) + '</text>' +
      '<text x="' + (WIDTH / 2) + '" y="' + (cy + 52) +
      '" text-anchor="middle" font-family="' + FONT + '" font-size="' + wordSize +
      '" font-weight="600" fill="' + PALETTE.muted + '">' +
      esc(word) + '</text>'
    );
  }

  function buildShareCardSvg(payload) {
    payload = payload || {};
    var kind = payload.kind || payload.game_kind || 'ladder';
    var accent = kindAccent(kind);
    var header = headerBlock(payload, accent);
    var visualTop = header.bottom + 24;
    var visualBottom = 1540;
    var visual = '';
    if (kind === 'ladder') visual = ladderVisual(payload, visualTop, visualBottom);
    else if (kind === 'salad') visual = saladVisual(payload, visualTop, visualBottom);
    else if (kind === 'censorly') visual = censorlyVisual(payload, visualTop, visualBottom);
    else if (kind === 'cryptic') visual = crypticVisual(payload, visualTop, visualBottom);
    else if (kind === 'poroshki') visual = poroshkiVisual(payload, visualTop, visualBottom);
    else visual = alphabettyVisual(payload, visualTop, visualBottom);
    return (
      '<svg xmlns="http://www.w3.org/2000/svg" width="' + WIDTH + '" height="' + HEIGHT +
      '" viewBox="0 0 ' + WIDTH + ' ' + HEIGHT + '" role="img">' +
      decoBackground(payload) +
      header.svg +
      visual +
      footerBlock(payload) +
      '</svg>'
    );
  }

  // size: optional { width, height } for pictures other than the 9:16 result card.
  function rasterizeSvgToPngBlob(svgText, size) {
    var width = (size && size.width) || WIDTH;
    var height = (size && size.height) || HEIGHT;
    return new Promise(function (resolve, reject) {
      if (typeof Image === 'undefined' || typeof document === 'undefined') {
        reject(new Error('canvas-unavailable'));
        return;
      }
      var blob = new Blob([svgText], { type: 'image/svg+xml;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var img = new Image();
      img.onload = function () {
        try {
          var canvas = document.createElement('canvas');
          canvas.width = width;
          canvas.height = height;
          var ctx = canvas.getContext('2d');
          if (!ctx) throw new Error('canvas-context');
          ctx.fillStyle = PALETTE.bg;
          ctx.fillRect(0, 0, width, height);
          ctx.drawImage(img, 0, 0, width, height);
          if (typeof canvas.toBlob === 'function') {
            canvas.toBlob(function (png) {
              URL.revokeObjectURL(url);
              if (!png) reject(new Error('png-failed'));
              else resolve(png);
            }, 'image/png');
            return;
          }
          var dataUrl = canvas.toDataURL('image/png');
          URL.revokeObjectURL(url);
          var comma = dataUrl.indexOf(',');
          var binary = atob(dataUrl.slice(comma + 1));
          var bytes = new Uint8Array(binary.length);
          var i;
          for (i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
          resolve(new Blob([bytes], { type: 'image/png' }));
        } catch (err) {
          URL.revokeObjectURL(url);
          reject(err);
        }
      };
      img.onerror = function () {
        URL.revokeObjectURL(url);
        reject(new Error('svg-image-failed'));
      };
      img.src = url;
    });
  }

  function payloadKey(payload) {
    try {
      return JSON.stringify(payload || {});
    } catch (err) {
      return String(Date.now());
    }
  }

  function renderShareCardPng(payload) {
    var key = payloadKey(payload);
    if (cache.blob && cache.key === key) {
      return Promise.resolve(cache.blob);
    }
    return rasterizeSvgToPngBlob(buildShareCardSvg(payload)).then(function (blob) {
      cache = { key: key, blob: blob };
      return blob;
    });
  }

  function resetCache() {
    cache = { key: '', blob: null };
  }

  var api = {
    WIDTH: WIDTH,
    HEIGHT: HEIGHT,
    VERSION: VERSION,
    PALETTE: PALETTE,
    LOGO_DATA_URI: LOGO_DATA_URI,
    esc: esc,
    mulberry32: mulberry32,
    buildShareCardSvg: buildShareCardSvg,
    rasterizeSvgToPngBlob: rasterizeSvgToPngBlob,
    renderShareCardPng: renderShareCardPng,
    resetCache: resetCache,
  };

  root.DailyShareCard = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
