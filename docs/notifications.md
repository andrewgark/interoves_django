# Уведомления игрокам

Код: `games/notifications/`. Единственная точка входа для доменного кода —
`games.notifications.service.notify(user, kind, actor=..., **ids)`. Telegram
напрямую (`send_user_telegram_message`) для личных уведомлений не используем.

## Модель

- `Notification` — одна строка во входящих. Хранит `kind`, `payload` с id
  объектов и `group_key`. Текст собирается при показе (`catalog.py`), поэтому
  отменённая заявка или удалённое сообщение просто перестают показываться.
  Непрочитанные строки с одинаковым `group_key` склеиваются: растёт
  `actor_count`, `payload` обновляется.
- `in_inbox=False` — группа выключена на сайте, но включена в Telegram: строка
  нужна только для доставки.
- `NotificationSetting` — переопределения каналов (сайт / Telegram) по группам.
  Нет строки — дефолт группы из `kinds.GROUPS`. Обязательные каналы
  (`site_mandatory`, `telegram_mandatory`) выключить нельзя.
- `NotificationPrefs` — тихие часы (по умолчанию 23:00–09:00 в
  `Profile.timezone`), `seen_at` для бейджа колокольчика, `telegram_blocked_at`.

## Как добавить тип

1. В `catalog.py` зарегистрировать `NotificationKind`: группа, `group_key`,
   `render` (сайт), `render_telegram`, `is_valid` (перечитать базу).
2. Вызвать `notify(...)` из доменного кода. Внутри транзакции безопасно:
   побочные эффекты идут после commit, исключения не пробрасываются.
3. Тест в `games/tests/test_notifications.py`.

Параметры типа: `telegram_delay` (по умолчанию 2 минуты — если игрок на сайте и
прочитал, в Telegram не шлём), `urgent` (игнорирует тихие часы),
`telegram_on_merge` (новое событие в склеенной строке шлётся снова),
`telegram_cooldown` (не чаще раза в N для одного `group_key`), `mark_read_on`
(url names, открытие которых гасит уведомление).

## Доставка в Telegram

1. `notify` помечает строку `tg_state=pending`, `tg_due_at` = сейчас + задержка,
   сдвинутое за тихие часы.
2. После commit, если до `tg_due_at` не больше 15 минут, сообщение
   `telegram.user_notice` с `{'kind': 'notification', 'notification_id'}` уходит
   в очередь integrations с `DelaySeconds`.
3. Worker (`telegram.deliver`) атомарно забирает строку (`pending → sending`) и
   перепроверяет: прочитано ли, включена ли группа, `is_valid`, cooldown, тихие
   часы. Ответ 403 записывается в `NotificationPrefs.telegram_blocked_at`.
4. Минутный тик анонсов (`run_announcement_live`) вызывает `telegram.sweep`: он
   досылает строки, отложенные за тихие часы, и строки, чьё сообщение потерялось
   (поставлено больше 10 минут назад и всё ещё pending). Раз в час удаляет
   прочитанное старше 90 дней и всё старше 180.

Payload `{'kind': 'friend_request', ...}` старого формата worker ещё понимает —
для сообщений, поставленных до выкладки. Его можно удалить после 2026-11-10.

## Напоминания о ежедневках (`daily.py`)

Только Telegram, во входящие на сайте не попадают. Строка `DailyReminder` на
пару (игрок, игра); нет строки — выключено (по умолчанию всё выключено).

Список игр не свой: все игры `DAILY_GAME_REGISTRY` в его порядке (он же
порядок карточек главной), название — `title`, пост в канале —
`channel_post_key`, эмодзи — `section_icon` (`SECTION_HUB_META`). Игра
предлагается, пока раздел виден на главной (`hidden_before_first_day`) и не
прошёл его последний день: так в списке появляются адвент и Криптики.

- Режимы: «как в канале» (время поста в канал; у алфавитки, которой нет в
  канале, — 12:30 МСК), «сразу после выхода» (00:20 МСК, когда тизер уже
  отрендерен), «своё время» (HH:MM в `Profile.timezone`).
- `next_send_at` хранится в UTC; пересчитывается после каждой отправки, при
  смене режима и при смене часового пояса (`daily.reschedule`).
- Одно напоминание на выпуск (`last_sent_number`). С `skip_if_played` не шлём,
  если есть `PlayerStartedGame`/`PlayerCompletedGame` на этот выпуск.
