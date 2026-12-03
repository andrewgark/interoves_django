'use strict';

var assert = require('assert');
var card = require('./daily_share_card.js');

function payload(overrides) {
  var base = {
    kind: 'ladder',
    game_kind: 'ladder',
    renderer_version: '7',
    locale: 'ru',
    number: '46',
    seed: 46,
    title: 'Лесенка #46',
    date_label: '3 сентября 2026',
    headline: 'Лесенка #46 решена за 4:32',
    stats_line: 'без подсказок',
    brand: 'interoves.com',
    elapsed_compact: '4:32',
    steps: [
      { role: 'start', length: 5, state: 'given', label: 'ПАРИЖ' },
      { role: 'middle', length: 6, state: 'green' },
      { role: 'middle', length: 5, state: 'yellow' },
      { role: 'end', length: 5, state: 'given', label: 'ДАКАР' },
    ],
  };
  Object.keys(overrides || {}).forEach(function (key) {
    base[key] = overrides[key];
  });
  return base;
}

(function testSvgSizeAndDeterminism() {
  var svg = card.buildShareCardSvg(payload());
  assert.ok(svg.indexOf('width="1080"') !== -1);
  assert.ok(svg.indexOf('height="1920"') !== -1);
  assert.strictEqual(svg, card.buildShareCardSvg(payload()));
})();

(function testLadderShowsPublicEndpointsOnly() {
  var svg = card.buildShareCardSvg(payload());
  assert.ok(svg.indexOf('ПАРИЖ') !== -1);
  assert.ok(svg.indexOf('ДАКАР') !== -1);
  assert.ok(svg.indexOf('МОСКВА') === -1);
  assert.ok(svg.indexOf('secret') === -1);
  assert.strictEqual(card.VERSION, '7');
})();

(function testMetadataAppearsInSvgHeader() {
  var svg = card.buildShareCardSvg(payload({
    theme: 'Города России',
    author: 'Иван',
    intro: 'От Парижа до Дакара',
  }));
  assert.ok(svg.indexOf('Тема: Города России') !== -1);
  assert.ok(svg.indexOf('Автор: Иван') !== -1);
  assert.ok(svg.indexOf('От Парижа до Дакара') !== -1);
})();

(function testHeaderDoesNotDuplicateTitle() {
  var svg = card.buildShareCardSvg(payload());
  var headlineHits = svg.split('Лесенка #46 решена за 4:32').length - 1;
  var titleHits = svg.split('Лесенка #46').length - 1;
  assert.strictEqual(headlineHits, 1);
  assert.strictEqual(titleHits, 1);
})();

(function testRuAndEnDoNotThrow() {
  var ru = card.buildShareCardSvg(payload({ locale: 'ru' }));
  var en = card.buildShareCardSvg(payload({
    locale: 'en',
    title: 'Ladder #46',
    date_label: 'September 3, 2026',
    headline: 'Ladder #46 solved in 4:32',
    stats_line: 'no hints',
  }));
  assert.ok(ru.indexOf('Лесенка #46 решена за 4:32') !== -1);
  assert.ok(en.indexOf('Ladder #46 solved in 4:32') !== -1);
})();

(function testLongStringsWrap() {
  var svg = card.buildShareCardSvg(payload({
    locale: 'en',
    title: 'Alphabetty #999999999999',
    date_label: 'September 3, 2026',
    headline: 'Alphabetty #999999999999 solved in 12:00:04',
    stats_line: 'no hints at all in this extra long stats line',
    kind: 'alphabetty',
    game_kind: 'alphabetty',
    variant: 0,
    attempts: 12345,
    steps: [],
  }));
  assert.ok(svg.indexOf('<svg') === 0);
  assert.ok(svg.indexOf('12345') !== -1);
  assert.ok(svg.indexOf('12:00:04') !== -1);
})();

(function testSaladGridLettersAndSingleResultRow() {
  var salad = card.buildShareCardSvg(payload({
    kind: 'salad',
    game_kind: 'salad',
    title: 'Салатик #23',
    headline: 'Салатик #23 решён за 6:17',
    grid: 'АБВГДЕЖЗИЙКЛМНОП'.split(''),
    word_results: [{ hint_count: 0 }, { hint_count: 2 }, { hint_count: 0 }, { hint_count: 1 }],
    word_count: 4,
    steps: [],
  }));
  assert.ok(salad.indexOf('Салатик #23 решён за 6:17') !== -1);
  assert.ok(salad.indexOf('>А<') !== -1);
  assert.ok(salad.indexOf('>П<') !== -1);
  assert.ok(salad.indexOf('МОСКВА') === -1);
})();

