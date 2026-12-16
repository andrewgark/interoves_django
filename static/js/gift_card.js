'use strict';

/*
 * Gift card picture for a purchased Club subscription gift (1080×1350 PNG).
 *
 * The card is drawn here, in the browser: the server sends the code, the
 * term and the QR modules (computed on our server, never by a third-party
 * service), and the names and greeting the purchaser types never leave the
 * page. Rasterizing, clipboard and Web Share reuse the result share cards
 * (daily_share_card.js, daily_share_actions.js).
 */
(function (root) {
  var WIDTH = 1080;
  var HEIGHT = 1350;
  var SERIF = "Georgia, 'Times New Roman', 'Noto Serif', 'DejaVu Serif', serif";
  var SANS = "'Segoe UI', 'Helvetica Neue', Arial, 'Noto Sans', 'DejaVu Sans', sans-serif";
  var MONO = "'Noto Sans Mono', 'DejaVu Sans Mono', Menlo, Consolas, 'Courier New', monospace";
  var LIMITS = { to: 40, from: 40, message: 180 };

  var COLORS = {
    skyTop: '#0B3A2C',
    skyBottom: '#17604A',
    snow: '#F6F3EC',
    snowShade: '#E7E1D6',
    panel: '#FFFFFF',
    panelLine: '#E3DDD2',
    ink: '#14281F',
    muted: '#5C6560',
    accent: '#14513F',
    mint: '#CFE8DC',
    gold: '#E2B23A',
    goldInk: '#8A6512',
    wool: '#4FAF85',
    woolDark: '#3A9670',
    face: '#173D30',
    tree: '#0F4535',
    hat: '#C8463D',
    tile: '#EEF5F0',
    tileLine: '#BBD5C8',
    qr: '#10241C',
  };

  var COPY = {
    new_year: {
      title: 'С Новым годом!',
      subtitle: 'Тебе подарили клубную подписку Inter Oves',
      corner: { across: 'ЁЛКА', down: 'ЕС', column: 1 },
    },
    universal: {
      title: 'Поздравляем!',
      subtitle: 'Тебе подарили клубную подписку Inter Oves',
      corner: { across: 'КЛУБ', down: 'ОД', column: 0 },
    },
    kicker: 'КЛУБНАЯ ПОДПИСКА',
    codeLabel: 'Код подарка',
    steps: ['1. Наведи камеру на QR-код', '2. Войди в аккаунт Inter Oves', '3. Нажми «Активировать подарок»'],
    expires: 'Активировать до ',
  };

  function shareCard() {
    return root.DailyShareCard || globalThis.DailyShareCard;
  }

  function shareActions() {
    return root.DailyShareActions || globalThis.DailyShareActions;
  }

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&apos;');
  }

  // Typed text: no control characters (they are invalid in XML and would
  // break the picture), single spaces, at most `limit` characters.
  function cleanLine(value, limit) {
    var text = String(value == null ? '' : value)
      .replace(/[\u0000-\u001F\u007F\u2028\u2029]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    return Array.from(text).slice(0, limit).join('');
  }

  function cleanMessage(value, limit) {
    var paragraphs = String(value == null ? '' : value)
      .replace(/\r\n?/g, '\n')
      .split('\n')
      .map(function (line) { return cleanLine(line, limit); })
      .filter(Boolean);
    return Array.from(paragraphs.join('\n')).slice(0, limit).join('');
  }

  function hashSeed(text) {
    var h = 2166136261;
    var s = String(text || '');
    for (var i = 0; i < s.length; i += 1) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  function rng(seed) {
    var api = shareCard();
    if (api && typeof api.mulberry32 === 'function') return api.mulberry32(seed);
    var a = seed >>> 0;
    return function () {
      a = (a + 0x6D2B79F5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  // ---- Text measuring ----------------------------------------------------

  var measureContext = null;

  function fontCss(font, size) {
    return (font.style || 'normal') + ' ' + (font.weight || 400) + ' ' + size + 'px ' + font.family;
  }

  function estimateWidth(text, size, font) {
    var w = 0;
    Array.from(text).forEach(function (ch) {
      if (ch === ' ') w += 0.3;
      else if (/[A-ZА-ЯЁ0-9]/.test(ch)) w += 0.7;
      else if (/[.,:;'!|ilj«»]/.test(ch)) w += 0.32;
      else if (/[⺀-￿]/.test(ch) && !/[А-яЁё]/.test(ch)) w += 1;
      else w += 0.56;
    });
    if (font.family === MONO) w = Array.from(text).length * 0.62;
    return w * size * (font.weight >= 700 ? 1.06 : 1);
  }

  function textWidth(text, font, size) {
    if (!measureContext && typeof document !== 'undefined' && document.createElement) {
      try {
        var canvas = document.createElement('canvas');
        measureContext = canvas.getContext && canvas.getContext('2d');
      } catch (err) {
        measureContext = null;
      }
      if (!measureContext) measureContext = false;
    }
    if (measureContext) {
      measureContext.font = fontCss(font, size);
      // A small margin: the picture is drawn by the SVG renderer, not by
      // this canvas, and the two can round glyph widths differently.
      return measureContext.measureText(text).width * 1.03;
    }
    return estimateWidth(text, size, font);
  }

  function breakLongWord(word, font, size, maxWidth) {
    var parts = [];
    var current = '';
    Array.from(word).forEach(function (ch) {
      if (current && textWidth(current + ch, font, size) > maxWidth) {
        parts.push(current);
        current = ch;
      } else {
        current += ch;
      }
    });
    if (current) parts.push(current);
    return parts;
  }

  function wrapText(text, font, size, maxWidth) {
    var lines = [];
    String(text || '').split('\n').forEach(function (paragraph) {
      var current = '';
      paragraph.split(' ').filter(Boolean).forEach(function (word) {
        var pieces = textWidth(word, font, size) > maxWidth ? breakLongWord(word, font, size, maxWidth) : [word];
        pieces.forEach(function (piece) {
          var trial = current ? current + ' ' + piece : piece;
          if (current && textWidth(trial, font, size) > maxWidth) {
            lines.push(current);
            current = piece;
          } else {
            current = trial;
          }
        });
      });
      if (current) lines.push(current);
    });
    return lines;
  }

  function withEllipsis(line, font, size, maxWidth) {
    var chars = Array.from(line);
    while (chars.length && textWidth(chars.join('').replace(/\s+$/, '') + '…', font, size) > maxWidth) chars.pop();
    return chars.join('').replace(/[\s,.;:—-]+$/, '') + '…';
  }

  // One line: the largest size from maxSize down to minSize that fits, then an ellipsis.
  function fitLine(text, font, maxSize, minSize, maxWidth) {
    var size = maxSize;
    while (size > minSize && textWidth(text, font, size) > maxWidth) size -= 2;
    var line = text;
    if (textWidth(line, font, size) > maxWidth) line = withEllipsis(line, font, size, maxWidth);
    return { text: line, size: size };
  }

  // A paragraph block that must stay within maxLines and maxHeight.
  function fitBlock(text, font, opts) {
    var size = opts.maxSize;
    var lines;
    var lineHeight;
    for (;;) {
      lineHeight = Math.round(size * opts.lineRatio);
      var maxLines = Math.max(1, Math.min(opts.maxLines, Math.floor(opts.maxHeight / lineHeight)));
      lines = wrapText(text, font, size, opts.maxWidth);
      if (lines.length <= maxLines || size <= opts.minSize) {
        if (lines.length > maxLines) {
          lines = lines.slice(0, maxLines);
          lines[maxLines - 1] = withEllipsis(lines[maxLines - 1], font, size, opts.maxWidth);
        }
        break;
      }
      size -= 2;
    }
    return { lines: lines, size: size, lineHeight: lineHeight, height: lines.length * lineHeight };
  }

  // ---- Drawing -----------------------------------------------------------

  function textEl(x, y, text, font, size, fill, extra) {
    return '<text x="' + x + '" y="' + y + '" font-family="' + font.family + '" font-size="' + size +
      '" font-weight="' + (font.weight || 400) + '"' + (font.style ? ' font-style="' + font.style + '"' : '') +
      ' fill="' + fill + '"' + (extra || '') + '>' + esc(text) + '</text>';
  }

  // boxes: text rectangles the flakes keep away from, so letters stay clean.
  function snowfall(random, newYear, boxes) {
    var parts = [];
    var count = newYear ? 130 : 56;
    for (var i = 0; i < count; i += 1) {
      var x = Math.round(random() * WIDTH);
      var y = Math.round(random() * 760);
      var r = newYear ? 1.4 + random() * 4.2 : 2 + random() * 3;
      var opacity = (0.22 + random() * 0.6).toFixed(2);
      var hidden = (boxes || []).some(function (box) {
        return x > box[0] - 8 && x < box[2] + 8 && y > box[1] - 8 && y < box[3] + 8;
      });
      if (hidden) continue;
      if (newYear) {
        parts.push('<circle cx="' + x + '" cy="' + y + '" r="' + r.toFixed(1) + '" fill="#FFFFFF" opacity="' + opacity + '"/>');
      } else {
        // The all-year card: gold and mint confetti instead of snow.
        var fill = random() < 0.5 ? COLORS.gold : COLORS.mint;
        parts.push('<rect x="' + x + '" y="' + y + '" width="' + (r * 2.2).toFixed(1) + '" height="' + (r * 1.1).toFixed(1) +
          '" rx="1.5" fill="' + fill + '" opacity="' + (opacity * 0.8).toFixed(2) + '" transform="rotate(' +
          Math.round(random() * 180) + ' ' + x + ' ' + y + ')"/>');
      }
    }
    if (newYear) {
      [[64, 452, 26], [1012, 408, 30], [986, 96, 22], [300, 52, 16], [760, 40, 14]].forEach(function (flake) {
        parts.push(snowflake(flake[0], flake[1], flake[2]));
      });
    }
    return parts.join('');
  }

  function snowflake(cx, cy, r) {
    var arms = '';
    for (var k = 0; k < 6; k += 1) {
      var a = (Math.PI / 3) * k;
      var x2 = cx + Math.cos(a) * r;
      var y2 = cy + Math.sin(a) * r;
      var bx = cx + Math.cos(a) * r * 0.55;
      var by = cy + Math.sin(a) * r * 0.55;
      arms += 'M' + cx + ' ' + cy + 'L' + x2.toFixed(1) + ' ' + y2.toFixed(1);
      [-0.6, 0.6].forEach(function (d) {
        arms += 'M' + bx.toFixed(1) + ' ' + by.toFixed(1) + 'L' +
          (bx + Math.cos(a + d) * r * 0.3).toFixed(1) + ' ' + (by + Math.sin(a + d) * r * 0.3).toFixed(1);
      });
    }
    return '<path d="' + arms + '" stroke="#FFFFFF" stroke-width="2.4" stroke-linecap="round" fill="none" opacity="0.34"/>';
  }

  // A faint crossword corner: the nod to puzzles (ЁЛКА × ЛЕС, КЛУБ × КОД).
  function crosswordCorner(corner) {
    var size = 48;
    var parts = [];
    var cells = [];
    Array.from(corner.across).forEach(function (ch, i) { cells.push([i, 0, ch]); });
    Array.from(corner.down).forEach(function (ch, i) { cells.push([corner.column, i + 1, ch]); });
    cells.forEach(function (cell) {
      var x = 28 + cell[0] * size;
      var y = 22 + cell[1] * size;
      parts.push('<rect x="' + x + '" y="' + y + '" width="' + size + '" height="' + size +
        '" fill="none" stroke="#FFFFFF" stroke-width="2" opacity="0.12"/>');
      parts.push('<text x="' + (x + size / 2) + '" y="' + (y + size * 0.7) + '" text-anchor="middle" font-family="' +
        SANS + '" font-size="25" font-weight="700" fill="#FFFFFF" opacity="0.18">' + esc(cell[2]) + '</text>');
    });
    return parts.join('');
  }

  function tree(x, baseY, h) {
    var w = h * 0.62;
    var parts = ['<g>'];
    parts.push('<rect x="' + (x - 7) + '" y="' + (baseY - 18) + '" width="14" height="22" rx="3" fill="#5B4632"/>');
    [[0.0, 1.0], [0.28, 0.78], [0.52, 0.56]].forEach(function (tier) {
      var top = baseY - h + tier[0] * h * 0.5;
      var bottom = baseY - 14 - tier[0] * h * 0.62;
      var half = (w / 2) * tier[1];
      parts.push('<path d="M' + x + ' ' + top.toFixed(1) + ' L' + (x + half).toFixed(1) + ' ' + bottom.toFixed(1) +
        ' L' + (x - half).toFixed(1) + ' ' + bottom.toFixed(1) + ' Z" fill="' + COLORS.tree + '"/>');
    });
    parts.push('<path d="M' + x + ' ' + (baseY - h).toFixed(1) + ' l' + (w * 0.16).toFixed(1) + ' ' + (h * 0.13).toFixed(1) +
      ' q' + (-w * 0.16).toFixed(1) + ' ' + (h * 0.05).toFixed(1) + ' ' + (-w * 0.32).toFixed(1) + ' 0 Z" fill="' + COLORS.snow + '"/>');
    parts.push('</g>');
    return parts.join('');
  }

  // A green sheep standing at (x, baseY); dir 1 faces right, -1 left.
  function sheep(x, baseY, scale, dir, extra) {
    var wool = COLORS.wool;
    var curls = [[-42, -66, 26], [-20, -86, 27], [10, -90, 27], [36, -76, 25], [-34, -46, 24], [-4, -44, 26], [26, -48, 24], [0, -66, 36]];
    var parts = ['<g transform="translate(' + x + ' ' + baseY + ') scale(' + (scale * dir) + ' ' + scale + ')">'];
    [[-38, 1], [-18, 0], [18, 0], [38, 1]].forEach(function (leg) {
      parts.push('<rect x="' + (leg[0] - 5) + '" y="-36" width="11" height="36" rx="5" fill="' + COLORS.face + '"' +
        (leg[1] ? ' opacity="0.85"' : '') + '/>');
    });
    // Outline first, then the fill on top: only the outer edge of the fleece shows.
    curls.forEach(function (c) {
      parts.push('<circle cx="' + c[0] + '" cy="' + c[1] + '" r="' + (c[2] + 4) + '" fill="' + COLORS.woolDark + '"/>');
    });
    curls.forEach(function (c) {
      parts.push('<circle cx="' + c[0] + '" cy="' + c[1] + '" r="' + c[2] + '" fill="' + wool + '"/>');
    });
    parts.push('<circle cx="-14" cy="-96" r="12" fill="#FFFFFF" opacity="0.16"/>');
    parts.push('<path d="M-44 -60 q10 -8 20 0 M-8 -72 q10 -8 20 0 M14 -52 q10 -8 20 0" stroke="' + COLORS.woolDark +
      '" stroke-width="4" fill="none" stroke-linecap="round"/>');
    parts.push('<ellipse cx="48" cy="-96" rx="13" ry="6.5" transform="rotate(-28 48 -96)" fill="' + COLORS.face + '"/>');
    parts.push('<ellipse cx="62" cy="-80" rx="19" ry="25" transform="rotate(18 62 -80)" fill="' + COLORS.face + '"/>');
    if (extra !== 'hat') {
      parts.push('<circle cx="56" cy="-104" r="13" fill="' + COLORS.woolDark + '"/>');
      parts.push('<circle cx="56" cy="-104" r="10" fill="' + wool + '"/>');
    }
    parts.push('<circle cx="68" cy="-85" r="5" fill="#FFFFFF"/>');
    parts.push('<circle cx="69.5" cy="-84" r="2.4" fill="' + COLORS.face + '"/>');
    if (extra === 'hat') {
      parts.push('<path d="M40 -108 Q60 -150 92 -140 Q78 -128 76 -108 Z" fill="' + COLORS.hat + '"/>');
      parts.push('<rect x="36" y="-114" width="44" height="12" rx="6" fill="#FFFFFF"/>');
      parts.push('<circle cx="94" cy="-140" r="8" fill="#FFFFFF"/>');
    } else if (extra === 'scarf') {
      parts.push('<path d="M38 -70 q22 12 42 -2 l3 12 q-22 14 -46 2 Z" fill="' + COLORS.gold + '"/>');
      parts.push('<path d="M44 -60 l-4 20 q6 3 11 0 l3 -19 Z" fill="' + COLORS.gold + '"/>');
    }
    parts.push('</g>');
    return parts.join('');
  }

  function brandRow(y) {
    var font = { family: SERIF, weight: 700 };
    var label = 'Inter Oves';
    var size = 42;
    var logo = 64;
    var gap = 18;
    var total = logo + gap + textWidth(label, font, size);
    var x0 = Math.round((WIDTH - total) / 2);
    var api = shareCard();
    var parts = ['<circle cx="' + (x0 + logo / 2) + '" cy="' + (y + logo / 2) + '" r="' + (logo / 2 + 4) + '" fill="#FFFFFF" opacity="0.92"/>'];
    if (api && api.LOGO_DATA_URI) {
      parts.push('<clipPath id="gift-logo-clip"><circle cx="' + (x0 + logo / 2) + '" cy="' + (y + logo / 2) + '" r="' + (logo / 2) + '"/></clipPath>');
      parts.push('<image href="' + api.LOGO_DATA_URI + '" x="' + x0 + '" y="' + y + '" width="' + logo + '" height="' + logo +
        '" clip-path="url(#gift-logo-clip)"/>');
    }
    parts.push(textEl(x0 + logo + gap, y + logo / 2 + 14, label, font, size, '#FFFFFF'));
    return parts.join('');
  }

  function codeTiles(code, x, y, maxWidth) {
    var chars = Array.from(String(code || ''));
    var letters = chars.filter(function (ch) { return ch !== '-'; }).length;
    var dashes = chars.length - letters;
    var gap = 5;
    var dashW = 22;
    var tile = Math.min(50, Math.floor((maxWidth - dashes * dashW - (letters - 1) * gap) / Math.max(1, letters)));
    var parts = [];
    var cursor = x;
    var font = { family: MONO, weight: 700 };
    var fontSize = Math.round(tile * 0.66);
    chars.forEach(function (ch, i) {
      if (ch === '-') {
        parts.push('<rect x="' + (cursor + 4) + '" y="' + (y + tile / 2 - 2) + '" width="' + (dashW - 8 - gap) + '" height="4" rx="2" fill="' + COLORS.muted + '"/>');
        cursor += dashW;
        return;
      }
      var prefix = i < 2;
      parts.push('<rect x="' + cursor + '" y="' + y + '" width="' + tile + '" height="' + tile + '" rx="8" fill="' +
        (prefix ? COLORS.accent : COLORS.tile) + '" stroke="' + (prefix ? COLORS.accent : COLORS.tileLine) + '" stroke-width="2"/>');
      parts.push(textEl(cursor + tile / 2, y + tile * 0.72, ch, font, fontSize, prefix ? '#FFFFFF' : COLORS.ink, ' text-anchor="middle"'));
      cursor += tile + gap;
    });
    return { svg: parts.join(''), height: tile };
  }

  function qrCode(rows, x, y, box) {
    rows = Array.isArray(rows) ? rows : [];
    var n = rows.length;
    if (!n) return '';
    var quiet = 4;
    var module = Math.floor(box / (n + quiet * 2));
    var size = module * (n + quiet * 2);
    var ox = x + Math.floor((box - size) / 2);
    var oy = y + Math.floor((box - size) / 2);
    var parts = ['<rect x="' + ox + '" y="' + oy + '" width="' + size + '" height="' + size + '" rx="14" fill="#FFFFFF"/>'];
    var path = '';
    rows.forEach(function (row, r) {
      var run = 0;
      for (var c = 0; c <= row.length; c += 1) {
        if (row.charAt(c) === '1') {
          run += 1;
        } else if (run) {
          path += 'M' + (ox + (quiet + c - run) * module) + ' ' + (oy + (quiet + r) * module) + 'h' + (run * module) + 'v' + module + 'h' + (-run * module) + 'Z';
          run = 0;
        }
      }
    });
    parts.push('<path d="' + path + '" fill="' + COLORS.qr + '" shape-rendering="crispEdges"/>');
    return parts.join('');
  }

  /*
   * data: the server's card payload (code, months, duration_label, qr,
   *       activation_host, expires_label).
   * opts: { template: 'new_year' | 'universal', to, from, message }.
   * Returns { svg, layout } — layout lists the text boxes, for tests.
   */
  function buildGiftCardSvg(data, opts) {
    data = data || {};
    opts = opts || {};
    var newYear = opts.template !== 'universal';
    var copy = newYear ? COPY.new_year : COPY.universal;
    var to = cleanLine(opts.to, LIMITS.to);
    var from = cleanLine(opts.from, LIMITS.from);
    var message = cleanMessage(opts.message, LIMITS.message);
    var random = rng(hashSeed(data.code || 'interoves') + (newYear ? 0 : 7));
    var layout = [];
    var parts = [];
    var cx = WIDTH / 2;

    parts.push(
      '<defs><linearGradient id="gift-sky" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0" stop-color="' + COLORS.skyTop + '"/><stop offset="1" stop-color="' + COLORS.skyBottom + '"/></linearGradient></defs>' +
      '<rect width="' + WIDTH + '" height="' + HEIGHT + '" fill="' + COLORS.snow + '"/>' +
      '<rect width="' + WIDTH + '" height="800" fill="url(#gift-sky)"/>'
    );
    parts.push(crosswordCorner(copy.corner));
    var snowAt = parts.length;
    parts.push(brandRow(52));

    // Header: measured first, then centred between the brand row and the
    // hill, so a card with no personal lines does not leave the sky empty.
    var blocks = [];
    if (to) {
      var toFont = { family: SERIF, weight: 400, style: 'italic' };
      var toLine = fitLine(to + ',', toFont, 58, 34, 860);
      blocks.push({ name: 'to', lines: [toLine.text], font: toFont, size: toLine.size, lineHeight: 0, fill: COLORS.gold, gap: 34, maxWidth: 860 });
    }
    var titleFont = { family: SERIF, weight: 700 };
    var title = fitLine(copy.title, titleFont, 112, 72, 900);
    blocks.push({ name: 'title', lines: [title.text], font: titleFont, size: title.size, lineHeight: 0, fill: '#FFFFFF', gap: 30, maxWidth: 900 });

    var subFont = { family: SANS, weight: 500 };
    // «Inter Oves» never splits across lines.
    var subtitle = copy.subtitle.replace('Inter Oves', 'Inter\u00A0Oves');
    var subOne = fitLine(subtitle, subFont, 38, 30, 900);
    var subLines = textWidth(subOne.text, subFont, subOne.size) <= 900 && subOne.text === subtitle
      ? { lines: [subOne.text], size: subOne.size, lineHeight: Math.round(subOne.size * 1.28) }
      : fitBlock(subtitle, subFont, { maxSize: 36, minSize: 30, maxWidth: 860, maxLines: 2, maxHeight: 100, lineRatio: 1.28 });
    blocks.push({ name: 'subtitle', lines: subLines.lines, font: subFont, size: subLines.size, lineHeight: subLines.lineHeight, fill: COLORS.mint, gap: 34, maxWidth: 900 });
    blocks.push({ name: 'rule', lines: [], size: 4, lineHeight: 0, gap: 0 });

    // Below y=600 the sheep and trees stand at the edges: the greeting and
    // the signature keep to the middle column.
    var columnWidth = 640;
    var signFont = { family: SANS, weight: 600 };
    var headerTop = 150;
    var textBottom = 692;
    var fixedHeight = 0;
    function blockHeight(block) {
      if (!block.lines.length) return block.size + block.gap;
      return block.size * 0.78 + (block.lines.length - 1) * block.lineHeight + block.gap;
    }
    blocks.forEach(function (block) { fixedHeight += blockHeight(block); });
    var sign = from ? fitLine('— ' + from, signFont, 36, 24, columnWidth - 40) : null;
    var signHeight = sign ? sign.size * 0.78 + 40 : 0;
    var msg = null;
    var msgFont = { family: SERIF, weight: 400, style: 'italic' };
    if (message) {
      msg = fitBlock('«' + message.replace(/\n/g, ' \n') + '»', msgFont, {
        maxSize: 42, minSize: 28, maxWidth: columnWidth, maxLines: 5,
        maxHeight: textBottom - headerTop - fixedHeight - signHeight - 50, lineRatio: 1.3,
      });
      blocks[blocks.length - 1].gap = 50;
      blocks.push({ name: 'message', lines: msg.lines, font: msgFont, size: msg.size, lineHeight: msg.lineHeight, fill: '#FFFFFF', gap: 0, maxWidth: columnWidth });
    }
    if (sign) {
      blocks[blocks.length - 1].gap = message ? 36 : 40;
      blocks.push({ name: 'from', lines: [sign.text], font: signFont, size: sign.size, lineHeight: 0, fill: COLORS.gold, gap: 0, maxWidth: columnWidth - 40 });
    }
    var total = 0;
    blocks.forEach(function (block) { total += blockHeight(block); });
    // Centred in the sky, a little above the middle.
    var y = headerTop + Math.max(0, Math.round((textBottom - headerTop - total) * 0.42));
    var boxes = [];
    blocks.forEach(function (block) {
      if (!block.lines.length) {
        parts.push('<rect x="' + (cx - 60) + '" y="' + Math.round(y) + '" width="120" height="' + block.size + '" rx="2" fill="' + COLORS.gold + '"/>');
        boxes.push([cx - 60, y, cx + 60, y + block.size]);
      }
      block.lines.forEach(function (line, i) {
        var baseline = Math.round(y + block.size * 0.78 + i * block.lineHeight);
        var width = textWidth(line, block.font, block.size);
        parts.push(textEl(cx, baseline, line, block.font, block.size, block.fill, ' text-anchor="middle"'));
        boxes.push([cx - width / 2, baseline - block.size * 0.8, cx + width / 2, baseline + block.size * 0.25]);
        layout.push({
          name: block.name, text: line, size: block.size, baseline: baseline,
          width: width, maxWidth: block.maxWidth,
        });
      });
      y += blockHeight(block);
    });
    boxes.push([360, 44, 720, 124]);  // the brand row
    parts.splice(snowAt, 0, snowfall(random, newYear, boxes));

    // Snowy hill with trees and sheep at the edges, clear of the text column.
    parts.push(tree(52, 716, 150));
    parts.push(tree(1012, 700, 170));
    if (newYear) parts.push(tree(892, 712, 92));
    parts.push('<path d="M0 712 C 220 668 420 724 600 704 C 780 684 930 672 1080 686 L1080 812 L0 812 Z" fill="' + COLORS.snow + '"/>');
    parts.push('<path d="M0 712 C 220 668 420 724 600 704 C 780 684 930 672 1080 686" fill="none" stroke="' + COLORS.snowShade + '" stroke-width="4"/>');
    parts.push(sheep(128, 748, 0.9, 1, newYear ? 'scarf' : ''));
    parts.push(sheep(966, 740, 0.92, -1, newYear ? 'hat' : 'scarf'));
    parts.push(sheep(282, 776, 0.46, -1, ''));

    // The gift panel.
    var px = 56;
    var py = 800;
    var pw = WIDTH - px * 2;
    var ph = 500;
    parts.push('<rect x="' + px + '" y="' + (py + 6) + '" width="' + pw + '" height="' + ph + '" rx="34" fill="' + COLORS.snowShade + '"/>');
    parts.push('<rect x="' + px + '" y="' + py + '" width="' + pw + '" height="' + ph + '" rx="34" fill="' + COLORS.panel + '" stroke="' + COLORS.panelLine + '" stroke-width="2"/>');
    var lx = px + 44;
    var leftWidth = 530;
    var kickerFont = { family: SANS, weight: 700 };
    parts.push(textEl(lx, py + 70, COPY.kicker, kickerFont, 23, COLORS.goldInk, ' letter-spacing="3"'));
    var durationFont = { family: SERIF, weight: 700 };
    var duration = fitLine(String(data.duration_label || ''), durationFont, 84, 54, leftWidth);
    parts.push(textEl(lx, py + 152, duration.text, durationFont, duration.size, COLORS.accent));
    layout.push({ name: 'duration', text: duration.text, size: duration.size, width: textWidth(duration.text, durationFont, duration.size), maxWidth: leftWidth });

    var labelFont = { family: SANS, weight: 500 };
    parts.push(textEl(lx, py + 214, COPY.codeLabel, labelFont, 24, COLORS.muted));
    var tiles = codeTiles(data.code, lx, py + 232, leftWidth);
    parts.push(tiles.svg);

    var stepFont = { family: SANS, weight: 500 };
    var stepsTop = py + 232 + tiles.height + 52;
    COPY.steps.forEach(function (step, i) {
      var line = fitLine(step, stepFont, 26, 20, leftWidth);
      parts.push(textEl(lx, stepsTop + i * 38, line.text, stepFont, line.size, COLORS.ink));
      layout.push({ name: 'step', text: line.text, size: line.size, width: textWidth(line.text, stepFont, line.size), maxWidth: leftWidth });
    });

    var qrBox = 336;
    var qx = px + pw - 44 - qrBox;
    var qy = py + 40;
    parts.push('<rect x="' + (qx - 6) + '" y="' + (qy - 6) + '" width="' + (qrBox + 12) + '" height="' + (qrBox + 12) + '" rx="18" fill="none" stroke="' + COLORS.tileLine + '" stroke-width="2"/>');
    parts.push(qrCode(data.qr, qx, qy, qrBox));
    var hostFont = { family: SANS, weight: 600 };
    var host = fitLine(String(data.activation_host || 'interoves.com') + '/subscription/activate', hostFont, 21, 15, qrBox + 10);
    parts.push(textEl(qx + qrBox / 2, qy + qrBox + 42, host.text, hostFont, host.size, COLORS.muted, ' text-anchor="middle"'));
    layout.push({ name: 'host', text: host.text, size: host.size, width: textWidth(host.text, hostFont, host.size), maxWidth: qrBox + 10 });

    if (data.expires_label) {
      var expFont = { family: SANS, weight: 500 };
      var exp = fitLine(COPY.expires + data.expires_label, expFont, 22, 16, qrBox + 10);
      parts.push(textEl(qx + qrBox / 2, qy + qrBox + 76, exp.text, expFont, exp.size, COLORS.muted, ' text-anchor="middle"'));
      layout.push({ name: 'expires', text: exp.text, size: exp.size, width: textWidth(exp.text, expFont, exp.size), maxWidth: qrBox + 10 });
    }

    var svg = '<svg xmlns="http://www.w3.org/2000/svg" width="' + WIDTH + '" height="' + HEIGHT +
      '" viewBox="0 0 ' + WIDTH + ' ' + HEIGHT + '">' + parts.join('') + '</svg>';
    return { svg: svg, layout: layout };
  }

  function renderGiftCardPng(data, opts) {
    var api = shareCard();
    if (!api || typeof api.rasterizeSvgToPngBlob !== 'function') {
      return Promise.reject(new Error('renderer-unavailable'));
    }
    return api.rasterizeSvgToPngBlob(buildGiftCardSvg(data, opts).svg, { width: WIDTH, height: HEIGHT });
  }

  function cardFilename(data) {
    return 'interoves-gift-' + (Number(data && data.months) || 'card') + 'm.png';
  }

  // ---- The editor on /subscription/ -------------------------------------

  function csrfToken(doc) {
    var el = doc.querySelector('[name=csrfmiddlewaretoken]');
    return el ? el.value : '';
  }

  function bindEditor(doc) {
    var modal = doc.getElementById('new-gift-card-modal');
    if (!modal || modal.__giftCardBound) return;
    modal.__giftCardBound = true;
    var form = modal.querySelector('[data-gift-card-form]');
    var preview = modal.querySelector('[data-gift-card-preview]');
    var status = modal.querySelector('[data-gift-card-status]');
    var counter = modal.querySelector('[data-gift-card-counter]');
    var templateInputs = modal.querySelectorAll('input[name="template"]');
    var state = { data: null, opener: null, previewUrl: '', png: null, blob: null, pngKey: '', timer: 0, statusTimer: 0, overflow: '' };

    function say(text) {
      if (!status) return;
      if (state.statusTimer) clearTimeout(state.statusTimer);
      status.textContent = text || '';
      if (text) state.statusTimer = setTimeout(function () { status.textContent = ''; }, 3200);
    }

    function options() {
      var checked = modal.querySelector('input[name="template"]:checked');
      return {
        template: checked ? checked.value : 'universal',
        to: form.elements.to.value,
        from: form.elements.from.value,
        message: form.elements.message.value,
      };
    }

    function optionsKey() {
      return JSON.stringify(options());
    }

    // The PNG is prepared ahead of the click: Safari only shares or copies
    // within the click itself, before any slow work.
    function pngPromise() {
      var key = optionsKey();
      if (state.png && state.pngKey === key) return state.png;
      state.pngKey = key;
      state.blob = null;
      state.png = renderGiftCardPng(state.data, options());
      state.png.then(function (blob) {
        if (state.pngKey === key) state.blob = blob;
      }, function () {
        if (state.pngKey === key) state.png = null;
      });
      return state.png;
    }

    function readyBlob() {
      return state.blob && state.pngKey === optionsKey() ? state.blob : null;
    }

    function redraw() {
      if (!state.data) return;
      var svg = buildGiftCardSvg(state.data, options()).svg;
      var url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml;charset=utf-8' }));
      preview.onload = function () {
        if (state.previewUrl && state.previewUrl !== url) URL.revokeObjectURL(state.previewUrl);
        state.previewUrl = url;
      };
      preview.src = url;
      if (counter) {
        counter.textContent = Array.from(form.elements.message.value).length + ' / ' + LIMITS.message;
      }
      pngPromise();
    }

    function scheduleRedraw() {
      if (state.timer) clearTimeout(state.timer);
      state.timer = setTimeout(redraw, 120);
    }

    function open(data, opener) {
      state.data = data;
      state.opener = opener;
      state.png = null;
      state.blob = null;
      state.pngKey = '';
      form.reset();
      Array.prototype.forEach.call(templateInputs, function (input) {
        var allowed = (data.templates || []).indexOf(input.value) !== -1;
        input.disabled = !allowed;
        input.closest('label').hidden = !allowed;
        input.checked = input.value === data.default_template;
      });
      say('');
      state.overflow = doc.body.style.overflow;
      modal.hidden = false;
      modal.classList.add('is-open');
      doc.body.style.overflow = 'hidden';
      redraw();
      var first = form.elements.to;
      if (first) setTimeout(function () { first.focus({ preventScroll: true }); }, 30);
    }

    function close() {
      modal.classList.remove('is-open');
      modal.hidden = true;
      doc.body.style.overflow = state.overflow;
      // Nothing typed stays in memory after the editor closes.
      form.reset();
      state.data = null;
      state.png = null;
      state.blob = null;
      if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
      state.previewUrl = '';
      preview.removeAttribute('src');
      if (state.opener) state.opener.focus({ preventScroll: true });
    }

    function download() {
      return pngPromise().then(function (blob) {
        var url = URL.createObjectURL(blob);
        var a = doc.createElement('a');
        a.href = url;
        a.download = cardFilename(state.data);
        doc.body.appendChild(a);
        a.click();
        doc.body.removeChild(a);
        setTimeout(function () { URL.revokeObjectURL(url); }, 4000);
        say('Открытка сохранена');
      }).catch(function () { say('Не удалось сохранить картинку'); });
    }

    function share() {
      var nav = root.navigator;
      var actions = shareActions();
      var title = 'Подарок: клубная подписка Inter Oves';
      function shareBlob(blob) {
        var file = actions.pngFileFromBlob(blob, cardFilename(state.data));
        if (nav && typeof nav.share === 'function' && actions.canShareFiles(nav, [file])) {
          return nav.share({ files: [file], title: title });
        }
        // No file sharing here (most desktops): save the picture instead.
        say('Этот браузер не умеет отправлять картинки. Сохраняем PNG');
        return download();
      }
      var blob = readyBlob();
      // With the picture ready, share within the click itself (Safari needs it).
      var run;
      try {
        run = blob ? Promise.resolve(shareBlob(blob)) : pngPromise().then(shareBlob);
      } catch (err) {
        run = Promise.reject(err);
      }
      return run.catch(function (err) {
        if (actions.isAbortError(err)) return;
        say('Не удалось поделиться. Попробуйте скачать PNG');
      });
    }

    function copyImage() {
      var nav = root.navigator;
      var actions = shareActions();
      if (!actions.canWriteClipboardImage(nav)) {
        say('Этот браузер не умеет копировать картинки. Скачайте PNG');
        return Promise.resolve();
      }
      var png = pngPromise();
      var write;
      try {
        // Written within the click; a promise inside ClipboardItem keeps
        // Safari's permission while the picture is still being drawn.
        write = nav.clipboard.write([new root.ClipboardItem({ 'image/png': readyBlob() || png })]);
      } catch (err) {
        write = Promise.reject(err);
      }
      return write.catch(function () {
        return png.then(function (blob) {
          return actions.writePngToClipboard(blob).catch(function () { return actions.fallbackCopyImage(blob); });
        });
      }).then(function () {
        say('Картинка скопирована');
      }).catch(function () {
        say('Не удалось скопировать картинку. Скачайте PNG');
      });
    }

    function copyLink() {
      var actions = shareActions();
      return actions.copyTextToClipboard(state.data.activation_url).then(function () {
        say('Ссылка на активацию скопирована');
      }).catch(function () { say('Не удалось скопировать ссылку'); });
    }

    form.addEventListener('input', scheduleRedraw);
    form.addEventListener('change', scheduleRedraw);
    form.addEventListener('submit', function (event) { event.preventDefault(); });
    modal.addEventListener('click', function (event) {
      var target = event.target;
      if (target.closest('[data-gift-card-close]')) { close(); return; }
      var action = target.closest('[data-gift-card-action]');
      if (!action || !state.data) return;
      event.preventDefault();
      var kind = action.getAttribute('data-gift-card-action');
      if (kind === 'download') download();
      else if (kind === 'share') share();
      else if (kind === 'copy-image') copyImage();
      else if (kind === 'copy-link') copyLink();
    });
    doc.addEventListener('keydown', function (event) {
      if (modal.hidden) return;
      if (event.key === 'Escape') { event.preventDefault(); close(); }
    });

    doc.addEventListener('click', function (event) {
      var opener = event.target.closest && event.target.closest('[data-gift-card-open]');
      if (!opener) return;
      event.preventDefault();
      var row = opener.closest('.new-sub-gift-item');
      var message = row && row.querySelector('[data-gift-card-error]');
      if (message) message.textContent = '';
      opener.disabled = true;
      fetch(opener.getAttribute('data-card-url'), {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken(doc) },
        credentials: 'same-origin',
      }).then(function (r) {
        return r.json().then(function (data) { return { ok: r.ok, data: data }; });
      }).then(function (res) {
        opener.disabled = false;
        if (!res.ok || !res.data || res.data.status !== 'ok') {
          if (message) message.textContent = (res.data && res.data.message) || 'Не получилось открыть открытку.';
          return;
        }
        open(res.data, opener);
      }).catch(function () {
        opener.disabled = false;
        if (message) message.textContent = 'Ошибка сети. Попробуйте ещё раз.';
      });
    });
  }

  var api = {
    WIDTH: WIDTH,
    HEIGHT: HEIGHT,
    LIMITS: LIMITS,
    buildGiftCardSvg: buildGiftCardSvg,
    renderGiftCardPng: renderGiftCardPng,
    cleanLine: cleanLine,
    cleanMessage: cleanMessage,
    wrapText: wrapText,
    bindEditor: bindEditor,
  };

  root.GiftCard = api;
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () { bindEditor(document); });
    } else {
      bindEditor(document);
    }
  }
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
