'use strict';

// node static/js/gift_card.test.js
const assert = require('assert');
require('./daily_share_card.js');
const GiftCard = require('./gift_card.js');

const QR = Array.from({ length: 33 }, (_, r) =>
  Array.from({ length: 33 }, (_, c) => ((r * 7 + c * 3) % 5 === 0 ? '1' : '0')).join(''));
const DATA = {
  code: 'IO-K7QM-3XWP', months: 6, duration_label: '6 месяцев', qr: QR,
  activation_host: 'interoves.com', expires_label: '16 декабря 2027',
};

function card(opts) {
  return GiftCard.buildGiftCardSvg(DATA, opts);
}

// Both templates carry the required copy, the term and the code; never a price.
{
  const ny = card({ template: 'new_year' }).svg;
  assert(ny.includes('С Новым годом!'));
  assert(ny.includes('Тебе подарили клубную подписку Inter'));
  assert(ny.includes('6 месяцев'));
  assert(ny.includes('Inter Oves'));
  assert(ny.includes('Наведи камеру на QR-код'));
  ['K', '7', 'Q', 'M', '3', 'X', 'W', 'P'].forEach((ch) => assert(ny.includes('>' + ch + '</text>'), ch));
  assert(!/₽|€|RUB|EUR|3000|2775|цен/.test(ny), 'no price on the card');
  const uni = card({ template: 'universal' }).svg;
  assert(uni.includes('Поздравляем!'));
  assert(!uni.includes('С Новым годом!'));
}

// The card looks complete without personal lines.
{
  const names = card({}).layout.map((item) => item.name);
  assert(!names.includes('to') && !names.includes('from') && !names.includes('message'));
  assert(names.includes('title') && names.includes('duration'));
}

// Typed text is escaped and stripped of characters that would break the SVG.
{
  const svg = card({ to: '<b>Маша</b> & "Петя"\u0007', message: 'a\u0000b</svg><script>' }).svg;
  assert(!svg.includes('<b>') && !svg.includes('<script>') && !svg.includes('\u0000') && !svg.includes('\u0007'));
  assert(svg.includes('&lt;b&gt;Маша&lt;/b&gt; &amp; &quot;Петя&quot;'));
  assert.strictEqual(GiftCard.cleanLine('  a \n\t b  ', 40), 'a b');
  assert.strictEqual(GiftCard.cleanLine('я'.repeat(60), 40).length, 40);
}

// Long names and greetings stay inside their boxes and above the hill.
{
  const long = card({
    template: 'new_year',
    to: 'Александра Константиновна Преображенская-Щедрина',
    from: 'Твои друзья из клуба любителей головоломок и шарад',
    message: 'Поздравляем с Новым годом! '.repeat(10),
  });
  long.layout.forEach((item) => assert(item.width <= item.maxWidth + 0.5, item.name + ': ' + item.text));
  long.layout.filter((item) => item.baseline).forEach((item) => assert(item.baseline <= 700, item.name));
  const message = long.layout.filter((item) => item.name === 'message');
  assert(message.length <= 5 && message.length >= 1);
  // Capped at 180 characters, it fits at a smaller size, or ends with «…».
  assert(/[»…]$/.test(message[message.length - 1].text));
  assert(message[0].size < 42);
  const unbroken = card({ message: 'Ы'.repeat(180) }).layout.filter((item) => item.name === 'message');
  unbroken.forEach((item) => assert(item.width <= item.maxWidth + 0.5));
}

// Latin text works the same way.
{
  const latin = card({ to: 'Alexandra', from: 'The puzzle crew', message: 'Happy New Year!' });
  assert(latin.svg.includes('Alexandra,'));
  assert(latin.svg.includes('— The puzzle crew'));
}

// The QR code is drawn from the server's modules with a quiet zone, crisp.
{
  const svg = card({}).svg;
  assert(svg.includes('shape-rendering="crispEdges"'));
  const darkModules = QR.join('').split('').filter((x) => x === '1').length;
  assert(darkModules > 0);
  assert(/<path d="M[0-9]/.test(svg));
}

// The same gift draws the same picture (the snow is seeded by the code).
assert.strictEqual(card({ to: 'A' }).svg, card({ to: 'A' }).svg);
assert.strictEqual(GiftCard.WIDTH, 1080);
assert.strictEqual(GiftCard.HEIGHT, 1350);

console.log('gift_card.test.js ok');