(function testAlphabettyUsesAttemptsAndRussianLetters() {
  var ab = card.buildShareCardSvg(payload({
    kind: 'alphabetty',
    game_kind: 'alphabetty',
    title: 'Алфавитка #31',
    headline: 'Алфавитка #31 решена за 2:08',
    variant: 1,
    attempts: 6,
    attempts_word: 'попыток',
    elapsed_compact: '2:08',
    steps: [],
  }));
  assert.ok(ab.indexOf('Алфавитка #31 решена за 2:08') !== -1);
  assert.ok(ab.indexOf('>6<') !== -1);
  assert.ok(ab.indexOf('попыток') !== -1);
  assert.ok(ab.indexOf('ABCDEF') === -1);
})();

(function testAlphabettyAttemptsWordCases() {
  var one = card.buildShareCardSvg(payload({
    kind: 'alphabetty', game_kind: 'alphabetty', attempts: 1, steps: [],
  }));
  var few = card.buildShareCardSvg(payload({
    kind: 'alphabetty', game_kind: 'alphabetty', attempts: 3, steps: [],
  }));
  var many = card.buildShareCardSvg(payload({
    kind: 'alphabetty', game_kind: 'alphabetty', attempts: 11, steps: [],
  }));
  assert.ok(one.indexOf('попытка') !== -1);
  assert.ok(few.indexOf('попытки') !== -1);
  assert.ok(many.indexOf('попыток') !== -1);
})();

(function testCensorlyShowsMasksNotWords() {
  var svg = card.buildShareCardSvg(payload({
    kind: 'censorly',
    game_kind: 'censorly',
    title: 'Цензурка #12',
    headline: 'Цензурка #12 решена за 3:34',
    date_label: '3 сентября 2026',
    stats_line: '8 попыток · 1 подсказка',
    article_title_runs: [{ kind: 'mask', length: 5, title: true }],
    article_lead_runs: [
      { kind: 'mask', length: 7, ending: 'ица', title: true },
      { kind: 'text', text: ' и ' },
      { kind: 'mask', length: 10, ending: 'ий' },
      { kind: 'text', text: '.' },
    ],
    steps: [],
    seed: 12,
  }));
  assert.ok(svg.indexOf('Цензурка #12 решена за 3:34') !== -1);
  assert.ok(svg.indexOf('>и</text>') !== -1);
  assert.ok(svg.indexOf('ица') !== -1);
  assert.ok(svg.indexOf('…') !== -1);
  assert.ok(svg.indexOf('Париж') === -1);
  assert.ok(svg.indexOf('Столица') === -1);
  assert.ok(svg.indexOf('font-size="120"') === -1);
})();

(function testCensorlyTruncatesLongLead() {
  var lead = [];
  var i;
  for (i = 0; i < 120; i += 1) {
    lead.push({ kind: 'mask', length: 8, ending: 'ка' });
    lead.push({ kind: 'text', text: ' ' });
  }
  lead.push({ kind: 'text', text: 'ХВОСТОВОЕСЛОВО' });
  var svg = card.buildShareCardSvg(payload({
    kind: 'censorly',
    game_kind: 'censorly',
    article_title_runs: [
      { kind: 'mask', length: 16, title: true },
      { kind: 'text', text: ' ' },
      { kind: 'mask', length: 11, title: true },
    ],
    article_lead_runs: lead,
    steps: [],
    seed: 13,
  }));
  assert.ok(svg.indexOf('…') !== -1);
  assert.ok(svg.indexOf('ХВОСТОВОЕСЛОВО') === -1);
  assert.ok(svg.indexOf('> </text>') === -1);
  assert.ok(svg.indexOf('fill="#1A1A1A"') !== -1 || svg.indexOf('fill="' + card.PALETTE.ink + '"') !== -1);
})();

(function testCensorlyDecorIsSeeded() {
  var base = {
    kind: 'censorly',
    game_kind: 'censorly',
    article_title_runs: [{ kind: 'mask', length: 5, title: true }],
    article_lead_runs: [
      { kind: 'mask', length: 7 },
      { kind: 'text', text: ' и ' },
      { kind: 'mask', length: 6 },
    ],
    steps: [],
  };
  var a = card.buildShareCardSvg(payload(Object.assign({ seed: 4 }, base)));
  var b = card.buildShareCardSvg(payload(Object.assign({ seed: 4 }, base)));
  var c = card.buildShareCardSvg(payload(Object.assign({ seed: 5 }, base)));
  assert.strictEqual(a, b);
  assert.notStrictEqual(a, c);
})();