- Тихие часы не действуют: время выбрал сам игрок. Опоздание больше 30 минут
  (простой worker) — пропуск без отправки.
- Одна игра — пост из канала (`SocialQueuePost`: картинка и подпись), upload
  переиспользуется по `file_id`. Несколько игр в одну минуту — одно текстовое
  сообщение с кнопкой на каждую.
- Отправляет минутный тик анонсов (`shadow._sweep_notifications`).

Настройки: `/notifications/settings/` (`new_notification_settings`).

## Сайт

- Колокольчик в шапке (`base.html`, `static/js/notifications_bell.js`): бейдж —
  непрочитанные после последнего открытия (`NotificationPrefs.seen_at`),
  context processor `notifications_nav`. Он же на GET гасит уведомления, у
  которых текущий url name в `mark_read_on` (учитывайте оба имени: `new_*` и
  `ui_*`).
- Панель грузится с `/notifications/dropdown/` (открытие обнуляет бейдж),
  клик по пункту — `/notifications/<id>/open/` (прочитано + редирект),
  полный список — `/notifications/`.
- Новое уведомление приходит в открытые вкладки по user track socket как
  `track.event` `notification.new` → DOM-событие `interoves:notification`.
- Переключатель версии сайта переехал из шапки в футер (`variant="footer"`);
  в мобильном меню он остался.

## Игры (группа выключена по умолчанию)

Канал и чаты игр и так анонсируют эти моменты, поэтому «Игры» — opt-in на обоих
каналах (`site_default=False`, `telegram_default=False`). Получатели —
участники зарегистрированных команд, отфильтрованные `prefs.with_any_channel`.

- `game.registered` — из `register_to_game`, всем в команде, кроме того, кто
  регистрировал.
- `game.starts_soon` — за час до старта (`game_events.sweep`), срочное.
- `game.results` — через 5 минут после конца, когда нет непроверенных посылок;
  место команды из турнирной таблицы. Окно 6 часов: старые игры не трогаем.
- `game.broadcast` — `/broadcast` в боте, кроме track-события, кладёт сообщение
  во входящие.

Все, кроме broadcast, — `once`: не больше одного на ключ навсегда.

## Задания игроков

`offer.accepted` / `offer.returned` / `offer.rejected` — декоратор
`catalog.notifies_author` на шагах `accept_offer` / `request_revision`
(салатик, лесенка, алфавитка) и `accept_censorly_offer` /
`reject_censorly_offer`. `offer.published` — в день выхода выпуска
(`game_events._offers_published`). Бездна
(`games.abyss.service`, жизненный цикл — в докстринге модуля):
`offer.abyss` — задание вышло (кнопка «В Бездну» при согласии автора или
одобрение проверки), `offer.abyss_invite` — «В Бездну» без согласия, решает
автор, `offer.abyss_hidden` — модератор убрал (причину он может прислать
ответом на вопрос бота после «Скрыть»: текст берётся из заметки предложения
в момент показа, поэтому ответ в первые 2 минуты попадает и в Telegram). Все три — только когда Бездна
открыта всем (`ABYSS_PUBLIC`): до запуска ссылка вела бы в 404; накопленное
до запуска отправляет `manage.py abyss_notify_authors --apply`.
`offer.abyss_solves` (`once` на порог) — задание в Бездне решили 1, 10, 50,
100 человек; его шлёт `games.abyss.milestones` по сигналу о решении, тоже
только при `ABYSS_PUBLIC`. Далеко пропущенный порог не догоняется.

## Предложение напоминаний

`site/partials/daily_reminder_prompt.html` (тег `daily_reminder_offer`) рядом с
`signup_prompt` на страницах ежедневок: после карточки результата, если есть
Telegram и напоминания для этой игры ещё нет. «Напоминать» —
`POST /notifications/daily/enable/` (режим «как в канале»). Показывается только
сразу после решения (`info.fresh` из `daily_result_watch.js`: карточка появилась
после ввода или клика на этой странице), не при открытии уже решённого выпуска.

Таймер один на все ежедневки, включая будущие, и хранится на сервере
(`NotificationPrefs.daily_prompt_*`, действует на всех устройствах): «Напоминать»
и «Не надо» (`POST /notifications/daily/prompt/`, `action=later`) прячут
предложение для всех игр на 30 дней, «Никогда» (`action=never`) насовсем.
Вернуть можно галочкой «Предлагать напоминание…» в настройках.
