/*
 * Interface language of the page. The site is Russian; a section played in
 * English (the New Year Hunt) sets data-ui-lang="en" on <html> and the scripts
 * ask interovesUi.t() for the English copy of a Russian string. A string with
 * no entry stays Russian, so shared scripts never break another section.
 * The same pairs live in games/site/ui_copy/en.py for server-rendered text.
 */
(function () {
  'use strict';

  var EN = {
    // Answer form and attempts
    'Проверяем…': 'Checking…',
    'Пустой ответ.': 'Empty answer.',
    'Ошибка: пустой ответ.': 'Error: empty answer.',
    'Игра уже завершена. Нажмите «Сыграть заново», чтобы продолжить.': 'The game is already over. Press “Play again” to continue.',
    'Сессия повторной игры устарела. Страница будет обновлена.': 'The replay session has expired. The page will reload.',
    'Нужно заполнить профиль.': 'Please fill in your profile.',
    'Для командного режима нужна команда.': 'Team mode needs a team.',
    'Не удалось отправить ответ. Обновите страницу и попробуйте ещё раз.': 'Could not send the answer. Refresh the page and try again.',
    'Вы уже отправляли такой ответ.': 'You have already sent this answer.',
    'Сдаться можно, когда взяты все подсказки.': 'You can give up once you have taken all the hints.',
    'Сначала возьмите требуемые подсказки.': 'Take the required hints first.',
    'Попытки закончились.': 'No attempts left.',
    'Не удалось отправить ответ (проверьте поле и попробуйте ещё раз).': 'Could not send the answer (check the field and try again).',
    'Нет доступа к отправке.': 'You cannot send answers here.',
    'Не удалось отправить: ': 'Could not send: ',
    'Сессия устарела. Обновите страницу.': 'Your session has expired. Refresh the page.',
    'Сессия устарела. Страница будет обновлена.': 'Your session has expired. The page will reload.',
    'Ошибка ответа.': 'Answer error.',
    'Нет ответа.': 'No answer.',
    'Не удалось получить ответ.': 'Could not load the answer.',
    'код': 'code',
    // Page shell: moving guest answers, copy buttons, audio
    'Переносим…': 'Moving…',
    'Не удалось повторно запустить перенос. Попробуйте позже.': 'Could not restart the move. Try again later.',
    'Подготавливаем перенос…': 'Getting ready…',
    'Переносим посылки: ': 'Moving answers: ',
    ' из ': ' of ',
    'Проверяем прогресс: ': 'Checking progress: ',
    'Сохраняем результат…': 'Saving…',
    'Перенос завершён.': 'Done.',
    'Не удалось перенести прогресс. Попробуем продолжить позже.': 'Could not move your progress. We will try again later.',
    'Не удалось полностью перенести прогресс. Попробуйте запустить перенос ещё раз.': 'Could not move all of your progress. Try once more.',
    'Не удалось запустить перенос. Попробуйте ещё раз.': 'Could not start the move. Try again.',
    'Не удалось полностью перенести прогресс. Попробуйте ещё раз.': 'Could not move all of your progress. Try again.',
    'попыток: ': 'attempts: ',
    'подсказок: ': 'hints: ',
    'реакций: ': 'reactions: ',
    'завершённых игр: ': 'games finished: ',
    'На этом устройстве есть ответы без входа': 'This device has answers sent without signing in',
    '. Перенести их в текущий профиль': '. Move them to your profile',
    ' — например, из раздела ': ', for example from ',
    'вот это': 'this one',
    'Скопировать': 'Copy',
    'Скопировано': 'Copied',
    'Аудио': 'Audio',
    'Ошибка сети.': 'Network error.',
    'Ошибка сети. ': 'Network error. ',
    'Повторить': 'Retry',
    'Неверно.': 'Wrong.',
    'Частично верно.': 'Partly correct.',
    'Отправлено на проверку.': 'Sent for checking.',
    'Продолжайте!': 'Keep going!',
    'Верно!': 'Correct!',
    'Сдаться?': 'Give up?',
    'Сдаться': 'Give up',
    'Аккаунт изменился в другой вкладке. Игра будет перезагружена.': 'Your account changed in another tab. The game will reload.',
    'Страница устарела. Игра будет перезагружена.': 'This page is out of date. The game will reload.',
    'Верно! Ответ засчитается, когда появится связь.': 'Correct! It will count once you are back online.',
    'Частично верно. Ответ засчитается, когда появится связь.': 'Partly correct. It will count once you are back online.',
    'Неверно. Ответ сохранён и отправится, когда появится связь.': 'Wrong. The answer is saved and will be sent once you are back online.',
    'Ответ сохранён и проверится, когда появится связь.': 'The answer is saved and will be checked once you are back online.',
    'Ответ сохранён на этом устройстве, но страница устарела. Обновите её, и он отправится.': 'The answer is saved on this device, but the page is out of date. Refresh it and it will be sent.',
    'Сохранённый ответ не принят: аккаунт или игра изменились. Отправьте его ещё раз.': 'The saved answer was not accepted: the account or the game changed. Please send it again.',
    'Вкладка долго не подтверждала активность. Время остановлено; нажмите «Продолжить» или Esc, чтобы снова начать его учитывать.': 'This tab has been inactive for a long time. Time is stopped; press “Resume” or Esc to start counting again.',
    // Time
    'ч': 'h',
    'м': 'm',
    'с': 's',
    // Timer
    'Страница устарела. Обновите её, чтобы продолжить.': 'This page is out of date. Refresh it to continue.',
    'Не удалось запустить таймер. Время решения пока не записывается.': 'Could not start the timer. Your solving time is not being recorded.',
    'У этого задания нет таймера: время решения не записывается.': 'This puzzle has no timer: your solving time is not being recorded.',
    'Не удалось подтвердить сохранение времени. Проверьте соединение и обновите состояние таймера.': 'Could not confirm that the time was saved. Check your connection and refresh the timer.',
    'Продолжить': 'Resume',
    'Продолжить (Esc)': 'Resume (Esc)',
    'Пауза (Esc)': 'Pause (Esc)',
    'Пауза': 'Paused',
    'Таймер остановлен': 'Timer stopped',
    'Игра открыта в другой вкладке': 'The game is open in another tab',
    'Время остановлено. Нажмите «Продолжить» или Esc, чтобы вернуться к заданию.': 'Time is stopped. Press “Resume” or Esc to return to the puzzle.',
    'Это задание открыто в другом окне. Нажмите «Продолжить» или Esc, чтобы вести время здесь.': 'This puzzle is open in another window. Press “Resume” or Esc to keep time here.',
    // Hints
    'скрыть подсказки': 'hide hints',
    'подсказки': 'hints',
    'Скрыть подсказки': 'Hide hints',
    'Подсказки': 'Hints',
    // Bug report and votes
    'Опишите проблему.': 'Describe the problem.',
    'Не удалось отправить репорт.': 'Could not send the report.',
    'Не удалось сохранить. Попробуйте ещё раз.': 'Could not save. Please try again.',
    // Share
    'Скопировать результат': 'Copy result',
    'Результат скопирован': 'Result copied',
    'Скопировать картинку': 'Copy image',
    'Картинка скопирована': 'Image copied',
    'Поделиться': 'Share',
    'Этот браузер не умеет копировать картинки': 'This browser cannot copy images',
    'Не удалось скопировать картинку': 'Could not copy the image',
    'Не удалось поделиться': 'Could not share',
    'Не удалось поделиться — результат скопирован текстом': 'Could not share; the result was copied as text',
    'Не удалось скопировать результат': 'Could not copy the result',
    // Rules modal
    'Играть': 'Play',
    'Понятно': 'Got it',
    // Results tables and statistics
    'Версия таблицы больше не доступна. Обновите таблицу.': 'This table version is no longer available. Refresh the table.',
    'Не удалось загрузить следующую порцию.': 'Could not load the next batch.',
    'Загружено': 'Loaded',
    'из': 'of',
    'Загружены все': 'Loaded all',
    'Загрузка…': 'Loading…',
    'Обновить таблицу': 'Refresh the table',
    'Загрузить ещё': 'Load more',
    'Статистика': 'Statistics',
    'Решили': 'Solved',
    'С первой попытки': 'First try',
    'Без подсказок': 'No hints',
    'Ваше время': 'Your time',
    'Ваше время и медиана': 'Your time and the median',
    'Ваши попытки:': 'Your attempts:',
    'Ваши попытки и медиана': 'Your attempts and the median',
    'медиана': 'median',
    'Медиана времени': 'Median time',
    'Медиана попыток': 'Median attempts',
    'Быстрее': 'Faster than',
    'игроков': 'of players',
    'Меньше попыток, чем у': 'Fewer attempts than',
    'Распределение попыток': 'Attempts distribution',
    'Популярные неверные ответы': 'Popular wrong answers',
    'Идеально! Меньше попыток не бывает': 'Perfect! There is no such thing as fewer attempts',
    'Быстрее всех!': 'Fastest!',
    'Меньше всех попыток!': 'Fewest attempts!',
    'Без лишних попыток!': 'No extra attempts!',
    'Новые выпуски вышли': 'New games are out',
    'Обновить': 'Refresh',
    'Решено': 'Solved'
  };

  var lang = document.documentElement.getAttribute('data-ui-lang') === 'en' ? 'en' : 'ru';

  function t(text) {
    if (lang === 'en' && Object.prototype.hasOwnProperty.call(EN, text)) return EN[text];
    return text;
  }

  window.interovesUi = {
    lang: lang,
    isEnglish: lang === 'en',
    t: t,
    // Extra pairs from a script that owns its copy: interovesUi.add({ 'ru': 'en' }).
    add: function (pairs) {
      Object.keys(pairs || {}).forEach(function (key) { EN[key] = pairs[key]; });
    }
  };
})();