(function testFooterIncludesLogoAndTaskLink() {
  var svg = card.buildShareCardSvg(payload({ brand: 'interoves.com/ladder/46' }));
  assert.ok(svg.indexOf('data:image/png;base64,') !== -1);
  assert.ok(svg.indexOf('interoves.com/ladder/46') !== -1);
  var longLink = card.buildShareCardSvg(payload({
    brand: 'interoves.com/alphabetty/f639303b80c3ec03',
  }));
  assert.ok(longLink.indexOf('interoves.com/alphabetty/f639303b80c3ec03') !== -1);
})();

(function testDecorationIsSeeded() {
  var a = card.buildShareCardSvg(payload({ kind: 'alphabetty', game_kind: 'alphabetty', seed: 10, variant: 0, steps: [], attempts: 4 }));
  var b = card.buildShareCardSvg(payload({ kind: 'alphabetty', game_kind: 'alphabetty', seed: 10, variant: 0, steps: [], attempts: 4 }));
  var c = card.buildShareCardSvg(payload({ kind: 'alphabetty', game_kind: 'alphabetty', seed: 11, variant: 0, steps: [], attempts: 4 }));
  assert.strictEqual(a, b);
  assert.notStrictEqual(a, c);
})();

(function testAchievementsArePillsUnderTheHeadline() {
  var plain = card.buildShareCardSvg(payload());
  var svg = card.buildShareCardSvg(payload({ achievements: ['⚡ Быстрее всех!', '🎯 Без лишних попыток!'] }));
  assert.strictEqual(plain.indexOf('Быстрее всех'), -1);
  var headline = svg.indexOf('Лесенка #46 решена за 4:32');
  var pill = svg.indexOf('⚡ Быстрее всех!');
  assert.ok(headline !== -1 && pill > headline);
  assert.ok(svg.indexOf('🎯 Без лишних попыток!') > pill);
})();

(function testCrypticCardShowsClueAndEmptyCells() {
  var svg = card.buildShareCardSvg(payload({
    kind: 'cryptic', game_kind: 'cryptic', steps: [],
    headline: 'Криптик №14 решён за 0:03',
    clue: 'Спор внутри центра Сколково', enumeration: '2-3',
    answer_groups: [[2, '-'], [3, '']], hint_count: 1,
  }));
  assert.ok(svg.indexOf('Спор внутри центра') !== -1);
  assert.ok(svg.indexOf('(2-3)') !== -1);
  assert.ok(svg.indexOf('Криптик №14 решён за 0:03') !== -1);
  // Five yellow cells for one hint, no letters in them.
  assert.strictEqual(svg.split('fill="' + card.PALETTE.yellow + '"').length - 1, 5);
})();

(function testCrypticGaveUpCellsAreGrey() {
  var svg = card.buildShareCardSvg(payload({
    kind: 'cryptic', game_kind: 'cryptic', steps: [],
    headline: 'Криптик №14', notice: '🏳️ Пришлось сдаться',
    clue: 'Спор внутри центра Сколково', enumeration: '2-3',
    answer_groups: [[2, '-'], [3, '']], hint_count: 2, gave_up: true,
  }));
  assert.ok(svg.indexOf('🏳️ Пришлось сдаться') > svg.indexOf('Криптик №14'));
  assert.ok(svg.indexOf('решён') === -1);
  assert.strictEqual(svg.split('fill="' + card.PALETTE.gaveUp + '"').length - 1, 5);
  assert.strictEqual(svg.split('fill="' + card.PALETTE.red + '"').length - 1, 0);
})();

(function testCrypticLongAnswerCellsStayInsideTheCard() {
  // 28 letters in one word, and two 15-letter words that get a row each.
  [[[28, '']], [[15, ' '], [15, '']]].forEach(function (groups) {
    var svg = card.buildShareCardSvg(payload({
      kind: 'cryptic', game_kind: 'cryptic', steps: [],
      headline: 'Криптик №1 решён за 0:03', clue: 'Длинный ответ', enumeration: '28',
      answer_groups: groups, hint_count: 0,
    }));
    var re = new RegExp('<rect x="([0-9.]+)" y="[0-9.]+" width="([0-9.]+)"[^>]*fill="' + card.PALETTE.green + '"', 'g');
    var m;
    var cells = 0;
    while ((m = re.exec(svg))) {
      cells += 1;
      assert.ok(Number(m[1]) >= 72 && Number(m[1]) + Number(m[2]) <= 1080 - 72, 'cell inside the sheet');
    }
    assert.strictEqual(cells, groups.reduce(function (a, g) { return a + g[0]; }, 0));
  });
})();
