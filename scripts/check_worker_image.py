"""Run inside a freshly built worker image: can it draw the Telegram cards?"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from django.conf import settings  # noqa: E402

# The project settings need secrets, which the image must not contain.
settings.configure(BASE_DIR=Path(__file__).resolve().parent.parent)

from games.ops.telegram.images.ladder import _find_emoji_font  # noqa: E402
from games.ops.telegram.images.month_top import (  # noqa: E402
    GameCard,
    TopList,
    TopRow,
    render_cards_png,
)

if not _find_emoji_font():
    sys.exit('NotoColorEmoji.ttf is missing from the image')
png = render_cards_png([GameCard(
    game_title='Лесенка', month_label='декабрь 2026', accent='#2f5a88',
    perfect_count=1, release_count=31, release_forms=('лесенку', 'лесенки', 'лесенок'),
    player_count=2, lists=(TopList('Быстрее всех', (TopRow('Игрок 🎄', False, '1:00'),)),),
)])[0]
if not png.startswith(b'\x89PNG'):
    sys.exit('The card is not a PNG')
print('Card drawn: {} bytes'.format(len(png)))
