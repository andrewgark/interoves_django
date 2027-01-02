"""Gameplay semantics: every possible reading, full root-set equality."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings

from games.puzzles.censorly.lexical.core import fold
from games.puzzles.censorly.lexical.match import matching_lemmas
from games.puzzles.censorly.lexical.semantics import (
    explain,
    initially_open,
    opens,
    readings_of,
)
from games.puzzles.censorly.offline.tools.review.explain_pair import explain_pair
from games.puzzles.censorly.text.tokenize import (
    build_puzzle_payload,
    content_token_open_at_start,
    tokenize_text,
)


def _has_sense_structure(lemma, sense):
    from games.puzzles.censorly.lexical.match.rootbank import structures_of
    return any(
        sense in structure
        and any(not part.startswith('sense:') for part in structure)
        for structure in structures_of(lemma)
    )

TRUE_CASES = (
    ('пчела', 'пчёлами', 'lexeme'),
    ('улей', 'улья', 'lexeme'),
    ('право', 'правую', 'root'),
    ('право', 'правого', 'root'),
    ('улей', 'ульями', 'lexeme'),
    ('белка', 'белки', 'lexeme'),
    ('белок', 'белки', 'lexeme'),
    ('Белка', 'белки', 'lexeme'),
    ('БЕЛКА', 'белки', 'lexeme'),
    ('прибыть', 'прибыли', 'lexeme'),
    ('прибыль', 'прибыли', 'lexeme'),
    ('выходить', 'выход', 'root'),
    ('прийти', 'приходить', 'root'),
    ('писать', 'написать', 'root'),
    ('мыть', 'мыться', 'root'),
    ('открыть', 'открыться', 'root'),
    ('работа', 'работать', 'root'),
    ('работа', 'рабочий', 'root'),
    ('сила', 'сильный', 'root'),
    ('белый', 'белизна', 'root'),
    ('читать', 'чтение', 'root'),
    ('дом', 'домик', 'root'),
    ('кот', 'котик', 'root'),
    ('рука', 'ручка', 'root'),
    ('нога', 'ножка', 'root'),
    ('книга', 'книжка', 'root'),
    ('мать', 'матушка', 'root'),
    ('человек', 'люди', 'lexeme'),
    ('ребёнок', 'дети', 'lexeme'),
    ('год', 'лет', 'lexeme'),
    ('хороший', 'лучше', 'lexeme'),
    ('хороший', 'лучший', 'lexeme'),
    ('плохой', 'хуже', 'lexeme'),
    ('большой', 'больший', 'root'),
    ('большой', 'больше', 'lexeme'),
    ('два', 'второй', 'grammar'),
    ('три', 'третий', 'grammar'),
    ('пять', 'пятый', 'grammar'),
    ('строить', 'страивать', 'root'),
    # Short masculine of «сырой» is also «сыр». Damp stays linked.
    ('сырой', 'сырость', 'root'),
    ('пологий', 'пологость', 'root'),
    ('устать', 'усталость', 'root'),
    ('стоять', 'стоянка', 'root'),
    ('стать', 'становиться', 'root'),
    ('ставить', 'ставка', 'root'),
    ('разить', 'поражать', 'root'),
    ('отражатель', 'отражение', 'root'),
    ('запас', 'запасать', 'root'),
    ('спасти', 'спасение', 'root'),
    ('плести', 'плетение', 'root'),
    ('грести', 'гребля', 'root'),
    ('марь', 'маревый', 'root'),
    ('мир', 'мировой', 'root'),  # multi: peace|world
    ('мирный', 'перемирие', 'root'),
    ('мирской', 'мирянин', 'root'),
    ('смирный', 'смирить', 'root'),
    ('море', 'морской', 'root'),
    ('вести', 'водить', 'root'),
    ('завод', 'заводский', 'root'),
    ('общий', 'общность', 'root'),
    ('общество', 'общественный', 'root'),
    ('средний', 'середина', 'root'),
    ('длина', 'длинный', 'root'),
    ('удар', 'ударить', 'root'),
    ('равный', 'равенство', 'root'),
    ('верх', 'вершина', 'root'),
    ('совершить', 'завершить', 'root'),
    ('гадкий', 'гадость', 'root'),
    ('следить', 'слежка', 'root'),
    ('следствие', 'расследование', 'root'),
    ('умирать', 'смерть', 'root'),
    ('умереть', 'мертвый', 'root'),
    ('морить', 'моровой', 'root'),
    ('замирать', 'замереть', 'root'),
    ('направление', 'направить', 'root'),
    ('правительство', 'правитель', 'root'),
    ('справка', 'справочник', 'root'),
    ('правда', 'правдивый', 'root'),
    ('править', 'правительство', 'root'),
    ('править', 'исправить', 'root'),
    ('заправка', 'заправить', 'root'),
    ('приправа', 'заправить', 'root'),
    ('совет', 'советовать', 'root'),
    ('ответ', 'ответить', 'root'),
    ('ответственность', 'ответственный', 'root'),
    ('привет', 'приветствие', 'root'),
    ('соответствие', 'соответствовать', 'root'),
    ('завет', 'завещать', 'root'),
    ('весть', 'известить', 'root'),
    ('сторона', 'сторонник', 'root'),
    ('часть', 'частичный', 'root'),
    ('счастье', 'счастливый', 'root'),
    ('сладкий', 'сладость', 'root'),
    ('солод', 'солодить', 'root'),
    ('трава', 'травяной', 'root'),
    ('отрава', 'отравить', 'root'),
    ('ключ', 'ключица', 'root'),
    ('включать', 'выключить', 'root'),
    ('город', 'городской', 'root'),
    ('ряд', 'рядовой', 'root'),
    ('дело', 'деловой', 'root'),
    ('суд', 'судить', 'root'),
    ('класть', 'вклад', 'root'),
    ('сад', 'садовник', 'root'),
    ('сидеть', 'сиденье', 'root'),
    ('знать', 'знание', 'root'),
    ('вертеть', 'отвертка', 'root'),
    ('тяга', 'тянуть', 'root'),
    ('катить', 'прокат', 'root'),
    ('качать', 'качели', 'root'),
    ('течь', 'течение', 'root'),
    ('точить', 'точилка', 'root'),
    ('рвать', 'взрыв', 'root'),
    ('рыть', 'ров', 'root'),
    ('рубить', 'порубка', 'root'),
    ('рубль', 'рублевый', 'root'),
    ('влечь', 'увлечение', 'root'),
    ('волокно', 'волокнистый', 'root'),
    ('бог', 'божественный', 'root'),
    ('богатый', 'богатство', 'root'),
    ('богатый', 'обогащать', 'root'),
    ('современный', 'современник', 'root'),
    ('ученый', 'наука', 'root'),
    ('поучение', 'поучительный', 'root'),
    ('существовать', 'существование', 'root'),
    ('суть', 'сущность', 'root'),
    ('обожать', 'обожатель', 'root'),
    ('формулировка', 'сформулировать', 'root'),
    ('изучать', 'изучение', 'root'),
    ('везти', 'перевозка', 'root'),
    ('сухой', 'сушить', 'root'),
    ('смешать', 'смесь', 'root'),
    ('мешать', 'помеха', 'root'),
    ('напряжение', 'напряженный', 'root'),
    ('слушать', 'слушатель', 'root'),
    ('кусать', 'укус', 'root'),
    ('мрак', 'мрачный', 'root'),
    ('решение', 'решать', 'root'),
    ('беречь', 'бережный', 'root'),
    ('друг', 'дружба', 'root'),
    ('лишний', 'излишний', 'root'),
    ('лишать', 'лишение', 'root'),
    ('приобрести', 'обрести', 'root'),
    ('важный', 'важность', 'root'),
    ('нравственный', 'безнравственный', 'root'),
    ('сочетать', 'сочетание', 'root'),
    ('считать', 'подсчитать', 'root'),
    ('считывать', 'читать', 'root'),
    ('слово', 'словесный', 'root'),
    ('словарь', 'словарный', 'root'),
    ('бедный', 'бедствие', 'root'),
    ('победа', 'победить', 'root'),
    ('убеждать', 'убеждение', 'root'),
    ('постель', 'стелить', 'root'),
    ('зреть', 'зрение', 'root'),
    ('зеркало', 'зеркальный', 'root'),
    ('мороз', 'замерзать', 'root'),
    ('мерзкий', 'мерзость', 'root'),
    ('вес', 'весить', 'root'),
    ('вешать', 'вешалка', 'root'),
    ('лить', 'заливать', 'root'),
    ('влияние', 'влиять', 'root'),
    ('растение', 'растительность', 'root'),
    ('роща', 'рощица', 'root'),
    ('вязать', 'связь', 'root'),
    ('вязкий', 'вязкость', 'root'),
    ('голос', 'голосовать', 'root'),
    ('гласный', 'гласность', 'root'),
    ('ступать', 'ступень', 'root'),
    ('преступление', 'преступник', 'root'),
    ('простоять', 'застой', 'root'),
    ('состоять', 'состояние', 'root'),
    ('поставить', 'поставка', 'root'),
    ('состав', 'составить', 'root'),
    ('понять', 'понятие', 'root'),
    ('нанять', 'наем', 'root'),
    ('дать', 'отдать', 'root'),
    ('дар', 'одарить', 'root'),
    ('задача', 'задавать', 'root'),
    ('продать', 'продажа', 'root'),
    ('бить', 'забить', 'root'),
    ('битва', 'боец', 'root'),
    ('нести', 'поднести', 'root'),
    ('тереть', 'натереть', 'root'),
    ('стирать', 'стирка', 'root'),
    ('жить', 'жизнь', 'root'),
    ('оживить', 'оживление', 'root'),
    ('резать', 'отрезать', 'root'),
    ('пить', 'выпить', 'root'),
    ('быть', 'бытие', 'root'),
    ('раб', 'рабство', 'root'),
    ('душа', 'душевный', 'root'),
    ('дух', 'духовный', 'root'),
    ('много', 'многий', 'root'),
    ('умножение', 'умножить', 'root'),
    ('цель', 'целевой', 'root'),
    ('хлопать', 'прихлопнуть', 'root'),
    ('хлопок', 'хлопковый', 'root'),
    ('трепать', 'истрепать', 'root'),
    ('трепет', 'трепетать', 'root'),
    ('бред', 'бредовой', 'root'),
    ('брод', 'бродяга', 'root'),
    ('сват', 'свадьба', 'root'),
    ('опыт', 'испытать', 'root'),
    ('окно', 'окошко', 'root'),
    ('чудо', 'чудесный', 'root'),
    ('орёл', 'Орёл', 'exact'),
    ('мёд', 'мед', 'exact'),
    ('евросоюз', 'ЕС', 'alias'),
    ('университет', 'универ', 'alias'),
    ('фотография', 'фото', 'alias'),
    ('килограмм', 'кг', 'alias'),
    ('километр', 'км', 'alias'),
    ('миллион', 'млн', 'alias'),
    ('французский', 'фр', 'alias'),
    ('английский', 'англ', 'alias'),
    ('рим', 'римской', 'root'),
    ('рим', 'римский', 'root'),
    ('рим', 'римлянин', 'root'),
    ('париж', 'парижский', 'root'),
    ('москва', 'московский', 'root'),
    ('китай', 'китайский', 'root'),
    ('франция', 'французский', 'root'),
    ('украина', 'украинский', 'root'),
    ('австралия', 'австралийский', 'root'),
    ('армения', 'армянский', 'root'),
    ('беларусь', 'белорусский', 'root'),
    ('бразилия', 'бразильский', 'root'),
    ('грузия', 'грузинский', 'root'),
    ('израиль', 'израильский', 'root'),
    ('иран', 'иранский', 'root'),
    ('ирак', 'иракский', 'root'),
    ('канада', 'канадский', 'root'),
    ('казахстан', 'казахстанский', 'root'),
    ('крым', 'крымский', 'root'),
    ('мексика', 'мексиканский', 'root'),
    ('польша', 'польский', 'root'),
    ('сибирь', 'сибирский', 'root'),
    ('турция', 'турецкий', 'root'),
    ('кавказ', 'кавказский', 'root'),
    ('африка', 'африканский', 'root'),
    ('англия', 'английский', 'root'),
    ('байкал', 'байкальский', 'root'),
    ('толстой', 'толстовский', 'root'),
    ('петербург', 'петербургский', 'root'),
    # Nursery «мама» is reviewed into the мать root.
    ('мама', 'мать', 'root'),
    ('мать', 'мама', 'root'),
    ('мамочка', 'материнский', 'root'),
    # An «-о» adverb is the neuter short form of its adjective.
    ('близко', 'близких', 'lexeme'),
    ('широко', 'широких', 'lexeme'),
    ('легко', 'лёгких', 'lexeme'),
    # A parenthetical word keeps the verb or noun it is a form of
    # (complaint #360: Может → могут).
    ('может', 'могут', 'lexeme'),
    ('мочь', 'может', 'lexeme'),
    ('кажется', 'казаться', 'lexeme'),
    ('словом', 'слова', 'lexeme'),
    # Halves of hyphenated compounds are tokens of their own.
    ('юг', 'юго', 'root'),
    ('южный', 'юго', 'root'),
    ('север', 'северо', 'root'),
    # русско has no dictionary parse; its predicted short form is русский's.
    ('русский', 'русско', 'lexeme'),
    ('политика', 'политико', 'root'),
    ('история', 'историко', 'root'),
    ('английский', 'англо', 'root'),
    ('взаимный', 'взаимо', 'root'),
    ('20', 'XX', 'alias'),
    ('19', 'XIX', 'alias'),
    ('99', 'XCIX', 'alias'),
)

FALSE_CASES = (
    # «право» opens the side (правый), not «being right» (complaint 495).
    'право', 'правда',
    'мама', 'материться',
    'сад', 'сажать',
    'вил', 'развивающемуся',
    'вить', 'развить',
    'вить', 'развитой',
    'расти', 'растение',
    'пчела', 'пчеловод',
    'пчела', 'пчеловодство',
    'мёд', 'медоносный',
    'мед', 'медоносный',
    'вода', 'водопад',
    'лес', 'лесостепь',
    'земля', 'землетрясение',
    'вода', 'водить',
    'лето', 'лететь',
    'семь', 'семья',
    'полный', 'половина',
    'соты', 'сотня',
    'страна', 'странный',
    'крупа', 'крупный',
    'чета', 'чётный',
    'душа', 'душный',
    'год', 'годный',
    'свет', 'светский',
    'отражать', 'поражать',
    'образ', 'образование',
    'один', 'однажды',
    'свой', 'усвоить',
    'гора', 'горний',
    'голова', 'глава',
    'голова', 'уголовный',
    'голова', 'главный',
    'белый', 'белок',
    'белый', 'белка',
    'север', 'северо-западный',
    'пчила', 'пчела',
    'bee', 'пчела',
    'Moscow', 'Москва',
    'краса', 'красный',
    'плоть', 'плотный',
    'друг', 'другой',
    'лебеда', 'лебединый',
    'червь', 'червовый',
    'колос', 'колосник',
    'сырник', 'сырость',
    'ворон', 'воронение',
    'слава', 'слово',
    'слово', 'условие',
    'мел', 'мельник',
    'мел', 'молоть',
    'мелкий', 'молоть',
    'печка', 'печаль',
    'печка', 'обеспечить',
    'печка', 'пещера',
    'печка', 'печень',
    'раз', 'образ',
    'сразу', 'образ',
    'зараза', 'раз',
    'личинка', 'отличие',
    'брачный', 'забраться',
    'необходимый', 'выходить',
    'уставный', 'уставать',
    'устать', 'стоять',
    'достаточный', 'остаться',
    'цветок', 'бесцветный',
    'самец', 'самый',
    'жаль', 'жальник',
    'вкус', 'искусство',
    'вкус', 'искус',
    'стачка', 'такой',
    'мещанин', 'место',
    'простой', 'простить',
    'простой', 'простыня',
    'положить', 'пологость',
    'обруч', 'обручение',
    'стоять', 'уставный',
    'стоять', 'достаточный',
    'образ', 'выражать',
    'разить', 'выражать',
    'отражатель', 'поражать',
    'запас', 'опасность',
    'запас', 'пастух',
    'пастух', 'спасти',
    'плести', 'плот',
    'плот', 'плотник',
    'грести', 'гроб',
    'гроб', 'погреб',
    'погребок', 'погребение',
    'маревый', 'мара',
    'мир', 'море',
    'мир', 'умирать',
    'морить', 'умирать',
    'мор', 'смерть',
    'выморить', 'вымирать',
    'замирать', 'умирать',
    'замереть', 'умереть',
    'уморительный', 'уморить',
    'морилка', 'морить',
    'справка', 'направление',
    'справка', 'правительство',
    'правительство', 'исправить',
    'заправка', 'приправа',
    'расправа', 'расправить',
    'совет', 'ответ',
    'совет', 'ответственность',
    'ответ', 'ответственность',
    'совет', 'привет',
    'ответ', 'завет',
    'привет', 'вещать',
    'совет', 'вечный',
    'соответствие', 'ответ',
    # Surface «весть» is also an imperative of «ведать»; close lemma neighbours instead.
    'ведать', 'известить',
    'разведка', 'повесть',
    'сведущий', 'вестник',
    'ведать', 'совесть',
    'ведать', 'ведьма',
    'ведать', 'невеста',
    'известить', 'ведьма',
    'известить', 'невеста',
    'сторона', 'страна',
    'страна', 'страница',
    'сторона', 'пространство',
    'часть', 'счастье',
    'часть', 'участок',
    'часть', 'участие',
    'сладкий', 'солод',
    'трава', 'отрава',
    'трава', 'травить',
    'ключ', 'включать',
    'ключ', 'приключение',
    'включать', 'приключение',
    'город', 'гражданин',
    'город', 'огород',
    'город', 'награда',
    'город', 'град',
    'ряд', 'наряд',
    'порядок', 'снаряд',
    'сказать', 'указать',
    'сказать', 'наказать',
    # Surface «дело» is also a rare form of «деть».
    'деловой', 'одеть',
    'изделие', 'надеть',
    'дело', 'действие',
    'суд', 'ссуда',
    'суд', 'рассудок',
    'класть', 'склад',
    'сад', 'сидеть',
    'сад', 'осада',
    'сидеть', 'седло',
    'держать', 'дергать',
    'держать', 'драть',
    'знать', 'знак',
    'знать', 'значение',
    'знак', 'знакомый',
    'вертеть', 'вернуть',
    'тяга', 'тяжелый',
    'катить', 'качать',
    'течь', 'точить',
    'восток', 'течение',
    'рвать', 'рыть',
    # Surface «взрыв» also parses against «взрыть».
    'взорвать', 'рыть',
    'взрывной', 'рытвина',
    'рубить', 'рубль',
    'рубить', 'рубашка',
    'влечь', 'волокно',
    'влечь', 'волочь',
    'бог', 'богатый',
    'бог', 'обогащать',
    'бог', 'обожать',
    'время', 'современник',
    'поучительный', 'ученый',
    'суть', 'существовать',
    'формула', 'сформулировать',
    'учить', 'изучать',
    'везти', 'везение',
    'сухой', 'суша',
    'сеять', 'рассеянный',
    'вмешательство', 'смесь',
    'запрячь', 'напряжение',
    'слушать', 'послушный',
    'нести', 'наш',
    'кусать', 'искушение',
    'мрак', 'обморок',
    'решение', 'разрешение',
    'беречь', 'небрежный',
    'друг', 'дружина',
    'дробь', 'подробный',
    'лишний', 'лишь',
    'лихой', 'лишний',
    'долг', 'должность',
    'изобрести', 'приобрести',
    'важный', 'уважение',
    'нрав', 'нравиться',
    'жесткий', 'жестокий',
    'медленный', 'немедленно',
    'наблюдать', 'соблюдать',
    'как', 'качество',
    'наружный', 'обнаружить',
    'вода', 'водка',
    'здоровье', 'поздравить',
    'мышь', 'мышца',
    'шлем', 'ошеломить',
    'сочетание', 'четко',
    'считать', 'читатель',
    'войти', 'превзойти',
    'пословица', 'слово',
    'сочетать', 'четко',
    'словарь', 'слово',
    'бедный', 'убеждать',
    'бедный', 'победа',
    'стол', 'постель',
    'зеркало', 'зреть',
    'мороз', 'мерзкий',
    'вес', 'вешать',
    'лить', 'влияние',
    'расти', 'роща',
    'вязать', 'вязкий',
    'голос', 'гласный',
    'голос', 'согласие',
    'ступить', 'преступление',
    'простой', 'остальные',
    'простой', 'состоит',
    'остальные', 'состоит',
    'стоять', 'стать',
    'стоять', 'ставить',
    'стоять', 'остальной',
    'стоять', 'состоять',
    'стать', 'ставить',
    'оставить', 'остановить',
    'ставить', 'поставить',
    'три', 'строить',
    'водить', 'вождь',
    'водить', 'сводник',
    'водить', 'завод',
    'водить', 'производство',
    'мирный', 'мирской',
    'мирный', 'смирный',
    'общий', 'общество',
    'общий', 'общаться',
    'один', 'одинаковый',
    'один', 'одинокий',
    'средний', 'средство',
    'длина', 'долина',
    'удар', 'ударение',
    'равный', 'ровный',
    'равный', 'равнина',
    'верх', 'совершить',
    'гад', 'гадкий',
    'следить', 'следствие',
    'следить', 'наследство',
    'следить', 'преследовать',
    'следствие', 'следовательно',
    'взять', 'понять',
    'взять', 'нанять',
    'взять', 'емкость',
    'дать', 'дар',
    'дать', 'задача',
    'дать', 'продать',
    'бить', 'битва',
    'нести', 'износ',
    'тереть', 'стирать',
    'жить', 'оживить',
    'резать', 'резкий',
    'пить', 'пьяный',
    'пить', 'поить',
    'валить', 'валик',
    'мести', 'метель',
    'плавать', 'плавить',
    'гореть', 'горе',
    'мера', 'пример',
    'ткать', 'точка',
    'быть', 'быт',
    'быть', 'забыть',
    'кидать', 'скидка',
    'речь', 'срок',
    'пустить', 'отпуск',
    'гнуть', 'гибнуть',
    'делить', 'отдел',
    'говорить', 'уговор',
    'колоть', 'кол',
    'двигать', 'движимость',
    'строение', 'настроение',
    'работа', 'раб',
    'белый', 'белье',
    'есть', 'яд',
    'учить', 'наука',
    'толкать', 'толокно',
    'свет', 'свеча',
    'просить', 'вопрос',
    'искать', 'иск',
    'верить', 'проверить',
    # хватать/хватить relabelled 2026-12-10 (aspect check): хватать is also
    # the imperfective of хватить (не хватает), so the pair opens.
    'мысль', 'промышленность',
    'топать', 'утопать',
    'нож', 'заноза',
    'крутить', 'крутой',
    'душа', 'дух',
    'дух', 'воздух',
    'думать', 'дума',
    'полный', 'выполнить',
    'добавить', 'забава',
    'ум', 'уметь',
    'любить', 'любоваться',
    'сила', 'насилие',
    'целый', 'исцелить',
    'целый', 'цель',
    'много', 'умножение',
    'много', 'множество',
    'целовать', 'цель',
    'хлопать', 'хлопок',
    'хлопать', 'хлопоты',
    'трепать', 'трепет',
    'лупить', 'лупа',
    'бред', 'брод',
    'сват', 'свой',
    'сукно', 'сучить',
    'особа', 'способ',
    'помнить', 'мнение',
    'палить', 'опала',
    'острый', 'острог',
    'тушить', 'тухлый',
    'опыт', 'пытка',
    'липа', 'липкий',
    'окно', 'очки',
    'мигать', 'минуть',
    'половина', 'половой',
    'сдоба', 'удобный',
    'баба', 'бабочка',
    'вдох', 'дохлый',
    'основа', 'сновать',
    'чудо', 'причуда',
    'начать', 'начальник',
    'тупой', 'тупик',
    'пух', 'опушка',
    'обман', 'манить',
    'рим', 'париж',
    'москва', 'китай',
)


class SemanticsTests(SimpleTestCase):
    def test_year_form_let_does_not_use_the_flight_root_fallback(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        self.assertFalse(MATCHER.relation(ANALYZER.guess('лет'), ANALYZER.target('взлетом')))
        self.assertFalse(MATCHER.relation(ANALYZER.guess('лет'), ANALYZER.target('пролете')))
        self.assertEqual(MATCHER.relation(ANALYZER.guess('лет'), ANALYZER.target('год')), 'lexeme')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('лететь'), ANALYZER.target('взлететь')), 'root')

    def test_belykh_uses_adjective_reading(self):
        readings = {(item.lemma, item.pos) for item in readings_of('белых')}
        self.assertIn(('белый', 'ADJF'), readings)
        self.assertNotIn(('белых', 'NOUN'), readings)
        self.assertTrue(opens('белый', 'белых'))
        self.assertTrue(opens('белых', 'белый'))

    def test_donskoy_adjective_variant_uses_existing_root(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        self.assertEqual(assignment_of('донский')['source'], 'REVIEWED_DERIVED_ROOT')
        # The river Дон, not дно (audit 2026-12-30 (Бриллиантовая рука)).
        self.assertEqual(structures_of('донский'), (('root:don_river',),))
        self.assertTrue(opens('донской', 'донский'))
        self.assertTrue(opens('донский', 'донской'))

    def test_lived_and_prosperous_meanings_stay_apart(self):
        self.assertFalse(opens('жил', 'зажиточной'))
        self.assertFalse(opens('зажиточной', 'жил'))
        self.assertTrue(opens('зажиточный', 'зажиточность'))

    def test_living_family_has_narrow_subclusters(self):
        self.assertTrue(opens('жилище', 'жилищный'))
        self.assertFalse(opens('жилище', 'живой'))
        self.assertTrue(opens('заживление', 'заживлять'))
        self.assertFalse(opens('заживление', 'жизнь'))
        self.assertTrue(opens('сожительство', 'сожительствовать'))
        self.assertFalse(opens('сожительство', 'жизнь'))
        self.assertTrue(opens('нажива', 'наживка'))
        self.assertFalse(opens('нажива', 'жить'))
        self.assertTrue(opens('выживание', 'выжить'))
        self.assertFalse(opens('выживание', 'жилище'))

    def test_mathematics_opaque_family(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        for lemma in ('математика', 'математик', 'математический'):
            self.assertEqual(assignment_of(lemma)['source'], 'REVIEWED_OPAQUE_ROOT')
            self.assertEqual(structures_of(lemma), (('tikh:математ',),))
        self.assertTrue(opens('математика', 'математический'))
        self.assertTrue(opens('математический', 'математика'))

    def test_surname_dal_opens_oblique_forms(self):
        for form in ('Даля', 'Далю', 'Далем'):
            self.assertTrue(opens('Даль', form))
            self.assertTrue(opens(form, 'Даль'))

    def test_chess_reviewed_family(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        for lemma in ('шахматы', 'шахматный', 'шахматист', 'шахматистка'):
            self.assertEqual(assignment_of(lemma)['source'], 'REVIEWED_DERIVED_ROOT')
            self.assertEqual(structures_of(lemma), (('root:шахмат',),))
        self.assertTrue(opens('шахматы', 'шахматная'))
        self.assertTrue(opens('шахматная', 'шахматы'))
        self.assertTrue(opens('шахматы', 'шахматистов'))
        self.assertFalse(opens('шахматы', 'мат'))
        self.assertFalse(opens('шах', 'шахматы'))

    def test_electricity_family_is_separate_from_electron(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of

        self.assertEqual(assignment_of('электрически')['source'], 'SEMANTIC_ROOT_ASSIGNMENT')
        for lemma in ('электричество', 'электрический', 'электрически', 'электрик', 'электричка'):
            with self.subTest(lemma=lemma):
                self.assertTrue(_has_sense_structure(lemma, 'sense:electricity'))
                self.assertFalse(opens('электрон', lemma))
                self.assertFalse(opens('электроника', lemma))
        self.assertTrue(opens('электричество', 'электрический'))
        self.assertTrue(opens('электрический', 'электрически'))
        self.assertTrue(opens('электричество', 'электричка'))
        self.assertTrue(opens('электричество', 'электро'))

    def test_reported_mississippi_sense_splits(self):
        self.assertFalse(opens('широта', 'обширной'))
        self.assertTrue(opens('обширность', 'обширный'))
        self.assertFalse(opens('конец', 'исконный'))
        self.assertTrue(opens('искони', 'исконный'))
        self.assertFalse(opens('включать', 'исключительно'))
        self.assertTrue(opens('исключать', 'исключение'))
        self.assertTrue(opens('исключительный', 'исключительно'))

    def test_clear_explain_and_find_out_are_separate_senses(self):
        # Complaint #370: ясно opened «Объясняется».
        for guess, target in (
            ('ясно', 'объясняется'), ('ясный', 'объяснение'), ('ясно', 'пояснил'),
            ('ясно', 'выяснилось'), ('выяснить', 'объяснить'), ('ясно', 'необъяснимое'),
            ('ясный', 'яснотка'),
        ):
            with self.subTest(expected='CLOSED', guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (
            ('ясно', 'ясность'), ('неясно', 'ясный'), ('ясно', 'прояснилось'),
            ('объяснение', 'пояснить'), ('разъяснил', 'объяснение'),
            ('необъяснимый', 'объяснить'), ('выяснить', 'уяснить'),
            ('выясняет', 'невыясненных'), ('яснотковые', 'яснотка'),
        ):
            with self.subTest(expected='OPEN', guess=guess, target=target):
                self.assertTrue(opens(guess, target))

    def test_reported_ver_tir_sred_false_positives(self):
        for guess, target in (
            ('вера', 'неуверенности'),
            ('трутся', 'простирается'),
            ('среды', 'среднего'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('вера', 'верить'),
            ('уверенность', 'неуверенности'),
            ('простираться', 'распростираться'),
            ('тереться', 'потереться'),
            ('средний', 'середина'),
            ('среда', 'среды'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(matching_lemmas(tokenize_text(target), guess))

    def test_neighboring_ver_tir_sred_subfamilies(self):
        for guess, target in (
            ('вера', 'поверка'),
            ('тереть', 'постирать'),
            ('середина', 'середняк'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('проверка', 'поверка'),
            ('стирать', 'постирать'),
            ('середняк', 'середнячество'),
            ('середина', 'средний'),
            ('вера', 'поверить'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(matching_lemmas(tokenize_text(target), guess))

    def test_more_ver_and_tor_subfamilies(self):
        for guess, target in (
            ('вера', 'доверенность'),
            ('вера', 'изувер'),
            ('тереть', 'натореть'),
            ('тереть', 'торить'),
            ('тереть', 'затор'),
            ('тереть', 'тороватый'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(matching_lemmas(tokenize_text(target), guess))

        for guess, target in (
            ('доверить', 'доверенность'),
            ('доверенность', 'поверенный'),
            ('изувер', 'изуверство'),
            ('натореть', 'понатореть'),
            ('торить', 'проторить'),
            ('затор', 'заторный'),
            ('тороватый', 'тороватость'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(matching_lemmas(tokenize_text(target), guess))

    def test_fine_sense_splits_for_shir_kon_klyuch_chast(self):
        self.assertTrue(opens('широкий', 'расширение'))
        self.assertTrue(opens('широта', 'широкий'))
        self.assertTrue(opens('широта', 'широтный'))
        self.assertFalse(opens('широкий', 'широтный'))
        self.assertFalse(opens('ширина', 'ширинка'))

        self.assertTrue(opens('конец', 'окончание'))
        self.assertFalse(opens('конец', 'конечно'))
        self.assertFalse(opens('конец', 'досконально'))
        self.assertFalse(opens('конец', 'наконечник'))
        self.assertFalse(opens('конец', 'испокон'))
        # Конечность is a limb (complaint 471): the finiteness reading is rare.
        self.assertFalse(opens('конец', 'конечностями'))
        self.assertTrue(opens('конечность', 'конечностями'))
        self.assertTrue(opens('кончина', 'скончаться'))

        self.assertFalse(opens('ключ', 'клюшка'))
        self.assertFalse(opens('ключ', 'уключина'))
        self.assertFalse(opens('включать', 'исключительный'))
        for include in ('включать', 'включаться', 'включение', 'включить', 'включиться'):
            for exclude in ('исключать', 'исключаться', 'исключение', 'исключить'):
                self.assertFalse(opens(include, exclude), (include, exclude))
                self.assertFalse(opens(exclude, include), (exclude, include))
        self.assertTrue(opens('исключение', 'исключительный'))
        self.assertTrue(opens('исключение', 'исключить'))

        self.assertTrue(opens('часть', 'частный'))
        self.assertTrue(opens('частник', 'частный'))
        self.assertFalse(opens('часть', 'частник'))
        self.assertFalse(opens('участие', 'участливый'))
        self.assertFalse(opens('участие', 'причащение'))
        self.assertTrue(opens('причастие', 'причащение'))

    def test_reviewed_negations_take_base_structures(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of

        for base, negated in (
            ('большой', 'небольшой'),
            ('зависимый', 'независимый'),
            ('известный', 'неизвестный'),
            ('известность', 'неизвестный'),
            ('законный', 'незаконный'),
            ('определенность', 'неопределенность'),
            ('возможно', 'невозможно'),
            ('простой', 'непростой'),
            ('удача', 'неудача'),
            ('эффективный', 'неэффективность'),
        ):
            self.assertTrue(opens(base, negated), (base, negated))
            self.assertTrue(opens(negated, base), (negated, base))
        self.assertEqual(assignment_of('неизвестный')['source'], 'NEGATION_OF_BASE')

    def test_okhotno_is_willingness_and_okhotnik_is_hunting(self):
        self.assertTrue(opens('хотеть', 'охотно'))
        self.assertTrue(opens('охота', 'охотник'))
        self.assertTrue(opens('охотник', 'охотничий'))
        self.assertFalse(opens('охотник', 'охотно'))
        self.assertTrue(opens('охотно', 'неохотно'))

    def test_reviewed_loanword_families_share_tikhonov_roots(self):
        for guess, target in (
            ('система', 'системный'),
            ('система', 'систематический'),
            ('энергия', 'энергетический'),
            ('теория', 'теоретический'),
            ('функция', 'функциональный'),
            ('физика', 'физический'),
            ('квант', 'квантовый'),
            ('интеграл', 'интегрировать'),
            ('механика', 'механический'),
            ('термодинамика', 'термодинамический'),
            ('литература', 'литературный'),
            ('анализ', 'аналитический'),
            ('потенциал', 'потенциальный'),
            ('реакция', 'реакционный'),
        ):
            self.assertTrue(opens(guess, target), (guess, target))
            self.assertTrue(opens(target, guess), (target, guess))
        for guess, target in (
            ('цикл', 'циклевать'),
            ('фаза', 'афазия'),
            ('максимум', 'максима'),
        ):
            self.assertFalse(opens(guess, target), (guess, target))

    def test_proper_name_clusters_do_not_cut_root_families(self):
        # A cluster replaces its members' root; a word left on the old root
        # stops matching them (тибетка after тибетский joined Тибет).
        import subprocess
        import sys

        done = subprocess.run(
            [sys.executable, '-m', 'games.puzzles.censorly.offline.tools.review.cluster_split_audit'],
            capture_output=True, text=True,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr[-2000:])

    def test_proper_name_clusters_share_one_root(self):
        from games.puzzles.censorly.lexical.match.proper_names import CLUSTERS
        from games.puzzles.censorly.lexical.match.rootbank import structures_of

        for name, lemmas in CLUSTERS:
            roots = {
                tuple(part for part in structure if not part.startswith('sense:'))
                for lemma in lemmas
                for structure in structures_of(lemma)
                # A member's extra reading (США also on fam:штат) is not the cluster's.
                if name in structure
            }
            self.assertEqual(len(roots), 1, (name, roots))
            self.assertTrue(all(structures_of(lemma) for lemma in lemmas), name)
        for place, derived in (
            ('Япония', 'японский'),
            ('Япония', 'японец'),
            ('Европа', 'европейский'),
            ('Америка', 'американский'),
            ('Китай', 'китаец'),
            ('Франция', 'француз'),
            ('Париж', 'парижанин'),
            ('Лондон', 'лондонский'),
            ('Италия', 'итальянец'),
        ):
            self.assertTrue(opens(place, derived), (place, derived))
            self.assertTrue(opens(derived, place), (derived, place))
        # «франция» is also a form of франций, so only europium is checked here.
        self.assertFalse(opens('Европа', 'европий'))

    def test_negation_lookalikes_stay_closed(self):
        for base, lookalike in (
            ('водить', 'неводить'),
            ('дельный', 'недельный'),
            ('кий', 'некий'),
            ('ведомый', 'неведомый'),
            ('посредственный', 'непосредственный'),
            ('хватка', 'нехватка'),
            ('сушка', 'несушка'),
        ):
            self.assertFalse(opens(base, lookalike), (base, lookalike))

    def test_naibolee_joins_comparative_more(self):
        self.assertTrue(opens('более', 'наиболее'))
        self.assertTrue(opens('наиболее', 'более'))

    def test_neschastye_joins_luck_family(self):
        self.assertTrue(opens('счастье', 'несчастье'))
        self.assertTrue(opens('несчастный', 'несчастье'))

    def test_electron_and_electronics_are_distinct_clusters(self):
        self.assertTrue(_has_sense_structure('электрон', 'sense:electron_particle'))
        self.assertTrue(_has_sense_structure('электронный', 'sense:electronics'))
        self.assertTrue(_has_sense_structure('электроника', 'sense:electronics'))
        self.assertFalse(opens('электрон', 'электронный'))
        self.assertFalse(opens('электрон', 'электроника'))
        self.assertTrue(opens('электронный', 'электроника'))

    def test_sense_is_subclass_of_root_not_a_standalone_identity(self):
        from games.puzzles.censorly.lexical.match.rootbank import (
            root_components,
            sense_components,
            structures_of,
        )

        application = structures_of('применение')
        attachment = structures_of('приложение')
        self.assertTrue(application and attachment)
        self.assertFalse(opens('применение', 'приложение'))
        self.assertFalse(opens('приложение', 'применение'))
        self.assertEqual(root_components(application), (('fam:мен¹',),))
        self.assertEqual(
            root_components(attachment),
            (('fam:лаг|лег²|леж|леч²|лог|лож¹',),),
        )
        self.assertEqual(
            sense_components(application), (('sense:review_application',),),
        )
        self.assertEqual(
            sense_components(attachment), (('sense:review_attachment',),),
        )

    def test_semantic_structures_always_have_a_root_component(self):
        from games.puzzles.censorly.lexical.match.rootbank import structures_of
        from games.puzzles.censorly.lexical.splits import ASSIGNMENTS

        rootless = sorted(lemma for lemma in ASSIGNMENTS if not structures_of(lemma))
        # A sense lemma without a structure can never be opened.
        self.assertFalse(rootless[:20])
        for lemma in ASSIGNMENTS:
            for structure in structures_of(lemma):
                self.assertTrue(
                    any(not part.startswith('sense:') for part in structure),
                    lemma,
                )

    def test_audit_confirmed_semantic_root_assignments_restore_only_clear_cases(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        expected = {
            'архитектура': 'root:architecture',
            # A reviewed lexicalized compound: one whole root, not авто+мобиль.
            'автомобиль': 'root:автомобиль',
            'вспомнить': 'fam:мин¹|мн|мя²',
            'гладиатор': 'root:gladiator',
            'горестный': 'fam:гар|гор²',
            'живьем': 'fam:жи',
            'житейский': 'fam:жи',
            'житийный': 'fam:жи',
            'контрабанда': 'root:contraband',
            'концерт': 'root:concert',
            'неблизкий': 'fam:ближ|близ',
            'недорогой': 'fam:дорог¹|дорож¹|драж²',
            'операбельный': 'root:operation',
            'патриотизм': 'root:patriot',
            'приборный': 'fam:бер|бир|бор¹|бр¹',
            'революция': 'root:revolution',
            'рабыня': 'fam:раб',
            'снятый': 'fam:ем|им¹|йм|ним|ня|ым²|я¹|∅',
            'ткацкий': 'fam:тк|ток²|точ²|тык|тыч',
            'ужаленный': 'fam:жал²',
            'химизатор': 'root:chemistry',
        }
        for lemma, root in expected.items():
            with self.subTest(lemma=lemma):
                self.assertEqual(structures_of(lemma)[0][0], root)
                self.assertEqual(
                    assignment_of(lemma)['source'], 'SEMANTIC_ROOT_ASSIGNMENT',
                )

        # Multi-component or ambiguous Tikhonov analyses stay out of the
        # audit: it must not turn a component resemblance into a root.
        # «духовенство» gets its root from a reviewed nest anchor instead.
        self.assertEqual(
            assignment_of('духовенство')['source'], 'REVIEWED_NEST_ANCHOR',
        )

    def test_numeric_forms_share_numeral_roots(self):
        from games.puzzles.censorly.lexical.match.rootbank import structures_of

        for digit, word in (
            ('0', 'ноль'), ('1', 'один'), ('2', 'два'), ('3', 'три'),
            ('4', 'четыре'), ('5', 'пять'), ('6', 'шесть'), ('7', 'семь'),
            ('8', 'восемь'), ('9', 'девять'), ('10', 'десять'),
        ):
            with self.subTest(digit=digit):
                self.assertEqual(structures_of(digit), structures_of(word))
                self.assertTrue(opens(digit, word))
                self.assertTrue(opens(word, digit))
        self.assertFalse(opens('1', 'однажды'))
        self.assertFalse(opens('однажды', '1'))
        self.assertFalse(opens('1', 'заодно'))
        self.assertFalse(opens('заодно', '1'))

    def test_one_family_is_split_into_small_modern_senses(self):
        for lemma, sense in (
            ('один', 'sense:one'), ('одинарный', 'sense:one'),
            ('однажды', 'sense:once'), ('одиножды', 'sense:once'),
            ('заодно', 'sense:together_with'), ('одинешенек', 'sense:alone'),
            ('одинокий', 'sense:alone'), ('одинаковый', 'sense:same'),
            ('однако', 'sense:however'),
        ):
            self.assertTrue(_has_sense_structure(lemma, sense))
        for related in ('однажды', 'одиножды', 'заодно', 'одинокий', 'одинаковый', 'однако'):
            with self.subTest(related=related):
                self.assertFalse(opens('один', related))

    def test_predmet_is_not_the_sweep_root(self):
        self.assertTrue(_has_sense_structure('предмет', 'sense:object_item'))
        self.assertTrue(_has_sense_structure('метнуть', 'sense:sweep'))
        self.assertFalse(opens('предмет', 'метнул'))
        self.assertFalse(opens('метнул', 'предмет'))
        self.assertTrue(opens('предмет', 'предметный'))
        self.assertTrue(opens('метать', 'метнуть'))

    def test_sweep_family_has_clear_lexicalized_splits(self):
        clusters = {
            'сметана': 'sense:dairy',
            'разметка': 'sense:marking',
            'опрометчивый': 'sense:reckless',
        }
        for word, root in clusters.items():
            with self.subTest(word=word):
                self.assertTrue(_has_sense_structure(word, root))
                self.assertFalse(opens(word, 'метнул'))
                self.assertFalse(opens('метнул', word))
        # заметка leaves the sweep family for the notice one (reviewed_derived_roots.tsv).
        self.assertFalse(opens('заметка', 'метнул'))
        self.assertFalse(opens('метнул', 'заметка'))
        self.assertTrue(opens('заметка', 'заметить'))

    def test_sweep_family_remaining_lexicalized_clusters_are_separate(self):
        clusters = {
            'приметка': 'sense:note',
            'наметка': 'sense:sewing_baste',
            'сметка': 'sense:sewing_baste',
            'обметка': 'sense:sewing_baste',
            'намет': 'sense:tent_stack',
            'подметка': 'sense:sole',
            'подметный': 'sense:anonymous_note',
            'помет': 'sense:dung_mark',
            'перемет': 'sense:fishing_net',
            'переметчивый': 'sense:fickle',
        }
        for word, root in clusters.items():
            with self.subTest(word=word):
                self.assertTrue(_has_sense_structure(word, root))
                self.assertFalse(opens(word, 'метнул'))
                self.assertFalse(opens('метнул', word))

    def test_one_word_cardinal_numerals_share_digit_roots(self):
        from games.puzzles.censorly.lexical.match.rootbank import structures_of

        for digit, word in (
            ('11', 'одиннадцать'), ('12', 'двенадцать'),
            ('13', 'тринадцать'), ('14', 'четырнадцать'),
            ('15', 'пятнадцать'), ('16', 'шестнадцать'),
            ('17', 'семнадцать'), ('18', 'восемнадцать'),
            ('19', 'девятнадцать'), ('20', 'двадцать'),
            ('30', 'тридцать'), ('40', 'сорок'), ('50', 'пятьдесят'),
            ('60', 'шестьдесят'), ('70', 'семьдесят'),
            ('80', 'восемьдесят'), ('90', 'девяносто'),
            ('100', 'сто'), ('200', 'двести'), ('300', 'триста'),
            ('400', 'четыреста'), ('500', 'пятьсот'),
            ('600', 'шестьсот'), ('700', 'семьсот'),
            ('800', 'восемьсот'), ('900', 'девятьсот'),
            ('1000', 'тысяча'),
        ):
            with self.subTest(digit=digit):
                self.assertTrue(structures_of(word))
                self.assertEqual(structures_of(digit), structures_of(word))
                self.assertTrue(opens(digit, word))
                self.assertTrue(opens(word, digit))

    def test_domoy_does_not_use_spurious_domyit_reading(self):
        self.assertEqual(
            {(item.lemma, item.pos) for item in readings_of('домой')},
            {('домой', 'ADVB')},
        )
        self.assertFalse(opens('мыли', 'домой'))
        self.assertFalse(opens('домой', 'мыли'))

    def test_perednyuyu_is_not_the_verb_perednevat(self):
        # Complaint 493: the rare передневать brought день into «переднюю».
        self.assertFalse(opens('день', 'переднюю'))
        self.assertTrue(opens('передний', 'переднюю'))

    def test_criticism_family_shares_one_root_without_prakrit(self):
        for target in ('критикуют', 'критик', 'раскритиковали', 'критический', 'критиканство'):
            with self.subTest(target=target):
                self.assertTrue(opens('критика', target))
        self.assertFalse(opens('критика', 'пракрит'))

    def test_lone_ye_letter_is_not_a_form_of_byt(self):
        self.assertFalse(opens('был', 'е'))
        self.assertFalse(opens('быть', 'е'))
        self.assertTrue(opens('был', 'была'))

    def test_nem_pronoun_requires_preposition_in_article_context(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER, build_article_analysis
        from games.puzzles.censorly.text.tokenize import tokenize_text

        for phrase in ('нем', 'нем.'):
            with self.subTest(phrase=phrase):
                analysis = build_article_analysis(
                    tokenize_text(phrase), include_pronouns=False, cache_index=False,
                )
                target = analysis['index'].words[0]
                self.assertNotIn((2303, 'он'), target.lexemes)
                self.assertNotIn((2306, 'оно'), target.lexemes)
                self.assertEqual(
                    MATCHER.relation(
                        ANALYZER.guess('него', include_pronouns=False), target,
                    ),
                    '',
                )

        analysis = build_article_analysis(
            tokenize_text('о нем'), include_pronouns=False, cache_index=False,
        )
        target = analysis['index'].words[-1]
        self.assertIn((2303, 'он'), target.lexemes)
        self.assertEqual(
            MATCHER.relation(ANALYZER.guess('него', include_pronouns=False), target),
            'lexeme',
        )

    def test_nem_pronoun_recognizes_preposition_before_modifier(self):
        from games.puzzles.censorly.lexical.context import NEM_PRONOUN
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = tokenize_text('Говорили о самом нем.')
        nem = next(token for token in tokens if token.get('surface') == 'нем')
        self.assertEqual(nem['lemma'], NEM_PRONOUN.marker)

    def test_nem_after_non_prepositional_case_prepositions_is_german_abbreviation(self):
        from games.puzzles.censorly.lexical.context import NEM_GERMAN
        from games.puzzles.censorly.text.tokenize import tokenize_text

        for phrase in ('от нем. Koralle', 'к нем. Koralle'):
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                nem = next(token for token in tokens if token.get('surface') == 'нем')
                self.assertEqual(nem['lemma'], NEM_GERMAN.marker)

    def test_nem_pronoun_only_uses_prepositional_case_governors(self):
        from games.puzzles.censorly.lexical.context import NEM_PRONOUN
        from games.puzzles.censorly.text.tokenize import tokenize_text

        for phrase in ('о нем', 'в нем', 'на самом нем', 'при нем'):
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                nem = next(token for token in tokens if token.get('surface') == 'нем')
                self.assertEqual(nem['lemma'], NEM_PRONOUN.marker)

    def test_century_abbreviation_v_opens_with_vek(self):
        from games.puzzles.censorly.lexical.context import CENTURY_ABBR
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = tokenize_text('В XIX в. началась новая эпоха. В здании есть зал.')
        abbreviation = next(token for token in tokens if token.get('surface') == 'в')
        self.assertEqual(abbreviation['lemma'], CENTURY_ABBR.marker)
        self.assertFalse(abbreviation['initially_open'])
        self.assertIn(CENTURY_ABBR.marker, matching_lemmas(tokens, 'век'))
        self.assertTrue(any(
            token.get('surface') == 'В' and token.get('kind') == 'stop'
            for token in tokens
        ))

    def test_initials_are_closed_and_open_only_from_their_letter(self):
        from games.puzzles.censorly.lexical.context import CENTURY_ABBR, initial_context
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = tokenize_text('Д. В. Григорович и А. П. Чехов жили в XIX в. Толстой Л. Н. тоже.')
        initials = {
            token['surface']: token for token in tokens
            if token.get('surface') in {'Д', 'В', 'А', 'П', 'Л', 'Н'}
        }
        for letter, token in initials.items():
            with self.subTest(letter=letter):
                self.assertEqual(token['kind'], 'content')
                self.assertFalse(token['initially_open'])
                self.assertEqual(token['lemma'], initial_context(letter.lower()))
        self.assertEqual(matching_lemmas(tokens, 'век'), {CENTURY_ABBR.marker})
        self.assertEqual(matching_lemmas(tokens, 'далее'), set())
        self.assertEqual(matching_lemmas(tokens, 'в'), {initial_context('в')})
        self.assertEqual(matching_lemmas(tokens, 'а'), {initial_context('а')})
        # A lone capital letter before an ordinary word stays as it was.
        sentence = tokenize_text('Он ушёл. А потом вернулся.')
        self.assertEqual(
            next(token for token in sentence if token.get('surface') == 'А')['kind'], 'stop',
        )

    def test_letters_that_name_something_are_closed(self):
        from games.puzzles.censorly.lexical.context import initial_context
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        def letters(text):
            return [
                (token['surface'], token.get('initially_open') is False)
                for token in tokenize_text(text)
                if len(token.get('surface') or '') == 1 and token['surface'].isalpha()
            ]

        closed = {
            'Марки А-76, АИ-93 и Б-70.': ['А', 'Б'],
            'План Б — запуск, а не план А.': ['Б', 'А'],
            'Вступил в ВКП(б) в 1931 году.': ['б'],
            'Включает: а) сжатие; б) разгон.': ['а', 'б'],
            'Летом +27 °С, ток 1 А·м², напряжение 0,6 В для диода.': ['С', 'А', 'В'],
            'Юджин О’Нил шёл к ж/д вокзалу, дом 221-б.': ['О', 'ж', 'б'],
            'Литера «И» в марках, алоин А, алоин В.': ['И', 'А', 'В'],
            'Типы:\n• В — варикапы;\n• С — стабилитроны.': ['В', 'С'],
            'Это План А, а Кольцо В — центральное.': ['А', 'В'],
            'Витамины А (каротин), С (аскорбиновая кислота).': ['А', 'С'],
            'Единица 1 Кл × В × с.': ['В', 'с'],
            'Писали А. фон Шамиссо и Ф. де Соссюр.': ['А', 'Ф'],
            '— Поппэ А. Как была крещена Русь.': ['А'],
        }
        for text, expected in closed.items():
            with self.subTest(text=text):
                self.assertEqual([s for s, is_closed in letters(text) if is_closed], expected)

        still_open = (
            'А потом мы ушли. В 1937 году. С 1990 года. К 2000 году.',
            'В-третьих, Руис-и-Пикассо и рефлексия-в-себе, будучи 12-и лет.',
            'Пользователи Instagram’а и/или Facebook.',
            'Если б я знал, обратился б ли я к нему.',
            'Он родился в мая 1935 года В 1937 году переехал.',
        )
        for text in still_open:
            with self.subTest(text=text):
                self.assertEqual([s for s, is_closed in letters(text) if is_closed], [])

        # A numeral or a volume after a name is not an initial.
        self.assertFalse(any(
            token.get('initial')
            for token in tokenize_text('При Пу И отрёкся. Карлу I. Брокгауза и Ефрона Т. XIII.')
        ))

        tokens = tokenize_text('Бензин Б-70 и Б-92.')
        self.assertEqual(matching_lemmas(tokens, 'б'), {initial_context('б')})
        self.assertEqual(matching_lemmas(tokens, 'бы'), set())

    def test_fixed_abbreviations_open_only_in_their_phrase(self):
        from games.puzzles.censorly.text.tokenize import tokenize_text

        def kinds(text):
            return [
                (token['surface'], token['kind']) for token in tokenize_text(text)
                if token['kind'] in {'content', 'stop'}
            ]

        self.assertEqual(
            kinds('древовидные, веерные и т. д.')[-2:], [('т', 'stop'), ('д', 'stop')],
        )
        for text in ('и т.п.', 'т. е.', 'Т. е.', 'т. к.', 'т. н.', 'в т. ч.', 'и др.', 'и мн. др.', 'и пр.'):
            with self.subTest(text=text):
                self.assertTrue(all(kind == 'stop' for _surface, kind in kinds(text)))
        for text, closed in (
            ('Т. Е. Лоуренс', ['Т', 'Е']),
            ('Т. Н. Иванова', ['Т', 'Н']),
            ('латыни и др.-греч. языка', ['др']),
            ('на пр. Мира', ['пр']),
            ('буква т. Затем д.', ['т', 'д']),
        ):
            with self.subTest(text=text):
                tokens = dict(kinds(text))
                self.assertEqual([tokens[word] for word in closed], ['content'] * len(closed))

    def test_article_year_reading_does_not_inherit_flight_from_let(self):
        from games.puzzles.censorly.lexical.match import ANALYZER
        from games.puzzles.censorly.lexical.match.rootbank import structures_of

        tokens = tokenize_text('В 1975 году. Спустя пять лет совершили полёт.')
        for guess in ('полет', 'полёт', 'лететь', 'летать'):
            with self.subTest(guess=guess):
                matches = matching_lemmas(tokens, guess)
                self.assertNotIn('год', matches)
                self.assertIn('полет', matches)
        for guess in ('год', 'года'):
            with self.subTest(guess=guess):
                self.assertIn('год', matching_lemmas(tokens, guess))
        self.assertEqual(ANALYZER.target('лет', article_lemma='год').roots, set(structures_of('год')))
        self.assertEqual(ANALYZER.target('лёт', article_lemma='лет').roots, set(structures_of('лет')))

    def test_noble_sense_is_separate_from_cognition_and_acknowledgement(self):
        tokens = tokenize_text('Знатный холостяк признаётся в ошибке. Знатность рода.')
        for guess in ('признается', 'признаться', 'признать', 'знание', 'узнавать'):
            with self.subTest(guess=guess):
                self.assertNotIn('знатный', matching_lemmas(tokens, guess))
                self.assertFalse(opens(guess, 'Знатный'))
                self.assertFalse(opens('знатный', guess))
        self.assertTrue(opens('знатность', 'Знатный'))
        self.assertTrue(opens('знатный', 'знатного'))
        self.assertTrue(opens('признаться', 'признается'))
        self.assertTrue(opens('знание', 'узнавать'))

    def test_coma_context_stays_hidden_and_matches_only_the_noun(self):
        from games.puzzles.censorly.article.redact import build_public_view

        for phrase in (
            'В результате которой впадает в кому.',
            'Пациента ввели в глубокую искусственную кому.',
            'Пациент впал в диабетическую кому.',
        ):
            for pronouns in (True, False):
                with self.subTest(phrase=phrase, pronouns=pronouns), override_settings(CENSORLY_OPEN_PRONOUNS=pronouns,
                ):
                    payload = build_puzzle_payload(wiki_title='Пациент', body_text=phrase)
                    tokens = payload['body_tokens']
                    target = next(t for t in tokens if t['surface'] == 'кому')
                    view = build_public_view(payload)
                    public = next(t for t in view['body_tokens'] if t['id'] == target['id'])
                    self.assertFalse(public['revealed'])
                    self.assertNotIn('text', public)
                    for guess in ('кома', 'комой', 'кому'):
                        self.assertIn('кома', matching_lemmas(tokens, guess), guess)
                    for guess in ('кто', 'кого'):
                        self.assertNotIn('кома', matching_lemmas(tokens, guess), guess)

    def test_letu_is_summer_except_na_letu(self):
        # Complaint #373: «к лету 2012 года» opened for «летать» through лёт.
        for phrase in ('Лишь к лету 2012 года всё стало ясно.', 'Волна, подобная лету 1789 года.'):
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                for guess in ('летать', 'полёт', 'летучий'):
                    self.assertFalse(matching_lemmas(tokens, guess), guess)
                for guess in ('лето', 'летний'):
                    self.assertTrue(matching_lemmas(tokens, guess), guess)
        tokens = tokenize_text('Слова придумываются на лету.')
        for guess in ('летать', 'полёт'):
            self.assertTrue(matching_lemmas(tokens, guess), guess)
        for guess in ('лето', 'летний'):
            self.assertFalse(matching_lemmas(tokens, guess), guess)

    def test_leta_forms_are_not_god(self):
        # Complaint #426: «лета» opened for «год» through pymorphy's plural
        # лета of год. Only bare «лет» stays год; the other лет- forms are лето.
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        phrases = (
            'Она ждала его все лета.', 'Человек в летах.', 'По летам он уже старик.',
            'С летами приходит мудрость.',
        )
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                for guess in ('год', 'годы', 'полёт', 'летать'):
                    self.assertFalse(matching_lemmas(tokens, guess), guess)
                self.assertTrue(matching_lemmas(tokens, 'лето'))
        for surface in ('лета', 'летам', 'летами', 'летах'):
            self.assertFalse(MATCHER.relation(ANALYZER.guess(surface), ANALYZER.target('год')), surface)
            self.assertFalse(MATCHER.relation(ANALYZER.guess('год'), ANALYZER.target(surface)), surface)
        self.assertTrue(matching_lemmas(tokenize_text('Прошло сто лет.'), 'год'))

    def test_drugom_reads_drugoi_only_under_a_prepositional_preposition(self):
        # Complaint #385: «другом» kept both друг and другой, so «друзьям»
        # opened «в другом месте» and «другие» opened «с другом».
        other = (
            'В другом городе.', 'в каком-то другом месте', 'в том или другом виде',
            'на совершенно другом уровне', 'Речь шла о другом.', 'в Москве и другом городе',
        )
        friend = (
            'Он был его лучшим другом.', 'Они говорили друг с другом.',
            'со своим другом Петром', 'был другом юности поэта', 'стал другом семьи',
        )
        for phrase in other:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                for guess in ('друзьям', 'друг', 'дружба'):
                    self.assertFalse(matching_lemmas(tokens, guess), guess)
                for guess in ('другие', 'другой'):
                    self.assertTrue(matching_lemmas(tokens, guess), guess)
        for phrase in friend:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                for guess in ('друзьям', 'друг'):
                    self.assertTrue(matching_lemmas(tokens, guess), guess)
                for guess in ('другие', 'другой'):
                    self.assertFalse(matching_lemmas(tokens, guess), guess)

    def test_existential_est_uses_case_and_does_not_capture_eating_infinitive(self):
        existential = (
            'В каждой команде есть вратарь.',
            'В каждой команде есть хороший вратарь.',
            'И есть хороший вратарь.',
            'Любимая еда есть на столе.',
            'Еда, и есть на столе.',
            'Есть сведения, что мухоморы ели сырыми.',
            'Опыты были. Есть данные о действии.',
        )
        eating = (
            'Пора есть суп.',
            'Кашу есть ложкой.',
            'Кашу есть с молоком.',
            'Есть мухоморы опасно.',
        )
        for phrase in existential:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                target = next(t for t in tokens if (t.get('surface') or '').lower() == 'есть')
                self.assertEqual(target['lemma'], 'быть')
                self.assertNotIn('есть', matching_lemmas(tokens, 'еда'))
        # A copular «есть» must not drag the eating «ели» along with «был».
        tokens = tokenize_text('Есть сведения, что мухоморы ели сырыми, то есть без варки.')
        ate = next(t for t in tokens if t.get('surface') == 'ели')
        self.assertEqual(ate['lemma'], 'есть')
        self.assertNotIn('есть', matching_lemmas(tokens, 'был'))
        self.assertIn('быть', matching_lemmas(tokens, 'был'))
        self.assertIn('есть', matching_lemmas(tokens, 'поел'))
        for phrase in eating:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                target = next(t for t in tokens if (t.get('surface') or '').lower() == 'есть')
                self.assertEqual(target['lemma'], 'есть')
                self.assertNotIn('есть', matching_lemmas(tokens, 'еда'))
                self.assertIn('есть', matching_lemmas(tokens, 'поесть'))

    @override_settings(CENSORLY_OPEN_PRONOUNS=True)
    def test_komu_pronoun_is_not_reclassified_across_other_words_or_boundaries(self):
        from games.puzzles.censorly.article.redact import build_public_view

        for phrase in (
            'Он знает, кому доверять.', 'К кому обратиться?', 'По кому скучают?',
            'В доме кому мешали?', 'Глубокую? Кому она нужна?',
            'Глубокую\nкому передать?', 'В\nкому',
            'Книгу, знакомую кому угодно.',
            'Он попал в знакомую кому-то историю.',
            'Он попал в знакомую кому угодно историю.',
        ):
            with self.subTest(phrase=phrase):
                payload = build_puzzle_payload(wiki_title='Вопрос', body_text=phrase)
                target = next(t for t in payload['body_tokens'] if fold(t['surface']) == 'кому')
                view = build_public_view(payload)
                public = next(t for t in view['body_tokens'] if t['id'] == target['id'])
                self.assertTrue(public['revealed'])
                self.assertNotIn('кто', matching_lemmas(payload['body_tokens'], 'кома'))

    def test_article_candidate_tools_use_current_article_index_api(self):
        from games.puzzles.censorly.offline.tools.candidates.article_candidates import find_open_pairs
        from games.puzzles.censorly.offline.tools.candidates.near_miss_candidates import find_near_misses
        from games.puzzles.censorly.text.tokenize import build_puzzle_payload

        payload = build_puzzle_payload(
            wiki_title='Вода',
            body_text='Вода была холодной, водный поток быстро исчез.',
        )
        pairs, surface_count, _stats = find_open_pairs(
            payload, include_open=True, root_only=False,
        )
        near_misses, near_surface_count, _lemma_count = find_near_misses(payload)

        self.assertGreater(surface_count, 0)
        self.assertGreater(near_surface_count, 0)
        self.assertIsInstance(pairs, list)
        self.assertIsInstance(near_misses, list)

    def test_article_candidate_index_keeps_same_surface_readings_distinct(self):
        from games.puzzles.censorly.lexical.context import NEM_GERMAN, NEM_PRONOUN
        from games.puzzles.censorly.lexical.core import fold
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER, ArticleIndex
        from games.puzzles.censorly.offline.tools.candidates.article_candidates import _article_surfaces
        from games.puzzles.censorly.text.tokenize import build_puzzle_payload

        payload = build_puzzle_payload(wiki_title='Контекст', body_text='Нем. О нем.')
        rows, _lemmas = _article_surfaces(payload)
        entries = tuple(sorted(rows))
        targets = ArticleIndex(entries, include_pronouns=True)
        by_entry = {
            entry: pack for entry, pack in zip(entries, targets.words)
        }
        guess = ANALYZER.guess('нем', include_pronouns=True)

        self.assertIn((fold('нем'), NEM_GERMAN.marker), entries)
        self.assertIn((fold('нем'), NEM_PRONOUN.marker), entries)
        self.assertEqual(
            MATCHER.relation(guess, by_entry[(fold('нем'), NEM_GERMAN.marker)]),
            'exact',
        )
        self.assertEqual(
            MATCHER.relation(guess, by_entry[(fold('нем'), NEM_PRONOUN.marker)]),
            '',
        )

    def test_social_family_opens_prefixed_words_and_hyphen_part(self):
        # Complaint 369 follow-up: социальность, асоциальный and «Социал-» had no root.
        # «Социал-» keeps pymorphy's stored lemma социала; the reading maps it to социал.
        tokens = tokenize_text('Социал-демократы, асоциальный тип и социальность.')
        for guess in ('социализм', 'социальный'):
            with self.subTest(guess=guess):
                opened = matching_lemmas(tokens, guess)
                self.assertTrue({'социала', 'асоциальный', 'социальность'} <= opened, opened)
        self.assertEqual(matching_lemmas(tokens, 'демократ'), {'демократ'})
        self.assertEqual(matching_lemmas(tokens, 'общество'), set())

    def test_alchemy_opens_alchemist(self):
        # Complaint 228 (Нострадамус): алхимия had no root (Tikhonov: ал+хими).
        tokens = tokenize_text('Алхимик изучал алхимию и алхимические трактаты.')
        self.assertEqual(
            matching_lemmas(tokens, 'алхимия'), {'алхимик', 'алхимия', 'алхимический'},
        )
        self.assertEqual(matching_lemmas(tokens, 'химия'), set())

    def test_flower_plural_beside_plant_parts_does_not_open_colour(self):
        # Complaint 367 (Мухомор красный): «цветок» opened «цвета» through
        # «без листьев, цветов и плодов» stored under the lemma цвет.
        from games.puzzles.censorly.lexical.match import matching_lemmas

        tokens = tokenize_text('Шляпка красного цвета, без листьев, цветов и плодов.')
        flower = next(t for t in tokens if t.get('surface') == 'цветов')
        self.assertEqual(flower['lemma'], 'цветок')
        self.assertEqual(matching_lemmas(tokens, 'цветок'), {'цветок'})
        self.assertEqual(matching_lemmas(tokens, 'цвет'), {'цвет'})

        colours = tokenize_text('Грибы бывают разных цветов.')
        self.assertEqual(next(t for t in colours if t.get('surface') == 'цветов')['lemma'], 'цвет')

    def test_flower_guess_does_not_open_colour_through_an_oblique_plural(self):
        # Complaint 417 (Русалка): «цветок» opened «цвет волос» through
        # «венков из цветов, осоки и древесных ветвей» stored under цвет.
        from games.puzzles.censorly.lexical.match import matching_lemmas

        flowers = (
            'Любовь к плетению венков из цветов, осоки и древесных ветвей.',
            'Девушки украшали его венками, полевыми цветами, фруктами.',
            'Кролик роняет букет цветов.',
            'Обвивали гирляндами из цветов.',
            'Это дерево цветёт ярко-розовыми цветами.',
        )
        for phrase in flowers[:4]:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase + ' Цвет волос русый.')
                flower = next(t for t in tokens if (t.get('surface') or '').startswith('цвет'))
                self.assertEqual(flower['lemma'], 'цветок')
                self.assertEqual(matching_lemmas(tokens, 'цветок'), {'цветок'})
                self.assertEqual(matching_lemmas(tokens, 'цвет'), {'цвет'})
        # Without a flower context the plural stays the colour, and a flower
        # guess no longer reaches it or the other colour words.
        for phrase in (flowers[4], 'Флаг красного и белого цветов.', 'Раскрашены разными цветами.'):
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase + ' Цвет волос русый.')
                self.assertFalse(matching_lemmas(tokens, 'цветок') & {'цвет', 'цвета'})
                self.assertIn('цвет', matching_lemmas(tokens, 'цвет'))

    def test_ships_plural_suda_does_not_open_for_court(self):
        # Complaint 453 (Брежнев): «суд» opened «некоторые суда в дороге
        # подрывались на минах», stored under pymorphy's first lemma суд.
        ships = (
            'Некоторые суда в дороге подрывались на минах.',
            'Грузы перегружались на речные суда.',
            'Испанцы атаковали торговые суда. Суда оснащались бушпритом.',
            'Бывают: • суда на подводных крыльях.',
            'Трубоукладчики и трубозаглубительные суда.',
        )
        for phrase in ships:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase + ' Решение суда отменено.')
                readings = [t['lemma'] for t in tokens if fold(t.get('surface') or '') == 'суда']
                self.assertEqual(readings[:-1], ['судно'] * (len(readings) - 1))
                self.assertEqual(readings[-1], 'суд')
                self.assertEqual(matching_lemmas(tokens, 'судно'), {'судно'})
                self.assertEqual(matching_lemmas(tokens, 'суд'), {'суд'})

        # The genitive singular keeps the court: after a head noun, a singular
        # or genitive plural modifier, a numeral or a dash.
        courts = (
            'Председатель Верховного суда.',
            'Два апелляционных суда.',
            'Казнён без суда и следствия.',
            'Решение государственного органа — суда.',
            'Созыв Большого собора — суда над Никоном.',
            'Его суда не было.',
        )
        for phrase in courts:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                court = next(t for t in tokens if fold(t.get('surface') or '') == 'суда')
                self.assertEqual(court['lemma'], 'суд')

    def test_ships_oblique_plural_by_the_word_before(self):
        # Jev audit «Парус» (2026-12-17): «на парусных судах» kept pymorphy's
        # суд, so судья and осуждать opened the ships.
        ships = (
            'Используется на парусных судах.',
            'Призмы ставили на судах.',
            'Пролёт воздушных судов противника.',
            'Проход судов был возможен.',
            'Порт принимает океанским судам.',
        )
        for phrase in ships:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                self.assertEqual(matching_lemmas(tokens, 'судно'), {'судно'})
                self.assertEqual(matching_lemmas(tokens, 'судья'), set())
        courts = (
            'Решения апелляционных судов обязательны.',
            'Союз исламских судов.',
            'Конфликты с федеральными судами.',
        )
        for phrase in courts:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                self.assertEqual(matching_lemmas(tokens, 'судья'), {'суд'})
                if 'судов' in phrase:  # «судами, судах» keep both readings: pymorphy's суд is no evidence
                    self.assertEqual(matching_lemmas(tokens, 'судно'), set())

    def test_jev_audit_parus_donald_duck(self):
        # Jev audits of «Парус» and «Дональд Дак» (2026-12-16, 17).
        closed = (
            ('им', 'именуются'), ('им', 'именуемая'),
            ('приходский', 'идут'), ('приходская', 'ходить'),
            ('выступление', 'ступни'), ('наступление', 'ступни'), ('приступ', 'ступни'),
            ('длиться', 'продольной'), ('длительность', 'длинный'), ('брать', 'убираемые'),
            ('подобрать', 'убираемые'), ('беженец', 'набегающий'), ('сбежать', 'набегающий'),
            ('вина', 'обвинения'), ('повинность', 'обвинения'),
            ('вина', 'повинность'), ('повинный', 'повинность'),
        )
        for guess, target in closed:
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        kept = (
            ('имя', 'именуются'), ('именины', 'именоваться'), ('прихожанин', 'приходская'),
            ('прихожанин', 'приход'), ('приходить', 'приход'), ('ступня', 'ступни'),
            ('ступать', 'наступить'), ('выступление', 'выступать'),
            ('продлить', 'длительный'), ('длина', 'продольный'), ('уборка', 'убирать'),
            ('беженец', 'бегство'), ('бег', 'набегать'), ('обвинять', 'обвинитель'),
            ('виновный', 'невинный'),
        )
        for guess, target in kept:
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))

    def test_jev_audit_sakhar_sappho_lemmas_and_readings(self):
        # Jev audits of «Сахар» and «Сапфо» (2026-12-13). The stored lemma
        # decides which tokens open together, so pymorphy's first parse must
        # not be a reading rejected_readings.tsv rules out.
        stored = (
            ('В том числе род Сапфо бежал.', 'род', 'род'),
            ('Известь вытесняет основания в осадок.', 'осадок', 'осадок'),
            ('Кости родителя выпили мои слёзы.', 'выпили', 'выпить'),
            ('Тёрки повели за собой развитие.', 'повели', 'повести'),
            ('Любовь к персонажам обоих полов.', 'полов', 'пол'),
            ('Биографические данные скудны.', 'данные', 'данные'),
            ('Мы нашли клад.', 'нашли', 'найти'),
            ('На Коромандельском берегу растут пальмы.', 'берегу', 'берег'),
            ('Лодка причалила к берегу.', 'берегу', 'берег'),
            ('На его берегу стоял дом.', 'берегу', 'берег'),
            ('Я берегу силы.', 'берегу', 'беречь'),
            ('Дитя у меня есть родное.', 'есть', 'быть'),
            ('У него есть брат.', 'есть', 'быть'),
            ('Я хочу есть.', 'есть', 'есть'),
        )
        for phrase, surface, lemma in stored:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                token = next(t for t in tokens if fold(t.get('surface') or '') == surface)
                self.assertEqual(token['lemma'], lemma)

        # A guess for a second reading of the form no longer opens the
        # stored lemma: лить → «солью» (salt), весть → «известью», беречь →
        # «на берегу», and the shore no longer opens «я берегу».
        tokens = tokenize_text(
            'Караваны со сладкой солью. Соль добывают. Сок очищают известью. Известь гасят. '
            'Мину поставили. Мина взорвалась. На берегу реки. Берег высокий. Я берегу силы.'
        )
        self.assertNotIn('соль', matching_lemmas(tokens, 'лить'))
        self.assertNotIn('известь', matching_lemmas(tokens, 'весть'))
        self.assertNotIn('мина', matching_lemmas(tokens, 'миновать'))
        self.assertNotIn('берег', matching_lemmas(tokens, 'беречь'))
        self.assertNotIn('беречь', matching_lemmas(tokens, 'берег'))
        self.assertEqual(matching_lemmas(tokens, 'соль'), {'соль'})
        self.assertIn('берег', matching_lemmas(tokens, 'берег'))
        self.assertIn('беречь', matching_lemmas(tokens, 'сберечь'))

    def test_jev_audit_sakhar_sappho_senses_and_roots(self):
        closed = (
            ('рвение', 'обрывок'), ('пробел', 'белый'), ('пробел', 'беловик'),
            ('заработок', 'обработка'), ('заработная', 'перерабатывающий'),
            ('заработать', 'обработка'),
            ('полагать', 'разложения'), ('залежь', 'разложить'), ('убежище', 'бежать'),
            ('культура', 'культивирование'), ('корректный', 'корректор'),
        )
        for guess, target in closed:
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        kept = (
            ('пробел', 'пробельный'), ('белый', 'пробеливать'), ('заработок', 'зарабатывать'),
            ('заработать', 'заработок'), ('полагать', 'предполагать'), ('залежь', 'залежный'),
            ('убежище', 'прибежище'), ('процитировать', 'цитирует'), ('цитата', 'цитировать'),
            ('культивировать', 'культивирование'), ('процеживать', 'процеживание'),
            ('позиция', 'позиционируется'), ('музыка', 'музицирования'), ('руководить', 'руководимый'),
            ('элегантный', 'элегантности'), ('виртуозный', 'виртуозность'), ('сорго', 'сорговая'),
            ('рафинад', 'рафинированного'), ('экстракт', 'экстрагируют'), ('корректировать', 'корректоров'),
        )
        for guess, target in kept:
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))

    def test_complaint_sense_splits_dec_2026(self):
        # Complaints 459, 465, 467, 472 (Кукла, Онежское озеро): words of one
        # dictionary family whose modern meanings parted.
        closed = (
            ('одеяло', 'одежды'), ('одежда', 'одеяло'), ('вдеть', 'надеть'),
            ('воздеть', 'одеть'), ('спать', 'Успенская'), ('уснуть', 'успение'),
            ('украшения', 'Прекрасная'), ('красота', 'украшение'), ('скрасить', 'красивый'),
            ('развлекательный', 'отвлекать'), ('привлечь', 'извлечение'),
            ('отвлечь', 'отвлечённость'), ('увлечение', 'развлечение'),
        )
        for guess, target in closed:
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        kept = (
            ('одежда', 'надеть'), ('раздеться', 'одеваться'), ('пододеяльник', 'одеяло'),
            ('вдеть', 'продевать'), ('спать', 'уснуть'), ('успение', 'Успенский'),
            ('усопший', 'усыпальница'), ('красота', 'прекрасный'), ('украсить', 'украшение'),
            ('приукрасить', 'украшать'), ('развлечение', 'развлекательный'),
            ('отвлекать', 'отвлечение'), ('привлечь', 'увлекательный'), ('извлечь', 'извлекать'),
        )
        for guess, target in kept:
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))

    def test_complaints_476_to_479(self):
        # «Сахар» and «Сапфо», 2026-12-13.
        tokens = tokenize_text(
            'Сахарный диабет 2 типа. Против знати выступил поэт. '
            'Трое лириков пели. Лирика жива.'
        )
        # 476: «типа» stored as тип; the particle citation hid the noun.
        self.assertIn('тип', matching_lemmas(tokens, 'Тип'))
        # 477: «знати» is only the nobility noun, not the verb знать.
        self.assertNotIn('знать²', matching_lemmas(tokens, 'узнавать'))
        self.assertIn('знать²', matching_lemmas(tokens, 'знать'))
        self.assertIn('знать²', matching_lemmas(tokens, 'знатный'))
        # 478: lowercase «троя» is Troy, not a gerund of троить.
        self.assertNotIn('трое', matching_lemmas(tokens, 'троя'))
        # 479: the lyre family.
        self.assertIn('лирик', matching_lemmas(tokens, 'лирика'))
        self.assertTrue(opens('лирик', 'лирический'))
        self.assertTrue(opens('Троя', 'троянский'))

    def test_arachnids_and_dak(self):
        tokens = tokenize_text('Класс паукообразных шире пауков. Дак пришёл.')
        for guess in ('паук', 'паукообразные'):
            with self.subTest(guess=guess):
                self.assertEqual(
                    matching_lemmas(tokens, guess) & {'паук', 'паукообразный'},
                    {'паук', 'паукообразный'},
                )
        self.assertEqual(matching_lemmas(tokens, 'образ'), set())
        # «дак» is a word or a name in articles, not the colloquial «так».
        self.assertFalse(initially_open('дак'))
        dak = next(t for t in tokens if t.get('surface') == 'Дак')
        self.assertFalse(content_token_open_at_start(dak))

    def test_taxa_open_with_their_animal(self):
        both_ways = (
            ('рак', 'ракообразные'), ('кит', 'китообразных'), ('паук', 'паукообразные'),
            ('курица', 'курообразные'), ('гусь', 'гусеобразных'), ('воробей', 'воробьинообразные'),
            ('окунь', 'окунеобразные'), ('собака', 'собакообразные'), ('кошка', 'кошкообразных'),
            ('человек', 'человекообразные'), ('ржанка', 'ржанкообразные'), ('мох', 'мохообразные'),
            ('папоротник', 'папоротниковидные'), ('акула', 'акулообразные'), ('пингвин', 'пингвинообразные'),
        )
        for animal, taxon in both_ways:
            with self.subTest(animal=animal, taxon=taxon):
                self.assertTrue(opens(animal, taxon))
                self.assertTrue(opens(taxon, animal))
        closed = (
            ('образ', 'ракообразные'), ('газ', 'газообразный'), ('разный', 'разнообразный'),
            ('голубой', 'голубеобразные'), ('курить', 'курообразные'), ('угревой', 'угреобразные'),
            ('рожь', 'ржанкообразные'),
        )
        for guess, target in closed:
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))

    def test_znat_noun_and_verb_are_separate_lemmas(self):
        # homonym_lemmas.tsv: the collective noun знать is stored as знать².
        tokens = tokenize_text('Против знати выступил поэт. Знатью гордились. Знатного рода. Я знаю.')
        stored = {t['surface']: t['lemma'] for t in tokens if t.get('kind') == 'content'}
        self.assertEqual(stored['знати'], 'знать²')
        self.assertEqual(stored['Знатью'], 'знать²')
        self.assertEqual(stored['знаю'], 'знать')
        self.assertEqual(matching_lemmas(tokens, 'знаю'), {'знать'})
        self.assertEqual(matching_lemmas(tokens, 'узнавать'), {'знать'})
        self.assertEqual(matching_lemmas(tokens, 'знатный'), {'знать²', 'знатный'})
        self.assertEqual(matching_lemmas(tokens, 'знать'), {'знать', 'знать²', 'знатный'})
        tokens = tokenize_text('Он хотел знать правду.')
        self.assertEqual(matching_lemmas(tokens, 'знатный'), set())

    def test_carry_family_split_into_modern_senses(self):
        # Complaint 461 (Брежнев): носитель opened «Понеся». The carry sense
        # held contributing, exalting, enduring, gestation, a tray and a
        # footnote; polysemous verbs keep each of their meanings.
        closed = (
            ('носитель', 'Понеся'), ('нести', 'внести'), ('нести', 'невыносимый'),
            ('поднос', 'поднести'), ('сноска', 'снести'), ('нести', 'превозносить'),
            ('принести', 'подношение'), ('нанести', 'нанос'), ('разнос', 'носить'),
            ('различный', 'безразличный'), ('сличить', 'различить'),
        )
        for guess, target in closed:
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        kept = (
            ('нести', 'принести'), ('нести', 'вынести'), ('носить', 'унести'),
            ('невыносимый', 'вынести'), ('выносливый', 'переносимость'),
            ('внести', 'взнос'), ('носитель', 'переносчик'), ('преподнести', 'подношение'),
            ('снос', 'снести'), ('несушка', 'снести'), ('вознесение', 'превозносить'),
            ('донос', 'донести'), ('износ', 'носить'), ('отличие', 'различие'),
        )
        for guess, target in kept:
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))

    def test_to_est_is_an_open_conjunction(self):
        # Complaint 387 (Сметана): «то есть разделяют» read as быть, so
        # «бывает» opened it. Elsewhere «есть» keeps its readings.
        tokens = tokenize_text('Молоко сепарируют, то есть разделяют на сливки.')
        est = next(t for t in tokens if t.get('surface') == 'есть')
        self.assertEqual(est['kind'], 'stop')
        self.assertFalse(matching_lemmas(tokens, 'бывает'))
        tokens = tokenize_text('Есть мнение, что это так.')
        self.assertEqual(matching_lemmas(tokens, 'бывает'), {'быть'})

    def test_case_ending_after_a_number_is_open(self):
        # Complaint 469 (Microsoft): «9-е место» kept «е» as a hidden word
        # read as есть. Endings written after a number are open.
        tokens = tokenize_text('Заняла 9-е место, 20-й год, XX-го века, в 1990-х, к 2-му.')
        for suffix in ('е', 'й', 'го', 'х', 'му'):
            with self.subTest(suffix=suffix):
                tok = next(t for t in tokens if t.get('surface') == suffix)
                self.assertEqual(tok['kind'], 'stop')
        self.assertFalse(matching_lemmas(tokens, 'есть'))
        # A letter after a hyphen that is not a case ending stays a letter.
        tokens = tokenize_text('Самолёт А-76 и план Б.')
        self.assertEqual(next(t for t in tokens if t.get('surface') == 'А')['kind'], 'content')

    def test_plastic_material_apart_from_plasticity(self):
        # Complaint 460 (Кукла): пластик opened «пластических».
        self.assertFalse(opens('пластик', 'пластических'))
        self.assertFalse(opens('пластиковый', 'пластика'))
        self.assertTrue(opens('пластик', 'пластиковый'))
        self.assertTrue(opens('пластика', 'пластический'))
        self.assertTrue(opens('пластичность', 'пластичный'))

    def test_usa_opens_states(self):
        # Complaint 475 (Сахар): США is the Соединённые Штаты.
        self.assertTrue(opens('США', 'Штаты'))
        self.assertTrue(opens('штат', 'США'))
        self.assertTrue(opens('США', 'Америка'))
        self.assertTrue(opens('американский', 'США'))

    def test_complaints_501_to_504(self):
        # 504 (Бритва Оккама): Платон did not open «платоновский».
        self.assertTrue(opens('Платон', 'платоновский'))
        self.assertTrue(opens('платоновский', 'Платона'))
        self.assertTrue(opens('Платоша', 'Платон'))
        self.assertFalse(opens('Платон', 'платонический'))
        # 503 (Кошмар на высоте 20 тысяч футов): выступать opened «приступа».
        for guess in ('выступал', 'наступление', 'приступить', 'ступень'):
            with self.subTest(guess=guess):
                self.assertFalse(opens(guess, 'приступа'))
        self.assertTrue(opens('приступ', 'неприступный'))
        self.assertTrue(opens('приступать', 'вступать'))
        # 502 (Дональд Дак): удалось opened «неудачником». Since 2026-12-20
        # удаться (to manage to) is its own sense, apart from удача (luck).
        self.assertFalse(opens('удалось', 'неудачником'))
        self.assertFalse(opens('удача', 'удалось'))
        self.assertTrue(opens('удача', 'неудачником'))
        self.assertTrue(opens('удаваться', 'удалось'))
        self.assertTrue(opens('удалось', 'неудавшийся'))
        # 501 (Дональд Дак): Новости did not open «Новостное».
        self.assertTrue(opens('Новости', 'Новостное'))
        self.assertTrue(opens('новость', 'новый'))

    def test_complaints_491_to_508(self):
        # 491 (Пауки): pymorphy reads паучиха as a masculine «паучих» without a root.
        self.assertTrue(opens('пауки', 'паучихи'))
        self.assertTrue(opens('паучиха', 'пауки'))
        # 505 (Мем): буква opened «буквальную».
        self.assertFalse(opens('буква', 'буквальную'))
        self.assertTrue(opens('буквально', 'буквальность'))
        self.assertTrue(opens('буква', 'букварь'))
        # 506 (Омар Хайям): дневник opened «дней».
        self.assertFalse(opens('дневник', 'дней'))
        self.assertFalse(opens('день', 'дневник'))
        self.assertTrue(opens('дневник', 'дневниковые'))
        self.assertTrue(opens('день', 'дневной'))
        # 508 (Дональд Дак): война did not open «Послевоенная».
        self.assertTrue(opens('война', 'Послевоенная'))
        self.assertTrue(opens('военный', 'антивоенный'))
        self.assertFalse(opens('война', 'военно-морской'))

    def test_complaints_413_428_430(self):
        # 428, 430 (Русалка): оберег (an amulet) opened «берегу».
        self.assertFalse(opens('оберег', 'берегу'))
        self.assertFalse(opens('оберег', 'беречь'))
        self.assertTrue(opens('беречь', 'оберегать'))
        # 413 (Онежское озеро): «Беломоро-» is the common variant of «Беломорско-».
        tokens = tokenize_text('Беломорско-Балтийский канал соединяет моря.')
        self.assertEqual(matching_lemmas(tokens, 'беломоро'), {'беломорско'})
        self.assertEqual(matching_lemmas(tokens, 'беломорский'), {'беломорско'})

    def test_evening_report_asks_suda_and_letu(self):
        # 373, 407: the local rules for «суда» and «лету» can miss, so Jev rechecks them.
        from games.puzzles.censorly.article.homonyms import options_for

        for surface, lemma, ids in (
            ('суда', 'судно', {'судно', 'суд'}),
            ('суда', 'суд', {'судно', 'суд'}),
            ('лету', 'лето', {'лето', 'лет'}),
            ('лету', 'лет', {'лето', 'лет'}),
        ):
            with self.subTest(surface=surface, lemma=lemma):
                self.assertEqual({item['id'] for item in options_for(surface, lemma)}, ids)

    def test_audit_omar_khayyam_and_arithmetic_progression(self):
        # Audit 2026-12-20 (Омар Хайям): бич is a scourge, not бить.
        for guess in ('бить', 'обить', 'бивень', 'сбой', 'забить'):
            with self.subTest(guess=guess):
                self.assertFalse(opens(guess, 'бичом'))
        self.assertTrue(opens('бич', 'бичевать'))
        self.assertTrue(opens('бить', 'избивать'))
        # Кущи (a bower) took куст's root only by spelling.
        self.assertFalse(opens('куст', 'кущах'))
        self.assertFalse(opens('кустарник', 'кущах'))
        self.assertTrue(opens('кущи', 'кущах'))
        self.assertTrue(opens('куст', 'кустарник'))
        # The calendar «Малеки» is not малёк.
        tokens = tokenize_text('Календарь стали называть «Джалали» или «Малеки».')
        self.assertFalse(matching_lemmas(tokens, 'маленький'))
        self.assertFalse(matching_lemmas(tokens, 'малёк'))
        self.assertTrue(opens('малёк', 'мальки'))
        # Balkh: pymorphy read «Балхе» as балха.
        tokens = tokenize_text('Он родился в Балхе, а умер под Балхом.')
        self.assertTrue(matching_lemmas(tokens, 'Балх'))
        # Rootless words of the two articles.
        self.assertTrue(opens('сельджук', 'сельджукского'))
        self.assertTrue(opens('сельджуки', 'сельджукидов'))
        self.assertTrue(opens('Нишапур', 'Нишапури'))
        self.assertTrue(opens('тетраэдр', 'тетраэдральные'))

    def test_complaints_509_to_519_and_audit_burj_khalifa(self):
        # Audit 2026-12-21 (Бурдж-Халифа): обои, бивень, сбой opened «побив».
        for guess in ('обои', 'бивень', 'сбой', 'бойкий', 'сбитень'):
            with self.subTest(guess=guess):
                self.assertFalse(opens(guess, 'побив'))
        self.assertTrue(opens('бить', 'побив'))
        self.assertTrue(opens('сбой', 'бесперебойный'))
        self.assertTrue(opens('обои', 'обойщик'))
        # Rootless words of the same audit: Дубай did not open «Дубайская».
        self.assertTrue(opens('Дубай', 'дубайская'))
        self.assertTrue(opens('дубайский', 'Дубае'))
        self.assertTrue(opens('аромат', 'ароматизируется'))
        self.assertTrue(opens('конфискация', 'конфискованы'))
        # 509 (Парус): Термин did not open «терминология».
        self.assertTrue(opens('Термин', 'терминология'))
        # 511, 513 (Омар Хайям): the calendars.
        self.assertTrue(opens('Юлий', 'юлианский'))
        self.assertTrue(opens('юлиан', 'юлианский'))
        self.assertTrue(opens('Григорий', 'григорианский'))
        # 514 (Омар Хайям): Рим, римский did not open «древнеримский».
        self.assertTrue(opens('римский', 'древнеримский'))
        self.assertTrue(opens('Рим', 'древнеримский'))
        self.assertFalse(opens('древнеримский', 'римский'))
        # 518 (Дональд Дак): является did not open «появления».
        self.assertTrue(opens('является', 'появления'))
        self.assertTrue(opens('появиться', 'появления'))
        # 519 (SPQR): новый did not open capitalized «Новое».
        self.assertTrue(opens('новый', 'Новое'))
        # 516, 517 (Дональд Дак) already behave.
        tokens = tokenize_text('Дональд Дак — белая утка. Послевоенная Америка.')
        self.assertFalse(matching_lemmas(tokens, 'ткань'))
        self.assertEqual(matching_lemmas(tokens, 'война'), {'послевоенный'})

    def test_complaints_521_522_and_audit_borscht(self):
        # Audit 2026-12-22 (Борщ): heating opened «гренками».
        for guess in ('нагрев', 'обогрев', 'согреть'):
            with self.subTest(guess=guess):
                self.assertFalse(opens(guess, 'гренками'))
        self.assertTrue(opens('гренок', 'гренками'))
        self.assertTrue(opens('греть', 'нагрев'))
        # A folk belief is not reliability.
        self.assertFalse(opens('достоверный', 'поверий'))
        self.assertFalse(opens('верность', 'поверий'))
        self.assertTrue(opens('суеверие', 'поверье'))
        # Rootless words of the article; тестяные is only a predicted parse.
        for guess, target in (
            ('тесто', 'тестяные'), ('томат', 'томатной'), ('винегрет', 'винегретный'),
            ('копченый', 'копченостей'), ('пельмешек', 'пельменей'), ('бурак', 'буряк'),
            ('ашкеназ', 'ашкеназов'), ('ашкенази', 'ашкеназскую'), ('идиш', 'идишский'),
            ('пассеровать', 'пассеруются'), ('Тернополь', 'тернопольской'), ('борщ', 'борш'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        # 521 (Кремация): Язычник did not open «язычества»; язык stays apart.
        self.assertTrue(opens('Язычник', 'язычества'))
        self.assertFalse(opens('язык', 'язычника'))
        # 522 (Симулякр): Мандела did not open «Манделы».
        tokens = tokenize_text('Эффект Манделы назван по имени Нельсона Манделы.')
        self.assertTrue(matching_lemmas(tokens, 'Мандела'))

    def test_complaints_524_530_and_audit_sagittarius(self):
        # 524 (Армстронг, Нил): жена did not open «женат»; женщина stays apart.
        self.assertTrue(opens('жена', 'женат'))
        self.assertTrue(opens('жениться', 'женатый'))
        self.assertTrue(opens('жена', 'жениться'))
        self.assertFalse(opens('женщина', 'женатый'))
        self.assertFalse(opens('жена', 'жених'))
        # 530 (Стрелец): зодиак did not open «зодиакальное».
        self.assertTrue(opens('зодиак', 'зодиакальное'))
        # Audit 2026-12-23 (Стрелец): taking opened «Изборнике», shelter opened «крышка».
        for guess in ('брать', 'забрать', 'перебор'):
            with self.subTest(guess=guess):
                self.assertFalse(opens(guess, 'изборнике'))
        self.assertTrue(opens('избранное', 'изборнике'))
        self.assertTrue(opens('избрать', 'изборнике'))
        self.assertFalse(opens('кров', 'крышка'))
        self.assertTrue(opens('крыть', 'крышка'))
        self.assertTrue(opens('накрыть', 'крышкой'))
        self.assertTrue(opens('кров', 'крыша'))
        # Rootless words of the article.
        self.assertTrue(opens('компиляция', 'компилятивный'))
        self.assertTrue(opens('компиляционный', 'компилятивный'))
        self.assertTrue(opens('диапазон', 'радиодиапазоне'))
        tokens = tokenize_text('Созвездие связывают с кентавром Кротосом.')
        self.assertTrue(matching_lemmas(tokens, 'Кротос'))

    def test_surname_or_town_citation_keeps_the_common_plural(self):
        # Audit 2026-12-23 (Стрелец): атласов is the surname Атласов and the
        # plural of атлас; only the surname was read, so «атласах» stayed closed.
        tokens = tokenize_text('Созвездие изображалось во всех небесных атласах. Мы сидели на коврах.')
        self.assertEqual(matching_lemmas(tokens, 'атласов'), {'атлас'})
        self.assertEqual(matching_lemmas(tokens, 'Атласов'), {'атлас'})
        self.assertEqual(matching_lemmas(tokens, 'ковров'), {'ковер'})
        self.assertTrue(opens('атласов', 'Атласова'))
        self.assertTrue(opens('ковров', 'Коврове'))
        self.assertTrue(opens('соколов', 'соколах'))
        # Another name does not join (Иванов is not Иван), nor a rare reading:
        # белов is also the plural of the unit бел.
        self.assertFalse(opens('Иванов', 'Ивана'))
        self.assertFalse(opens('белов', 'белый'))

    def test_predicted_short_form_of_a_dictionary_adjective(self):
        # Audit 2026-12-23 (Стрелец): «трехдольна» had only a predicted parse.
        self.assertTrue(opens('трехдольна', 'трехдольная'))
        self.assertTrue(opens('трехдольный', 'трехдольна'))
        # A typo cut into a guessed prefix and a short dictionary word is not one.
        from games.puzzles.censorly.lexical.sources.morphology import MORPHOLOGY
        self.assertEqual(MORPHOLOGY.readings('запрщал'), ())
        self.assertEqual(MORPHOLOGY.readings('ньюман'), ())

    def test_pre_reform_spelling_reads_as_today(self):
        # Audit 2026-12-23 (Стрелец): «Святославъ» did not open «Святослава».
        self.assertEqual(fold('Святославъ'), 'святослав')
        self.assertEqual(fold('Стрѣлецъ'), 'стрелец')
        self.assertEqual(fold('міръ'), 'мир')
        self.assertEqual(fold('ъ'), 'ъ')
        self.assertEqual(fold('объём'), 'объем')
        tokens = tokenize_text('в 1073 году в «Изборнике Святослава».')
        self.assertEqual(matching_lemmas(tokens, 'святославъ'), {'святослав'})
        self.assertTrue(opens('міръ', 'мира'))

    def test_audits_willis_gingerbread_tallinn(self):
        # Root pairs whose modern meanings differ.
        for guess, target in (
            ('прокат', 'закат'), ('каток', 'закат'), ('вряд', 'рядом'),
            ('слог', 'прилагательного'), ('взлом', 'ломоть'), ('поломка', 'ломтик'),
            ('двигатель', 'недвижимости'), ('удалить', 'далеко'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (
            ('ряд', 'рядом'), ('ломать', 'поломка'), ('удаляться', 'далеко'),
            ('удалить', 'удаление'), ('двигать', 'движение'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        # A second reading of one form opened every token of the lemma.
        for text, guess in (
            ('Здесь 16 морских портов, а порт открыт.', 'портной'),
            ('На пряниках ставилось семь букв, буквы были крупные.', 'буквально'),
            ('Он жил рядом с Центральным парком.', 'парить'),
            ('А сядешь есть — и едим пряники.', 'были'),
            ('Торговля шла теперь через Нарву.', 'рвать'),
        ):
            with self.subTest(guess=guess):
                self.assertEqual(matching_lemmas(tokenize_text(text), guess), set())
        # Rootless words of the articles.
        for guess, target in (
            ('деменции', 'деменция'), ('дезинфекция', 'дезинфицируют'),
            ('сквернослов', 'сквернословлю'), ('трагикомический', 'трагикомедии'),
            ('модель', 'фотомодели'), ('Дмитров', 'дмитровских'), ('Ахен', 'ахенские'),
            ('Нолинск', 'нолинский'), ('Таллинн', 'Таллин'), ('Калинин', 'Калининский'),
            ('население', 'народонаселения'), ('тевтон', 'тевтонского'), ('Тарту', 'тартуский'),
            ('брестский', 'Брест'), ('живописный', 'живописности'),
            ('интернировать', 'интернирования'), ('Ладога', 'ладожского'), ('Любек', 'любекское'),
            ('профиль', 'перепрофилированы'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        for text, guess in (
            ('работал охранником на АЭС в Сейлеме.', 'Сейлем'),
            ('с Дэниэлом Уотерсом', 'Дэниэл'),
            ('торговля в Ревеле пришла в упадок; золотой век Ревеля.', 'Ревель'),
        ):
            with self.subTest(guess=guess):
                tokens = tokenize_text(text)
                hidden = {tok['surface'] for tok in tokens if tok.get('kind') == 'content'}
                opened = matching_lemmas(tokens, guess)
                self.assertTrue(opened, hidden)

    def test_complaints_542_549_554_557(self):
        for guess, target in (
            # Complaint 557: a textbook is not a pupil; teaching, pupils,
            # teachers, textbooks and schools are separate senses.
            ('учебника', 'учениками'), ('учебник', 'учитель'), ('учитель', 'ученик'),
            ('учить', 'ученик'), ('учебник', 'училище'),
            # Complaint 549: изображение is depicting, not an image.
            ('образом', 'изображение'), ('образ', 'изображение'), ('изображение', 'образа'),
            ('образ', 'образец'),
            # Complaint 542 rejected: «на долю приходится» is a share, not coming.
            ('приходить', 'приходится'),
            # Comparatives do not reach the superlative or the positive degree.
            ('больше', 'наиболее'), ('маленький', 'менее'), ('большой', 'более'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (
            ('учить', 'обучение'), ('выучить', 'учиться'), ('учеба', 'учиться'),
            ('учебный', 'училище'), ('ученик', 'ученица'), ('учитель', 'учительница'),
            ('учебник', 'учебника'), ('училище', 'учебное'),
            ('изображать', 'изображение'), ('отобразить', 'изображение'),
            ('образ', 'образность'), ('образец', 'образцовый'), ('образовать', 'образующая'),
            # Complaint 554: меньше opens менее, and больше opens более.
            ('меньше', 'менее'), ('менее', 'меньше'), ('больше', 'более'), ('более', 'больше'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))

    def test_audits_viruses_pluto_and_complaints_563_571(self):
        # Root pairs whose modern meanings differ.
        self.assertFalse(opens('падаль', 'падение'))
        self.assertTrue(opens('падаль', 'падали'))
        self.assertTrue(opens('упасть', 'падение'))
        # A second reading of one form opened every token of the lemma.
        for text, guess in (
            ('Белки уложены по спирали вокруг оси.', 'запереть'),
            ('Это говорит о сравнительно давнем обособлении группы.', 'давить'),
            ('Оболочку, образованную из мембраны клетки.', 'образовательный'),
        ):
            with self.subTest(text=text):
                self.assertEqual(matching_lemmas(tokenize_text(text), guess), set())
        self.assertTrue(matching_lemmas(tokenize_text('Уложены по спирали.'), 'спираль'))
        # Complaint #571: «г» after a weight is grams, not the year.
        mandarin = tokenize_text('Плоды небольшие (4—8 см), массой до 140-150 г. Цвет оранжевый.')
        self.assertEqual(matching_lemmas(mandarin, 'год'), set())
        self.assertTrue(matching_lemmas(mandarin, 'грамм'))
        for text in ('В 1968 г. фильм вышел.', 'Масса тела в 1990 г. выросла.', 'Весит 20 г. В 1812 г. была война.'):
            with self.subTest(text=text):
                self.assertTrue(matching_lemmas(tokenize_text(text), 'год'))
        self.assertTrue(matching_lemmas(tokenize_text('Масса 0,5 г.'), 'грамм'))
        # Superscripts pass isdigit() but not int(): this used to crash the page.
        for text in ('Масса 10²⁶ г.', 'Это 10²⁶ г вещества.', 'Всего 2×10²⁶ г.'):
            with self.subTest(text=text):
                self.assertTrue(matching_lemmas(tokenize_text(text), 'грамм'))
                self.assertFalse(matching_lemmas(tokenize_text(text), 'год'))
        # Complaints #566–570 and rootless words of the articles.
        for guess, target in (
            ('Нарушение', 'правонарушителя'), ('нарушитель', 'правонарушение'),
            ('Мандарин', 'мандаринового'), ('итог', 'Итого'),
            ('вироид', 'вироидами'), ('археи', 'архей'), ('реплицировать', 'реплицироваться'),
            ('микроб', 'микробной'), ('углевод', 'углеводные'), ('шип', 'шиповидные'),
            ('палочка', 'палочковидных'), ('самопроизвольность', 'самопроизвольно'),
            ('либрационный', 'либрации'), ('силикат', 'силикатных'),
            ('картировать', 'закартировать'), ('наложить', 'наложилось'),
            ('классификация', 'переклассификации'), ('оксид', 'монооксид'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        self.assertFalse(opens('правонарушитель', 'нарушение'))
        # Complaints #563–565 stay closed: fossils, creatures and «более» are
        # their own senses (reviewed splits).
        for guess, target in (('ископаемое', 'раскопок'), ('существо', 'Существуют'), ('большой', 'более')):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))

    def test_audit_viruses_rerun(self):
        # Second run of «Вирусы» (2027-01-02): capsid compounds and protists.
        text = tokenize_text('Вирион с нуклеокапсидом и суперкапсидом. Капсид вируса. У протистами.')
        self.assertEqual(matching_lemmas(text, 'капсид'), {'капсид', 'нуклеокапсид', 'суперкапсид'})
        self.assertEqual(matching_lemmas(text, 'нуклеокапсид'), {'нуклеокапсид'})
        self.assertEqual(matching_lemmas(text, 'суперкапсид'), {'суперкапсид'})
        for guess in ('протист', 'протистах'):
            with self.subTest(guess=guess):
                self.assertEqual(matching_lemmas(text, guess), {'протист'})
        # Reviewed splits stay closed: complex is not laid, the duck is not the weft.
        for guess, target in (('сложный', 'уложенных'), ('утка', 'тканей'), ('копь', 'накопления')):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))

    def test_audit_diamond_arm(self):
        # Root pairs whose modern meanings differ.
        for guess, target in (
            ('переплавка', 'уплывающим'), ('рушник', 'рука'), ('рукав', 'рушник'),
            ('подводный', 'ведя'), ('подводная', 'подводить'), ('дно', 'донской'),
            ('день', 'Донской'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (
            ('плавить', 'переплавка'), ('плавник', 'уплывающим'), ('рука', 'подручными'),
            ('вода', 'подводная'), ('подводный', 'подводных'), ('Дон', 'Донской'),
            ('дно', 'донный'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        # A second reading of one form opened every token of the lemma.
        semyon = tokenize_text('Семён Семёнович. Историю Семёна знают все.')
        self.assertEqual(matching_lemmas(semyon, 'семя'), set())
        self.assertTrue(matching_lemmas(semyon, 'Семён'))
        gave = tokenize_text('Соавторы отдали предпочтение Романову.')
        self.assertEqual(matching_lemmas(gave, 'дальний'), set())
        self.assertTrue(matching_lemmas(gave, 'отдать'))
        self.assertEqual(matching_lemmas(tokenize_text('Шефа сыграл Николай Романов.'), 'романтизм'), set())
        # Rootless words of the article.
        for guess, target in (
            ('проба', 'кинопробы'), ('драматургический', 'кинодраматургическое'),
            ('произведение', 'кинопроизведении'), ('комедия', 'кинокомедий'),
            ('путёвка', 'турпутёвке'), ('мотор', 'электромотор'), ('база', 'автобазы'),
            ('репетировать', 'репетиции'), ('импровизировать', 'импровизации'),
            ('кошмар', 'кошмарном'), ('аппетит', 'аппетитная'), ('колорит', 'колоритными'),
            ('фельетон', 'фельетонность'), ('грим', 'загримированный'),
            ('герметический', 'герметичный'), ('экспромтом', 'экспромты'),
            ('констатирование', 'констатировал'), ('преждевременность', 'преждевременной'),
            ('профессионал', 'непрофессиональные'), ('корректировать', 'подкорректировать'),
            ('реагировать', 'отреагировали'), ('контрабанда', 'контрабандного'),
            ('снять', 'отснята'), ('избыток', 'избыточность'),
            ('опосредовать', 'опосредованно'), ('Гайдай', 'гайдаевской'),
            ('Хичкок', 'хичкоковской'), ('Хрущёв', 'хрущёвки'), ('Булгаков', 'булгаковской'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        # A part does not open the compound in reverse.
        self.assertFalse(opens('кинопробы', 'проба'))

    def test_audit_corruption_and_complaints_549_553(self):
        # Root pairs whose modern meanings differ.
        for guess, target in (
            ('одержать', 'сдерживание'), ('одержимость', 'сдерживающим'), ('одре', 'сдерживание'),
            ('продвигать', 'недвижимого'), ('сводный', 'ведет'), ('сводка', 'ведущие'),
            ('хищник', 'хищение'), ('хищный', 'расхищении'), ('великое', 'величине'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (
            ('держать', 'сдерживание'), ('одержать', 'одерживать'), ('одержимый', 'одержимость'),
            ('недвижимость', 'недвижимого'), ('сводка', 'сводный'), ('хищник', 'хищный'),
            ('похищать', 'хищение'), ('увеличить', 'великий'), ('величина', 'величины'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        # Complaint #549: a typed «образом» is the manner, not the image.
        self.assertFalse(opens('образом', 'изображение'))
        self.assertTrue(opens('образом', 'образ'))
        # Образ and изображение are separate senses since complaint #549.
        self.assertFalse(opens('образа', 'изображение'))
        # A typed homograph keeps its usual meaning.
        self.assertFalse(opens('правила', 'исправности'))
        self.assertFalse(opens('правила', 'правительство'))
        self.assertTrue(opens('правила', 'правило'))
        # A second reading of one form opened every token of the lemma.
        self.assertEqual(matching_lemmas(tokenize_text('Иски к судам общей юрисдикции.'), 'судно'), set())
        # Truth is not the law: «права» is also the short form of правый,
        # which left the truth sense.
        self.assertEqual(matching_lemmas(tokenize_text('Существуют нормы права.'), 'правда'), set())
        self.assertFalse(opens('правда', 'правота'))
        self.assertTrue(opens('правда', 'правдивый'))
        self.assertTrue(opens('правый', 'правота'))
        # Bribery, buying off, a kickback and an award: split off buying, rolling, the court.
        for guess, target in (
            ('купец', 'откупа'), ('покупка', 'подкуп'), ('купить', 'подкупать'),
            ('каток', 'откат'), ('катушка', 'откат'), ('суда', 'присуждение'),
            ('судить', 'присудить'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (
            ('купец', 'закупка'), ('подкупить', 'подкуп'), ('неподкупный', 'подкупать'),
            ('откупиться', 'откуп'), ('откатить', 'откатывать'),
            ('присудить', 'присуждение'), ('суд', 'судья'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        # Rootless words of the article.
        for guess, target in (
            ('лоббировать', 'лоббизм'), ('лихоимствовать', 'лихоимство'),
            ('монополия', 'монопольной'), ('фиктивность', 'фиктивные'),
            ('коррупция', 'антикоррупционные'), ('благоволение', 'благоволит'),
            ('благодушный', 'благодушия'), ('затрата', 'затратна'),
            ('игнорировать', 'игнорируются'), ('Канзас', 'канзасского'),
            ('экономика', 'макроэкономическим'), ('мафия', 'мафиозных'),
            ('открытый', 'открытости'), ('политэкономия', 'политэкономическим'),
            ('приватизировать', 'приватизация'), ('размытый', 'размытости'),
            ('регулятор', 'регуляторным'), ('системный', 'системности'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))

    def test_audits_blood_elbrus_and_complaints_543_547_548(self):
        # Root pairs whose modern meanings differ.
        for guess, target in (
            ('перевал', 'развалинами'), ('привал', 'свалки'), ('провал', 'перевал'),
            ('валун', 'свалки'), ('держава', 'издержек'), ('удержание', 'издержек'),
            ('горн', 'сгоревшего'), ('горение', 'разгар'), ('свод', 'ведет'),
            ('отвертка', 'свертываемости'), ('исходный', 'находящийся'),
            ('исходный', 'происхождение'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (
            ('перевалить', 'перевал'), ('свалить', 'свалки'), ('развалить', 'развалинами'),
            ('держать', 'удерживать'), ('гореть', 'сгоревшего'), ('свести', 'сводить'),
            ('сводчатый', 'своды'), ('исходный', 'исходные'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        # Dehydration, a quarter, innate, a limit: split off water, four, birth, border.
        for guess, target in (
            ('подводный', 'обезвоживания'), ('четырнадцать', 'четверти'),
            ('четырнадцать', 'четвертичного'), ('родитель', 'врожденной'),
            ('заграница', 'ограничения'), ('граница', 'ограничение'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (
            ('вода', 'подводный'), ('обезводить', 'обезвоживания'), ('четыре', 'четвертый'),
            ('четверть', 'четвертной'), ('родитель', 'рождение'),
            ('прирожденный', 'врожденный'), ('граница', 'заграница'),
            ('ограничить', 'ограничения'), ('граница', 'разграничение'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        # A typed case form keeps its usual meaning.
        for guess, target in (
            ('долей', 'переливание'), ('утки', 'тканей'), ('марки', 'марала'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (('доля', 'долей'), ('утка', 'утки'), ('марка', 'марки')):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        # A second reading of one form opened every token of the lemma.
        for text, guess in (
            ('Этой дорогой шли туристы, дороги были плохие.', 'дорого'),
            ('Хижина стоит на горе, гора высокая.', 'горя'),
        ):
            with self.subTest(guess=guess):
                self.assertEqual(matching_lemmas(tokenize_text(text), guess), set())
        # Rootless words of the articles and complaints #543, #547, #548.
        for guess, target in (
            ('верльгоф', 'Верльгофа'), ('гематокрит', 'гематокритным'),
            ('ванадий', 'ванадийсодержащая'), ('гистологический', 'гистологически'),
            ('ритмический', 'ритмически'), ('давление', 'сдавления'),
            ('тромбоцит', 'тромбоцитная'), ('эритроцит', 'эритроцитная'),
            ('организм', 'органах'), ('эльбрус', 'Приэльбрусья'), ('баксан', 'Баксанская'),
            ('плиоцен', 'плиоценовые'), ('автономия', 'автономности'),
            ('климат', 'акклиматизация'), ('гондола', 'гондольного'), ('конус', 'двухконусный'),
            ('идиотический', 'идиотский'), ('мезмай', 'Мезмайской'),
            ('нивелироваться', 'нивелирована'), ('катастрофа', 'палеокатастроф'),
            ('углерод', 'радиоуглеродным'), ('ставрополь', 'Ставрополья'),
            ('траверз', 'траверсом'), ('черкес', 'Черкесии'), ('лагранж', 'Лагранжа'),
            ('кондитер', 'кондитерское'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        self.assertFalse(opens('органист', 'органах'))
        tokens = tokenize_text('Вершину описали Абихом и Корзуном, гиды из Церматте.')
        for guess in ('Абих', 'Корзун', 'Церматт'):
            with self.subTest(guess=guess):
                self.assertTrue(matching_lemmas(tokens, guess))

    def test_homograph_guesses_and_sense_splits_of_the_three_audits(self):
        # A typed homograph keeps its usual meaning.
        for guess, target in (
            ('утру', 'подтираю'), ('сидней', 'сядешь'), ('села', 'засидевшимся'),
            ('ели', 'елок'), ('помешать', 'смесь'), ('правило', 'управе'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (
            ('утро', 'утра'), ('Сидней', 'Сиднее'), ('села', 'селе'), ('ель', 'елок'),
            ('мешать', 'смесь'), ('правило', 'правила'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        # Senses split off: surprise, former, completely, omen; идти, ходить walk.
        for guess, target in (
            ('ждать', 'неожиданно'), ('неожиданно', 'дождавшись'), ('бытие', 'бывшие'),
            ('быть', 'бывший'), ('совершенно', 'завершил'), ('примета', 'отмечался'),
            ('обход', 'шла'), ('подход', 'идущем'), ('обходиться', 'шла'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (
            ('ждать', 'ожидание'), ('неожиданный', 'неожиданность'), ('быть', 'бытие'),
            ('совершить', 'завершил'), ('приметы', 'примета'), ('идти', 'шла'),
            ('подойти', 'подход'), ('обойти', 'обход'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        tokens = tokenize_text('Он совершенно спокойно завершил дело.')
        self.assertEqual(matching_lemmas(tokens, 'завершить'), {'завершить'})

    def test_name_or_substantivized_citation_keeps_its_other_readings(self):
        # Audit 2026-12-24 (Уиллис, Брюс): «Роберта» is the name Роберта and
        # the genitive of Роберт; 2026-12-25 (Пряник): «венгерское» is the wine
        # and the adjective.
        self.assertEqual(matching_lemmas(tokenize_text('с Робертом Крафтом'), 'Роберта'), {'роберт'})
        self.assertTrue(opens('венгерское', 'венгерский'))
        self.assertTrue(opens('шампанское', 'шампанский'))
        self.assertFalse(opens('производная', 'производитель'))
        self.assertFalse(opens('Иванов', 'Ивана'))

    def test_greek_letter_eta_is_hidden_and_not_the_pronoun(self):
        # Complaint #533 (Стрелец): «Эта Стрельца (η Sgr)» started open as «эта».
        payload = build_puzzle_payload(
            wiki_title='Проверка',
            body_text='Эта Стрельца (η Sgr) — звезда. Но эта звезда видна плохо.',
        )
        etas = [tok for tok in payload['body_tokens'] if fold(tok['surface']) == 'эта']
        self.assertEqual(len(etas), 2)
        letter, pronoun = etas
        self.assertFalse(content_token_open_at_start(letter))
        self.assertTrue(content_token_open_at_start(pronoun))
        self.assertIn(letter['lemma'], matching_lemmas(payload['body_tokens'], 'эта'))
        self.assertNotIn(letter['lemma'], matching_lemmas(payload['body_tokens'], 'этот'))

    def test_sulfur_genitive_does_not_open_for_grey(self):
        # Complaint 474 (Сахар): the short plural of серый opened «серы».
        tokens = tokenize_text('Диоксид серы и сероводород.')
        self.assertFalse(matching_lemmas(tokens, 'серый'))
        self.assertEqual(matching_lemmas(tokens, 'сера'), {'сера'})

    def test_path_noun_putyom_is_hidden_and_opens_with_put(self):
        # Complaint 382 (Социализм): «мирным путём завоевать власть» started
        # open as the preposition путём, and «пути» did not open it.
        nouns = (
            'Рабочий класс может мирным путём завоевать власть.',
            'Товары шли морским путем в Осаку.',
            'Тем же путём шли купцы.',
            'Только таким путём можно было победить.',
            'Основным путём передачи является контакт.',
        )
        for phrase in nouns:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                path = next(t for t in tokens if fold(t.get('surface') or '') == 'путем')
                self.assertEqual(path['lemma'], 'путь')
                self.assertFalse(content_token_open_at_start(path))
                for guess in ('пути', 'путь', 'путём'):
                    self.assertEqual(matching_lemmas(tokens, guess), {'путь'}, guess)

        # The preposition «by means of» stays open: no agreeing modifier, a
        # participle that agrees with another noun, a possessive object.
        prepositions = (
            'Переход возможен только путём революции.',
            'Путём образования связей.',
            'Вещество, полученным путём синтеза.',
            'Колёса, передающие её путём механической передачи.',
            'Он в основном путём перегонки получал спирт.',
        )
        for phrase in prepositions:
            with self.subTest(phrase=phrase):
                tokens = tokenize_text(phrase)
                path = next(t for t in tokens if fold(t.get('surface') or '') == 'путем')
                self.assertEqual(path['lemma'], 'путем')
                self.assertTrue(content_token_open_at_start(path))

    def test_go_past_plural_is_not_the_send_imperative(self):
        # Complaint 371 (Ярослав Мудрый): «пошли на поляков» was stored under
        # послать, so «взойти» opened it and, with it, «посланного».
        from games.puzzles.censorly.lexical.match import matching_lemmas

        tokens = tokenize_text(
            'Собрали войско и пошли на поляков. Власть была в руках посланного '
            'с ним наставника. Купцы пришли и нашли товар.'
        )
        lemmas = {t['surface']: t['lemma'] for t in tokens if t.get('kind') == 'content'}
        self.assertEqual(lemmas['пошли'], 'пойти')
        self.assertEqual(lemmas['пришли'], 'прийти')
        self.assertEqual(lemmas['нашли'], 'найти')
        self.assertNotIn('послать', matching_lemmas(tokens, 'взойти'))
        self.assertIn('пойти', matching_lemmas(tokens, 'идти'))
        self.assertEqual(matching_lemmas(tokens, 'послать'), {'послать'})

    def test_go_family_splits_by_prefix(self):
        # Complaint 371 follow-up: every prefixed -йти verb also carried
        # sense:review_walking, so взойти opened выйти and войти opened пройти.
        # Walking keeps only plain movement; a prefix keeps its own sense.
        opened = [
            ('выйти', 'выход'), ('войти', 'выйти'), ('уйти', 'уходить'),
            ('прийти', 'приходить'), ('дойти', 'доходить'), ('зайти', 'заход'),
            ('взойти', 'восход'), ('идти', 'ходить'), ('пойти', 'ходить'),
            ('ходить', 'ходьба'), ('идти', 'походка'),
            ('прийтись', 'приходится'), ('разойтись', 'расхождение'),
        ]
        closed = [
            ('взойти', 'выйти'), ('зайти', 'выйти'), ('выйти', 'пойти'), ('ход', 'выйти'),
            ('уйти', 'прийти'), ('пройти', 'войти'), ('приходится', 'расход'),
            # Audit 2026-12-15: entry and exit no longer ride on идти.
            ('ходить', 'выходить'), ('идти', 'выйти'), ('идти', 'выход'), ('вход', 'идет'),
            # Complaint 481 (Сапфо): «Суда сходятся в том» converges, not walks.
            ('шла', 'сходятся'), ('ходить', 'сходиться'), ('сходить', 'сходятся'),
            # Complaint 540 (Пряник): the bare verbs walk only; уйти no longer opens ходить.
            ('уйти', 'ходить'), ('ходить', 'доходить'), ('ходить', 'приходить'),
            ('идти', 'уйти'), ('ходить', 'переходить'), ('идти', 'пройти'),
        ]
        for guess, target in opened:
            with self.subTest(guess=guess, target=target):
                self.assertNotEqual(explain_pair(guess, target)['runtime_reason'], 'CLOSED')
        for guess, target in closed:
            with self.subTest(guess=guess, target=target):
                self.assertEqual(explain_pair(guess, target)['runtime_reason'], 'CLOSED')

    def test_unlikely_reading_of_an_article_word_does_not_open_it(self):
        # Audit 2026-12-15 (Пауки, Мёртвые души): «ушей» opened from шить
        # (ушить), «долей» from лить (долить), «души» from душить.
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import all_tokens, build_puzzle_payload

        def opens(title, body, guess, surface):
            tokens = all_tokens(build_puzzle_payload(wiki_title=title, body_text=body))
            lemmas = {t['lemma'] for t in tokens if (t.get('surface') or '').lower() == surface}
            return bool(lemmas & matching_lemmas(tokens, guess))

        for guess, body, surface in (
            ('шить', 'У пауков нет ушей.', 'ушей'), ('лить', 'Тело из двух долей.', 'долей'),
            ('душить', 'Мёртвые души.', 'души'), ('веко', 'В начале века.', 'века'),
        ):
            with self.subTest(guess=guess, surface=surface):
                self.assertFalse(opens('Статья', body, guess, surface))
        for guess, body, surface in (
            ('ухо', 'У пауков нет ушей.', 'ушей'), ('доля', 'Тело из двух долей.', 'долей'),
            ('статья', 'Сборник статей.', 'статей'), ('правый', 'Он прав.', 'прав'),
        ):
            with self.subTest(guess=guess, surface=surface):
                self.assertTrue(opens('Статья', body, guess, surface))
        # The article spells сталь elsewhere: «стали» keeps it.
        self.assertTrue(opens('Сталь', 'Изделия из нержавеющей стали.', 'сталь', 'стали'))
        self.assertFalse(opens('Металлы', 'Изделия из нержавеющей стали.', 'сталь', 'стали'))

    def test_est_is_being_unless_eating_shows(self):
        # Audit 2026-12-15 (Сапфо): «во фрагментах 7 и 15 есть обрывок» opened
        # from съесть. «Есть» defaults to быть; eating needs a sign.
        from games.puzzles.censorly.text.tokenize import tokenize_text

        def lemma(text):
            return next(t['lemma'] for t in tokenize_text(text) if (t.get('surface') or '').lower() == 'есть')

        for text in (
            'Во фрагментах 7 и 15 есть обрывок слова.', 'В Киото есть много университетов.',
            'Есть данные, что это так.', 'Если корни есть, то всё хорошо.',
        ):
            with self.subTest(text=text):
                self.assertEqual(lemma(text), 'быть')
        for text in (
            'Дети любят есть морковку.', 'Его можно есть сырым.', 'Они не хотят есть мясо.',
            'Я есть хочу.', 'Кашу есть ложкой.', 'Есть мухоморы опасно.',
        ):
            with self.subTest(text=text):
                self.assertEqual(lemma(text), 'есть')

    def test_evoking_is_not_calling(self):
        # Complaint 480 (Сапфо): вызывать is mostly «cause» (вызывает интерес).
        for guess, target in (('вызвать', 'вызывает'), ('звать', 'позвали'), ('зов', 'звать')):
            with self.subTest(guess=guess, target=target):
                self.assertNotEqual(explain_pair(guess, target)['runtime_reason'], 'CLOSED')
        for guess, target in (('вызывает', 'звали'), ('звать', 'вызывает'), ('вызов', 'вызывает')):
            with self.subTest(guess=guess, target=target):
                self.assertEqual(explain_pair(guess, target)['runtime_reason'], 'CLOSED')

    def test_plural_waste_is_not_walking(self):
        # Complaint 414 (Онежское озеро): «отходы» opened «ходят». The plural
        # is always waste and reads as its own lemma; singular «отход» keeps
        # departure (отходить opens it) and waste (отходы opens it).
        from games.puzzles.censorly.lexical.match import matching_lemmas

        waste = tokenize_text('На берегах копятся отходы и остатки отходов.')
        for guess in ('ходить', 'ходят', 'отходить', 'уход'):
            with self.subTest(guess=guess):
                self.assertEqual(matching_lemmas(waste, guess), set())
        for guess in ('отходы', 'отходов', 'отход', 'безотходный'):
            with self.subTest(guess=guess):
                self.assertIn('отход', matching_lemmas(waste, guess))

        walking = tokenize_text('Люди ходят по берегу, а отход войск начался ночью.')
        self.assertNotIn('ходить', matching_lemmas(walking, 'отходы'))
        self.assertIn('отход', matching_lemmas(walking, 'отходить'))
        self.assertIn('отход', matching_lemmas(walking, 'отходы'))

    def test_complaints_538_545_practical_and_companion_split(self):
        # Complaint 538: практичный (sensible) is not практика or практически.
        # Complaint 545: спутник does not open сопутствующий. Sense audit
        # 2026-12-29: привходящий, приходный, путный, путинный leave arrival and path.
        for guess, target in (
            ('практичный', 'практически'), ('практика', 'практичный'),
            ('спутник', 'сопутствующей'), ('путь', 'спутник'),
            ('прийти', 'привходящие'), ('приходить', 'приходный'),
            ('путь', 'путного'), ('путь', 'путинный'),
            # Complaint 551: a saying is not speaking.
            ('поговоркам', 'говорил'), ('говорить', 'поговорка'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (
            ('практичный', 'практичность'), ('непрактично', 'практичный'),
            ('практика', 'практически'), ('практический', 'практика'),
            ('спутник', 'спутница'), ('попутчик', 'спутник'),
            ('сопутствовать', 'сопутствующий'), ('путь', 'путевой'),
            ('приход', 'приходный'), ('путина', 'путинный'),
            ('поговорка', 'поговорочный'), ('говорить', 'разговор'),
            # Complaint 550 rejected: исток and источник share the source sense.
            ('источникам', 'истоках'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))

    def test_complaints_441_to_447_children_birth_darkness_apology(self):
        # #447: «детей» is the plural of ребенок and also the дет root of
        # детство. #446: «родом» is birth origin, so родился opens it.
        # #442-444: «те», «том», «теми» are forms of тот, not темь.
        # #441: извинение is not обвинение. #445: крыльцо is not крыло.
        from games.puzzles.censorly.lexical.match import matching_lemmas

        text = tokenize_text(
            'Брежнев любил детей, а детям дарили подарки. Он был родом из '
            'Каменского. Русалки с теми же крыльями в том озере, и те пели. '
            'Он ответил извинениями.',
        )
        for guess in ('детство', 'детский', 'ребенок', 'дети'):
            with self.subTest(guess=guess):
                self.assertIn('ребенок', matching_lemmas(text, guess))
        for guess in ('родился', 'род'):
            with self.subTest(guess=guess):
                self.assertIn('род', matching_lemmas(text, guess))
        self.assertEqual(matching_lemmas(text, 'темный'), set())
        self.assertEqual(matching_lemmas(text, 'обвинение'), set())
        self.assertEqual(matching_lemmas(text, 'крыльцо'), set())
        for guess in ('извиниться', 'извинить', 'извинять', 'извиняться'):
            with self.subTest(guess=guess):
                self.assertIn('извинение', matching_lemmas(text, guess))

    def test_complaint_452_detskaya_opens_from_children(self):
        # #452 (Кукла): «детская» also reads as the noun детская (nursery),
        # which had no root, so дети left the surface closed.
        from games.puzzles.censorly.lexical.match import matching_lemmas

        text = tokenize_text('Детская игрушка стояла в детской.')
        for guess in ('дети', 'ребенок', 'детство', 'детский'):
            with self.subTest(guess=guess):
                self.assertEqual(matching_lemmas(text, guess), {'детский'})
        for guess in ('детина', 'детище'):
            with self.subTest(guess=guess):
                self.assertEqual(matching_lemmas(text, guess), set())

    def test_complaint_450_imaginary_is_not_opinion(self):
        # #450 (Бритва Оккама): «мнимой» also read as a participle of мнить
        # (sense:opinion), so мнение opened it. мнимый stands apart.
        from games.puzzles.censorly.lexical.match import matching_lemmas

        text = tokenize_text('Мнимой сущностью назвали мнимую величину.')
        for guess in ('мнение', 'мнить', 'мнительный'):
            with self.subTest(guess=guess):
                self.assertEqual(matching_lemmas(text, guess), set())
        for guess in ('мнимый', 'мнимость'):
            with self.subTest(guess=guess):
                self.assertEqual(matching_lemmas(text, guess), {'мнимый'})

    def test_child_and_children_share_one_root(self):
        # дети is the plural of ребенок, so the реб and дет families read as
        # one root for children (sense_roots.tsv); childishness, детина,
        # детище and детинец keep senses of their own.
        opened = (
            ('ребенок', 'детство'), ('детей', 'детский'), ('ребята', 'детвора'),
            ('дитя', 'ребенок'), ('бездетный', 'ребенок'), ('ребячество', 'ребячиться'),
        )
        closed = (
            ('ребенок', 'ребячество'), ('детский', 'ребячество'),
            ('ребенок', 'детина'), ('детство', 'детище'), ('ребенок', 'детинец'),
        )
        for guess, target in opened:
            with self.subTest(guess=guess, target=target):
                self.assertNotEqual(explain_pair(guess, target)['runtime_reason'], 'CLOSED')
        for guess, target in closed:
            with self.subTest(guess=guess, target=target):
                self.assertEqual(explain_pair(guess, target)['runtime_reason'], 'CLOSED')

    def test_person_and_people_share_one_root(self):
        # люди is the plural of человек, so the человек and люд families read
        # as one root for people (sense_roots.tsv); humaneness, the
        # Incarnation, crowded places, unsociability and полюдье stay apart.
        opened = (
            ('людской', 'человек'), ('человеческий', 'людской'), ('людей', 'человеческий'),
            ('человечный', 'бесчеловечный'), ('людный', 'безлюдный'),
        )
        closed = (
            ('человек', 'человечный'), ('людской', 'бесчеловечный'),
            ('человек', 'вочеловечиться'), ('люди', 'людный'),
            ('люди', 'нелюдимый'), ('люди', 'полюдье'),
        )
        for guess, target in opened:
            with self.subTest(guess=guess, target=target):
                self.assertNotEqual(explain_pair(guess, target)['runtime_reason'], 'CLOSED')
        for guess, target in closed:
            with self.subTest(guess=guess, target=target):
                self.assertEqual(explain_pair(guess, target)['runtime_reason'], 'CLOSED')

    def test_complaints_448_449_commemoration_and_tom(self):
        # #448 (Русалка): воспоминания opened поминовения; commemoration of
        # the dead and a mention are not a memory. поминать keeps both.
        # #449: «том» in «о том, как» is тот, not тьма.
        from games.puzzles.censorly.lexical.match import matching_lemmas

        text = tokenize_text(
            'Слово произошло от праздника поминовения предков. Есть легенда о '
            'том, как отец привязал её тело к столбу. Об этом упоминание в летописи.',
        )
        self.assertEqual(matching_lemmas(text, 'воспоминания'), set())
        self.assertEqual(matching_lemmas(text, 'тьмы'), set())
        self.assertIn('поминовение', matching_lemmas(text, 'поминки'))
        self.assertIn('поминовение', matching_lemmas(text, 'поминать'))
        self.assertIn('упоминание', matching_lemmas(text, 'упомянуть'))
        self.assertNotEqual(explain_pair('поминать', 'вспоминать')['runtime_reason'], 'CLOSED')

    def test_contextual_readings_are_stored_per_article_occurrence(self):
        from games.puzzles.censorly.lexical.context import (
            CITY_ABBR,
            E_ERA,
            N_ERA,
            NEM_GERMAN,
            NEM_PRONOUN,
            PAGE_ABBR,
            PO_SOFTWARE,
            STREET_ABBR,
            YEAR_ABBR,
        )
        from games.puzzles.censorly.lexical.match import matching_lemmas

        payload = build_puzzle_payload(
            wiki_title='Контекст чтения',
            body_text=(
                'ПО и по. Нем. язык не похож на воду. О нем. '
                'Наша н. э. началась позже. 5 г. назад в г. Москве '
                'прочитали на стр. 15 и ул. Пушкина. '
                'Вода стекла с крыши, разбитые стекла лежали рядом. 5 лет.'
            ),
        )
        tokens = payload['body_tokens']
        by_surface = {}
        for token in tokens:
            if token.get('kind') == 'content':
                by_surface.setdefault(token['surface'], []).append(token)

        self.assertEqual(by_surface['ПО'][0]['lemma'], PO_SOFTWARE.marker)
        self.assertFalse(by_surface['ПО'][0]['initially_open'])
        self.assertTrue(any(t['kind'] == 'stop' and t['surface'] == 'по' for t in tokens))
        self.assertEqual(by_surface['Нем'][0]['lemma'], NEM_GERMAN.marker)
        self.assertFalse(by_surface['Нем'][0]['initially_open'])
        self.assertEqual(by_surface['нем'][0]['lemma'], NEM_PRONOUN.marker)
        self.assertEqual(by_surface['нем'][0]['context_reading'], NEM_PRONOUN.marker)
        self.assertEqual(by_surface['н'][0]['lemma'], N_ERA.marker)
        self.assertEqual(by_surface['э'][0]['lemma'], E_ERA.marker)
        self.assertFalse(by_surface['э'][0]['initially_open'])
        self.assertEqual(by_surface['г'][0]['lemma'], YEAR_ABBR.marker)
        self.assertEqual(by_surface['г'][1]['lemma'], CITY_ABBR.marker)
        self.assertEqual(by_surface['стр'][0]['lemma'], PAGE_ABBR.marker)
        self.assertEqual(by_surface['ул'][0]['lemma'], STREET_ABBR.marker)
        self.assertEqual(by_surface['стекла'][0]['lemma'], 'стечь')
        self.assertEqual(by_surface['стекла'][1]['lemma'], 'стекло')
        self.assertEqual(by_surface['лет'][0]['lemma'], 'год')

        article_tokens = payload['title_tokens'] + tokens
        self.assertIn(PO_SOFTWARE.marker, matching_lemmas(article_tokens, 'по'))
        self.assertNotIn(PO_SOFTWARE.marker, matching_lemmas(article_tokens, 'программное'))
        self.assertEqual(
            matching_lemmas(article_tokens, 'нем'),
            {NEM_GERMAN.marker},
        )
        self.assertIn(NEM_GERMAN.marker, matching_lemmas(article_tokens, 'немецкий'))
        self.assertNotIn(NEM_PRONOUN.marker, matching_lemmas(article_tokens, 'немецкий'))
        self.assertIn(NEM_PRONOUN.marker, matching_lemmas(article_tokens, 'него'))
        self.assertNotIn(NEM_GERMAN.marker, matching_lemmas(article_tokens, 'него'))
        self.assertIn(N_ERA.marker, matching_lemmas(article_tokens, 'наша'))
        self.assertIn(E_ERA.marker, matching_lemmas(article_tokens, 'эра'))
        self.assertIn(E_ERA.marker, matching_lemmas(article_tokens, 'эры'))
        self.assertIn(E_ERA.marker, matching_lemmas(article_tokens, 'э'))
        self.assertIn(YEAR_ABBR.marker, matching_lemmas(article_tokens, 'год'))
        self.assertIn(CITY_ABBR.marker, matching_lemmas(article_tokens, 'город'))
        self.assertIn(PAGE_ABBR.marker, matching_lemmas(article_tokens, 'страница'))
        self.assertIn(STREET_ABBR.marker, matching_lemmas(article_tokens, 'улица'))
        self.assertIn('стечь', matching_lemmas(article_tokens, 'течение'))
        self.assertNotIn('стекло', matching_lemmas(article_tokens, 'течение'))

    def test_contextual_token_readings_rebuild_from_old_article_snapshot(self):
        from games.puzzles.censorly.ids import CENSORLY_SPLITTER_VERSION
        from games.puzzles.censorly.lexical.context import PO_SOFTWARE
        from games.puzzles.censorly.text.tokenize import resolve_puzzle_payload

        old = build_puzzle_payload(wiki_title='ПО', body_text='ПО')
        old['splitter_version'] = CENSORLY_SPLITTER_VERSION - 1
        old['body_tokens'][0].update({'kind': 'stop', 'lemma': 'по'})

        refreshed = resolve_puzzle_payload(old)

        self.assertEqual(refreshed['splitter_version'], CENSORLY_SPLITTER_VERSION)
        self.assertEqual(refreshed['body_tokens'][0]['kind'], 'content')
        self.assertEqual(refreshed['body_tokens'][0]['lemma'], PO_SOFTWARE.marker)

    def test_abbreviation_period_glued_with_closing_punctuation(self):
        # Complaint 483 (Сапфо): «до н. э., Лесбос» and «н. э.)» glue the
        # period with the comma or bracket into one punct token.
        from games.puzzles.censorly.lexical.context import E_ERA, N_ERA, YEAR_ABBR
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = tokenize_text(
            'Около 630 года до н. э., Лесбос (572 год до н. э.). В 1990 г., потом. До н. э...'
        )
        lemmas = [t['lemma'] for t in tokens if t.get('kind') == 'content' and t['surface'] in {'н', 'э', 'г'}]
        self.assertEqual(lemmas[:5], [N_ERA.marker, E_ERA.marker, N_ERA.marker, E_ERA.marker, YEAR_ABBR.marker])
        # An ellipsis is no abbreviation period.
        self.assertNotIn(E_ERA.marker, lemmas[5:])

    def test_n_in_n_era_context_uses_our_lemma_only_there(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER, build_article_analysis
        from games.puzzles.censorly.text.tokenize import tokenize_text

        analysis = build_article_analysis(
            tokenize_text('Наша н. э.'),
            include_pronouns=False,
            cache_index=False,
        )
        target = next(
            pack for surface, pack in zip(
                analysis['index'].surfaces, analysis['index'].words,
            ) if surface == 'н'
        )
        self.assertIn((643, 'наш'), target.lexemes)
        self.assertTrue(target.roots)
        self.assertEqual(
            MATCHER.relation(ANALYZER.guess('Наша', include_pronouns=False), target),
            'lexeme',
        )

        standalone = build_article_analysis(
            tokenize_text('н'), include_pronouns=False, cache_index=False,
        )
        target = standalone['index'].words[0]
        self.assertNotIn((643, 'наш'), target.lexemes)
        self.assertEqual(
            MATCHER.relation(ANALYZER.guess('Наша', include_pronouns=False), target),
            '',
        )

    def test_valid_adverb_verb_homographs_remain_open(self):
        for adverb, verb in (
            ('стоя', 'стоить'),
            ('стоя', 'стоять'),
            ('сидя', 'сидеть'),
        ):
            with self.subTest(adverb=adverb, verb=verb):
                self.assertTrue(opens(adverb, verb))
                self.assertTrue(opens(verb, adverb))

    def test_almost_and_in_vain_are_not_honor_or_seeing_roots(self):
        for left, right in (('почти', 'почтить'), ('зря', 'зреть')):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

    def test_invalid_um_as_umeret_reading_does_not_open_mind(self):
        readings = readings_of('ум')
        self.assertEqual(
            {(item.lemma, item.pos) for item in readings},
            {('ум', 'NOUN')},
        )
        self.assertEqual(explain('смерть', 'ум'), '')
        self.assertEqual(explain('смерть', 'умом'), '')
        self.assertNotIn(
            'ум',
            matching_lemmas(
                [{'kind': 'content', 'surface': 'ум', 'lemma': 'ум'}],
                'смерть',
            ),
        )
        # Excluding the impossible surface reading must not disconnect the
        # actual verb or its valid inflected forms from the death root.
        self.assertEqual(explain('смерть', 'умереть'), 'root')
        self.assertEqual(explain('смерть', 'умер'), 'root')

    def test_mer_is_measures_not_archaic_past_of_meret(self):
        self.assertEqual(
            {(item.lemma, item.pos) for item in readings_of('мер')},
            {('мера', 'NOUN')},
        )
        self.assertEqual(explain('смерть', 'мер'), '')
        self.assertTrue(opens('мера', 'мер'))
        self.assertEqual(explain('смерть', 'умер'), 'root')
        self.assertEqual(explain('смерть', 'мереть'), 'root')

    def test_carroll_spellings_are_one_name(self):
        spellings = ('кэрол', 'кэррол', 'кэролл', 'кэрролл', 'керол', 'керолл', 'керрол', 'керролл')
        for guess in spellings:
            for target in ('кэрролл', 'кэрролла', 'керол'):
                if guess != target:
                    self.assertTrue(opens(guess, target), f'{guess}/{target} stayed closed')

    def test_required_matches(self):
        for guess, target, reason in TRUE_CASES:
            self.assertTrue(opens(guess, target), f'{guess}/{target} stayed closed')
            self.assertEqual(explain(guess, target), reason, f'{guess}/{target}')
            self.assertTrue(opens(target, guess), f'{target}/{guess}')

    def test_title_related_words_are_protected_and_marked_weak(self):
        from games.puzzles.censorly.article.redact import build_public_view, title_opening_lemmas

        payload = build_puzzle_payload(wiki_title='Кот', body_text='Котик спит.')
        body_word = next(
            tok for tok in payload['body_tokens']
            if tok.get('kind') == 'content' and tok.get('lemma')
        )

        self.assertIn(body_word['lemma'], title_opening_lemmas(payload))
        view = build_public_view(payload, revealed_lemmas=(), won=False)
        related = next(
            tok for tok in view['body_tokens'] if tok.get('id') == body_word['id']
        )
        self.assertTrue(related.get('title_related'))
        self.assertFalse(related.get('title_lemma'))

    def test_title_word_forms_with_split_lemmas_get_strong_lock(self):
        # pymorphy lemmatizes «Граната» and «гранаты» to «гранат», but
        # «гранату» and «гранатой» to «граната». They are one word all the same.
        from games.puzzles.censorly.article.redact import build_public_view

        payload = build_puzzle_payload(
            wiki_title='Граната',
            body_text='Бросить гранату. Осколки гранаты. Ранен гранатой. Котик спит.',
        )
        view = build_public_view(payload, revealed_lemmas=(), won=False)
        surfaces = {tok['id']: tok['surface'] for tok in payload['body_tokens']}
        locks = {
            surfaces[tok['id']]: bool(tok.get('title_lemma'))
            for tok in view['body_tokens'] if tok.get('kind') == 'content'
        }
        self.assertEqual(
            locks,
            {'Бросить': False, 'гранату': True, 'Осколки': False, 'гранаты': True,
             'Ранен': False, 'гранатой': True, 'Котик': False, 'спит': False},
        )
        # The win still needs only the title's own lemma.
        title_lemma = next(
            tok['lemma'] for tok in payload['title_tokens'] if tok.get('kind') == 'content'
        )
        self.assertTrue(
            build_public_view(payload, revealed_lemmas=(title_lemma,))['title_complete']
        )

    @override_settings(
        CENSORLY_OPEN_PRONOUNS=True,
    )
    def test_initially_open_title_word_has_no_lock(self):
        from games.puzzles.censorly.article.redact import build_public_view

        payload = build_puzzle_payload(wiki_title='Он и кот', body_text='Он ждёт кота.')
        view = build_public_view(payload, revealed_lemmas=(), won=False)
        pronouns = [
            tok for tok in view['title_tokens'] + view['body_tokens']
            if tok.get('text') == 'Он'
        ]

        self.assertEqual(len(pronouns), 2)
        for tok in pronouns:
            self.assertTrue(tok.get('revealed'))
            self.assertFalse(tok.get('title_lemma'))
            self.assertFalse(tok.get('title_related'))

    @override_settings(
        CENSORLY_OPEN_PRONOUNS=True,
    )
    def test_initially_open_title_words_do_not_block_the_win(self):
        from games.puzzles.censorly.article.redact import build_public_view
        from games.puzzles.censorly.play import _title_won
        from games.puzzles.censorly.text.tokenize import title_content_lemmas

        payload = build_puzzle_payload(wiki_title='Я и кот', body_text='Я жду кота.')
        cat = next(
            tok['lemma'] for tok in payload['title_tokens']
            if tok.get('kind') == 'content' and tok.get('surface') == 'кот'
        )

        self.assertEqual(title_content_lemmas(payload), {cat})
        self.assertTrue(_title_won(payload, {cat}))
        self.assertTrue(build_public_view(payload, revealed_lemmas=[cat])['title_complete'])

    def test_required_closures(self):
        pairs = list(zip(FALSE_CASES[0::2], FALSE_CASES[1::2]))
        for guess, target in pairs:
            self.assertFalse(
                opens(guess, target),
                f'{guess}/{target} opened as {explain(guess, target)}',
            )
            self.assertFalse(opens(target, guess), f'{target}/{guess}')

    def test_service_words_are_not_root_guesses(self):
        self.assertTrue(initially_open('бы'))
        self.assertTrue(initially_open('в'))
        self.assertTrue(initially_open('и'))
        self.assertTrue(initially_open('не'))
        self.assertFalse(opens('бы', 'быть'))
        self.assertFalse(opens('быть', 'бы'))
        self.assertTrue(initially_open('он'))
        self.assertFalse(initially_open('пчела'))
        self.assertFalse(initially_open('равно'))

    def test_interjections_are_not_initially_open(self):
        for interjection in (
            'Эврика', 'ура', 'ой', 'ах', 'эй', 'увы', 'ого', 'фу',
            'алло', 'бис', 'аминь',
        ):
            with self.subTest(interjection=interjection):
                self.assertFalse(initially_open(interjection))

    def test_short_particle_di_is_not_initially_open(self):
        self.assertFalse(initially_open('Ди'))
        self.assertFalse(initially_open('ди'))

    def test_al_is_not_initially_open(self):
        self.assertFalse(initially_open('АЛЬ'))
        self.assertFalse(initially_open('аль'))

    def test_ibn_is_not_initially_open(self):
        for surface in ('ибн', 'Ибн', 'ИБН'):
            with self.subTest(surface=surface):
                self.assertFalse(initially_open(surface))

    def test_selected_service_homographs_are_not_initially_open(self):
        for word in (
            'фон', 'ван', 'дер', 'значит', 'короче', 'максимум',
            'бин', 'дель', 'ле', 'эль', 'ин', 'герне', 'мол', 'ка', 'ок', 'окей',
        ):
            for surface in (word, word.title(), word.upper()):
                with self.subTest(surface=surface):
                    self.assertFalse(initially_open(surface))

    def test_pronouns_start_open_across_inflectional_forms(self):
        for pronoun in (
            'я', 'меня', 'мне', 'мной', 'мною',
            'ты', 'тебя', 'тебе', 'тобой',
            'мы', 'нас', 'нам', 'нами', 'вы', 'вас', 'вам', 'вами',
            'он', 'его', 'ему', 'него', 'нему', 'ним',
            'она', 'её', 'ее', 'ей', 'ней', 'неё',
            'оно', 'они', 'их', 'им', 'ними', 'себя', 'себе', 'собой',
            'кто', 'никто', 'ничто', 'некто', 'нечто', 'некого',
            'нечего', 'никого', 'никому', 'ничему', 'кое-кто', 'кое-что',
        ):
            self.assertTrue(initially_open(pronoun), pronoun)

    def test_pronoun_adjectives_start_open(self):
        for pronoun in (
            'этот', 'эта', 'этого', 'этому', 'тот', 'та', 'того',
            'такой', 'такая', 'который', 'которого', 'какой', 'какая',
            'чей', 'чья', 'сам', 'сама', 'весь', 'вся', 'каждый',
            'любой', 'мой', 'моя', 'твой', 'наш', 'ваш', 'свой',
            'никакой', 'ничей', 'некоторый', 'один', 'оба', 'сколько',
            'несколько', 'какой-нибудь', 'чей-либо', 'таков', 'каков',
        ):
            self.assertTrue(initially_open(pronoun), pronoun)
        # Weak/ambiguous readings without an explicit initial-open override
        # stay closed.
        self.assertFalse(initially_open('пчела'))

    def test_selected_ambiguous_pronouns_start_open_without_opening_german(self):
        for surface in ('это', 'ничего', 'нем', 'нём'):
            with self.subTest(surface=surface):
                self.assertTrue(initially_open(surface))
        self.assertFalse(initially_open('немецкий'))

    def test_initial_pronoun_flag_is_enabled_by_default(self):
        from games.puzzles.censorly.text.flags import open_pronouns_enabled

        self.assertTrue(open_pronouns_enabled())

    def test_single_digit_numerals_and_their_forms_start_open(self):
        for surface in (
            '0', '1', '2', '3', '4', '5', '6', '7', '8', '9',
            'ноль', 'одного', 'двумя', 'третьего', 'второго',
        ):
            with self.subTest(surface=surface):
                self.assertTrue(initially_open(surface))

    def test_multi_digit_numerals_and_troya_do_not_start_open(self):
        for surface in ('10', '11', 'десять', 'одиннадцать', 'десятый', 'троя'):
            with self.subTest(surface=surface):
                self.assertFalse(initially_open(surface))

    def test_hyphenated_pronouns_open_each_token_part(self):
        for compound in (
            'кто-то', 'кто-либо', 'кто-нибудь', 'кое-кто', 'кое-что',
            'какой-нибудь', 'какой-либо', 'чей-нибудь', 'чей-либо',
        ):
            words = [
                token for token in tokenize_text(compound)
                if token['kind'] not in {'space', 'punct'}
            ]
            self.assertTrue(words, compound)
            for token in words:
                opened = token['kind'] == 'stop' or initially_open(token['surface'])
                self.assertTrue(opened, f"{compound}: {token['surface']}")

    def test_generic_is_exact_only(self):
        self.assertEqual(explain('Apis', 'apis'), 'exact')
        self.assertEqual(explain('DNA', 'dna'), 'exact')
        self.assertFalse(opens('Apis', 'пчела'))
        self.assertFalse(opens('hello-world', 'hello'))
        self.assertEqual(explain('α', 'Α'), 'exact')

    def test_compound_order_does_not_matter_but_a_repeat_does(self):
        self.assertTrue(opens('белоснежный', 'снежно-белый'))
        self.assertFalse(opens('один', 'один-одинехонек'))

    def test_relations_are_not_transitive(self):
        # Alias does not pull in the other word's root family.
        self.assertEqual(explain('фото', 'фотография'), 'alias')
        self.assertFalse(opens('фото', 'фотограф'))
        self.assertFalse(opens('универ', 'университетский'))
        self.assertEqual(explain('фр', 'французский'), 'alias')
        self.assertEqual(explain('англ', 'английский'), 'alias')
        # Reviewed language labels inherit the full form's root instead.
        self.assertEqual(explain('фр', 'француз'), 'root')
        self.assertEqual(explain('англ', 'англичанин'), 'root')
        # Grammar does not pull in a later root neighbour.
        self.assertTrue(initially_open('один'))
        self.assertFalse(opens('один', 'первый'))
        self.assertFalse(opens('один', 'первенец'))
        # Irregular grammar does not continue into an unrelated root.
        self.assertEqual(explain('хороший', 'лучше'), 'lexeme')
        self.assertFalse(opens('кг', 'километровый'))
        self.assertFalse(opens('км', 'килограммовый'))

    def test_arabic_and_roman_numerals_alias(self):
        self.assertEqual(explain('20', 'XX'), 'alias')
        self.assertEqual(explain('19', 'XIX'), 'alias')
        self.assertEqual(explain('1', 'I'), 'alias')
        self.assertEqual(explain('4', 'IV'), 'alias')
        self.assertEqual(explain('99', 'XCIX'), 'alias')
        self.assertFalse(opens('20', 'XIX'))
        self.assertTrue(opens('20', 'двадцать'))
        self.assertFalse(opens('I', 'II'))

    def test_roman_spelling_is_a_number_only_where_it_reads_as_one(self):
        # «f(x)» in the Площадь article: a lowercase x is a variable, and a
        # typed single letter is a letter, not ten (complaint #358).
        self.assertFalse(opens('x', '10'))
        self.assertFalse(opens('X', '10'))
        self.assertFalse(opens('10', 'x'))
        self.assertFalse(opens('v', '5'))
        self.assertFalse(opens('I', '1'))
        self.assertTrue(opens('10', 'X'))
        self.assertTrue(opens('xii', '12'))
        self.assertTrue(opens('XX', '20'))
        self.assertTrue(opens('x', 'X'))

    def test_split_subfamilies_are_disjoint(self):
        from games.puzzles.censorly.lexical.match.rootbank import structures_of
        from games.puzzles.censorly.lexical.splits import CLUSTERS
        by_name = {}
        seen = {}
        for name, lemmas in CLUSTERS:
            self.assertNotIn(name, by_name)
            by_name[name] = lemmas
            for lemma in lemmas:
                previous = seen.setdefault(lemma, [])
                if previous:
                    allowed = set(previous) | {name}
                    readings = {
                        part for item in structures_of(lemma)
                        for part in item if part.startswith('sense:')
                    }
                    self.assertTrue(
                        allowed.issubset(readings),
                        f'{lemma} in {previous} and {name} without separate readings',
                    )
                previous.append(name)
        closed = (
            ('sense:beauty', 'sense:red'),
            ('sense:glory', 'sense:word'),
            ('sense:word', 'sense:condition'),
            ('sense:bloom', 'sense:color'),
            ('sense:chalk', 'sense:mill'),
            ('sense:taste', 'sense:art'),
            ('sense:care', 'sense:sadness'),
            ('sense:take', 'sense:understand'),
            ('sense:give', 'sense:gift'),
            ('sense:beat', 'sense:battle'),
            ('sense:live', 'sense:animate'),
            ('sense:work', 'sense:slave'),
            ('sense:soul', 'sense:spirit'),
            ('sense:many', 'sense:multiply'),
            ('sense:whole', 'sense:goal'),
            ('sense:clap', 'sense:cotton'),
            ('sense:thrash', 'sense:tremor'),
            ('sense:delirium', 'sense:ford'),
            ('sense:experience', 'sense:torture'),
            ('sense:window', 'sense:eye'),
            ('sense:wonder', 'sense:whim'),
        )
        for left_name, right_name in closed:
            left = by_name[left_name][0]
            right = by_name[right_name][0]
            self.assertFalse(opens(left, right), f'{left}/{right}')
        self.assertTrue(opens('красивый', 'красота'))
        self.assertTrue(opens('красный', 'краска'))
        self.assertTrue(opens('мельник', 'молоть'))
        self.assertTrue(opens('цветок', 'цвести'))
        self.assertTrue(opens('бесцветный', 'цветной'))

    def test_recent_multireadings_have_separate_root_structures(self):
        from games.puzzles.censorly.lexical.match.rootbank import structures_of

        for lemma, senses in (
            ('помещение', {'sense:room', 'sense:placement'}),
            ('полка', {'sense:weeding', 'sense:shelf'}),
            ('член', {'sense:membership', 'sense:body_part', 'sense:formal_term'}),
        ):
            actual = {
                part for item in structures_of(lemma)
                for part in item if part.startswith('sense:')
            }
            self.assertEqual(actual, senses)
        self.assertFalse(opens('образ', 'образование'))
        self.assertFalse(opens('гора', 'горний'))
        self.assertTrue(opens('простой', 'упростить'))
        self.assertTrue(opens('простить', 'прощение'))

    def test_alternative_root_readings_are_not_a_compound(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        mary = structures_of('марь')
        self.assertEqual(
            {part for item in mary for part in item if part.startswith('sense:')},
            {'sense:haze', 'sense:plant'},
        )
        self.assertTrue(all(len(item) == 2 for item in mary))
        self.assertTrue(_has_sense_structure('маревый', 'sense:haze'))
        self.assertNotIn(('sense:plant',), structures_of('маревый'))
        self.assertTrue(opens('марь', 'маревый'))
        self.assertFalse(opens('маревый', 'мара'))
        beekeeper = assignment_of('пчеловод')
        self.assertEqual(beekeeper['structures'], ())
        self.assertEqual(beekeeper['source'], 'UNRESOLVED')
        self.assertFalse(opens('пчела', 'пчеловод'))
        snow = assignment_of('белоснежный')
        self.assertEqual(snow['source'], 'UNIQUE_SPELLING_FALLBACK')
        self.assertTrue(snow['structures'])
        self.assertTrue(all(len(item) >= 2 for item in snow['structures']))

    def test_spelling_does_not_join_numbered_families(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        sea = structures_of('мир')
        self.assertTrue(sea)
        self.assertTrue(all('мир²' not in item[0] and 'мор¹' not in item[0] for item in sea))
        self.assertFalse(opens('мир', 'море'))
        self.assertFalse(opens('мир', 'умирать'))
        self.assertTrue(opens('умирать', 'смерть'))
        self.assertTrue(opens('мир', 'мирный'))
        self.assertTrue(opens('море', 'морской'))
        self.assertFalse(opens('вода', 'водить'))
        chrism = assignment_of('миро')
        self.assertEqual(chrism['source'], 'SEMANTIC_ROOT_ASSIGNMENT')
        self.assertTrue(_has_sense_structure('миро', 'sense:chrism'))
        ambiguous = assignment_of('веризм')
        self.assertEqual(ambiguous['source'], 'UNRESOLVED')
        self.assertEqual(ambiguous['structures'], ())
        self.assertGreater(len(ambiguous['refused']), 1)
        self.assertFalse(opens('веризм', 'верить'))

    def test_compounds_keep_full_structures_only(self):
        from games.puzzles.censorly.lexical.match.rootbank import (
            assignment_of,
            provenance,
            structures_of,
        )
        from games.puzzles.censorly.lexical.senses import SEMANTIC_ROOT_ASSIGNMENTS, SENSES as _SENSE

        beauty = assignment_of('красивенький')
        self.assertEqual(beauty['source'], 'SEMANTIC_ROOT_ASSIGNMENT')
        self.assertTrue(_has_sense_structure('красивенький', 'sense:beauty'))
        self.assertTrue(opens('красивенький', 'красивый'))
        small = assignment_of('мелюзга')
        self.assertEqual(small['source'], 'SEMANTIC_ROOT_ASSIGNMENT')
        self.assertTrue(_has_sense_structure('мелюзга', 'sense:small'))
        animate = assignment_of('оживление')
        self.assertEqual(animate['source'], 'SEMANTIC_ROOT_ASSIGNMENT')
        self.assertTrue(_has_sense_structure('оживление', 'sense:animate'))
        self.assertTrue(opens('оживление', 'оживить'))
        for lemma, info in provenance().items():
            structs = structures_of(lemma)
            self.assertLessEqual(len(structs), 32, lemma)
            if info['source'] in ('UNRESOLVED', 'UNRESOLVED_TOO_AMBIGUOUS'):
                self.assertEqual(structs, (), lemma)
            token = (info['detail'] or '').split()[-1] if info['detail'] else ''
            if '+' not in token:
                continue
            parts = token.split('+')
            self.assertGreaterEqual(len(parts), 2)
            self.assertNotIn(info['source'], ('SEMANTIC_SPLIT', 'MANUAL_MULTI_READING'), lemma)
            if lemma in SEMANTIC_ROOT_ASSIGNMENTS:
                continue
            for item in structs:
                self.assertEqual(len(item), len(parts), lemma)
                self.assertFalse(any(part.startswith('sense:') for part in item), lemma)
            if lemma in _SENSE:
                for item in structs:
                    self.assertFalse(any(part in _SENSE[lemma] for part in item), lemma)

    def test_split_families_leave_no_bridge_lemma(self):
        from games.puzzles.censorly.lexical.senses import SENSES
        from games.puzzles.censorly.lexical.sources import KUZNETSOVA

        wanted = {
            'раж¹|раз¹', 'пас²', 'плач³|плес¹|плет|плот¹|плоч',
            'граб¹|греб|грес|гроб', 'мар³', 'прав', 'вет¹|веч²|вещ²',
            'вед¹|веж|вежд¹|вест|вещ¹', 'сторон|стран', 'част¹|чащ¹',
            'слад|слажд|сласт|слащ|солаж|солод|солож|солощ', 'трав',
            'клюк¹|ключ¹|клюш',
            'гораж|город|горож|град¹|гражд', 'ряд|ряж¹', 'каж¹|кажд¹|каз¹',
            'де(j)|де', 'суд¹|суж|сужд', 'кла|клад|клаж|клас',
            'сад|саж|сажд|сед¹|сед|сес|сид|сиж¹|сяд',
            'дер|дерг|держ|дир|дор|дорог³|др', 'зна(j)',
            'вер²|верет²|верт|верч', 'тя|тяг|тяж|тяз',
            'мар²|мер²|мер|мир²|мор¹',
            'кат¹|кач¹', 'тач¹|тек|теч|ток¹|точ¹', 'рв|ров¹|ры', 'руб',
            'влач|влек|влеч|волак|волок|волоч', 'бог|бож', 'бед|бежд',
            'сл²|стел|стил|стл|стол', 'зар|зер|зир|зор|зр',
            'мерз|мораж|морож|мороз|мраз', 'вес¹|веш¹',
            'ле(j)|ли|ло(j)|ль²', 'рас|ращ|рос²|рощ', 'вяж|вяз²',
            'глас|глаш|голос', 'ступ¹',
            'ста(j)|сто(j)',
            'важ²|важд|вед²|вес²|вод¹|вож¹|вожд', 'мир¹', 'общ', 'один|одн',
            'серед|сред', 'дл|дол²', 'удар', 'рав|ров²', 'верх|верш¹',
            'гад²|гаж', 'тр¹', 'след|слеж',
        }
        # A lemma whose root reviewed_derived_roots.tsv sets has left its family.
        from games.puzzles.censorly.lexical.reviewed import DERIVED_ROOTS

        missing = []
        for lemma, _root, family in KUZNETSOVA.rows():
            if family in wanted and lemma not in SENSES and lemma not in DERIVED_ROOTS.data:
                missing.append(f'{family}:{lemma}')
        self.assertEqual(missing, [])


class LexicalGameplayTests(TestCase):
    """A guess changes masks through apply_guess."""

    BODY = (
        'Пчёлами полон улей. Пчелиный мёд сладок. Пчеловод работает. '
        'Медовый вкус рядом. Медоносный цветок. Белки лежат. '
        'Выходить рано. Три окна. Испарять воду. Странный случай. '
        'Матка пчелы. Университет открыт. Фотография ясна. Просто факт.'
    )

    def _task(self):
        from games.tests.test_censorly import _make_puzzle_task
        return _make_puzzle_task(title='Корзина', body=self.BODY)

    def _revealed(self, game, task, user):
        import json

        from games.models import ChainTaskState
        row = ChainTaskState.objects.get(
            task=task, game=game, game_mode='general',
            user=user, team=None, anon_key=None,
        )
        return set(json.loads(row.state).get('revealed_lemmas') or [])

    def _surfaces_for_ids(self, puzzle, ids):
        by_id = {
            tok['id']: tok
            for tok in (puzzle.get('title_tokens') or []) + (puzzle.get('body_tokens') or [])
        }
        return [fold(by_id[item].get('surface') or '') for item in ids]

    def _open_texts(self, result):
        from games.puzzles.censorly.lexical.core import fold
        return {
            fold(tok.get('text') or '')
            for tok in result['body_tokens']
            if tok.get('revealed') and tok.get('text')
        }

    def test_reported_sense_collisions_do_not_reveal_other_lemma_occurrences(self):
        from games.puzzles.censorly.play import apply_guess
        from games.tests.test_censorly import _make_puzzle_task

        for title, body, guess, closed_surfaces in (
            ('Microsoft', 'В 1975 году. Спустя пять лет. Полёт.', 'полет', {'году', 'лет'}),
            ('Доктор Ватсон', 'Знатный холостяк признаётся в ошибке.', 'признается', {'Знатный'}),
        ):
            with self.subTest(title=title):
                game, task, _hash, puzzle = _make_puzzle_task(title=title, body=body)
                closed_ids = {
                    t['id'] for t in puzzle['body_tokens'] if t['surface'] in closed_surfaces
                }
                result = apply_guess(game=game, task=task, word=guess, anon_key='sense-reports')
                self.assertTrue(result['guesses'][-1]['token_ids'])
                for token in result['body_tokens']:
                    if token['id'] in closed_ids:
                        self.assertFalse(token['revealed'])
                        self.assertNotIn('text', token)

    @override_settings(CENSORLY_OPEN_PRONOUNS=True)
    def test_watson_coma_rebuilds_old_snapshot_and_accepts_exact_guess(self):
        from games.puzzles.censorly.ids import CENSORLY_SPLITTER_VERSION, CENSORLY_TAGS_KEY
        from games.puzzles.censorly.play import apply_guess, get_play_state
        from games.tests.test_censorly import _make_puzzle_task

        game, task, _hash, puzzle = _make_puzzle_task(
            title='Доктор Ватсон',
            body='Холмс знает, кому доверять. Ватсон впадает в кому.',
        )
        pronoun, noun = [t for t in puzzle['body_tokens'] if t['surface'] == 'кому']
        noun['lemma'] = 'кто'
        noun.pop('initially_open')
        noun.pop('context_reading')
        puzzle['splitter_version'] = CENSORLY_SPLITTER_VERSION - 1
        task.tags = {CENSORLY_TAGS_KEY: puzzle}
        task.save(update_fields=['tags'])
        actor = {'game': game, 'task': task, 'anon_key': 'watson-coma'}

        before = get_play_state(**actor)
        by_id = {t['id']: t for t in before['body_tokens']}
        self.assertTrue(by_id[pronoun['id']]['revealed'])
        self.assertFalse(by_id[noun['id']]['revealed'])

        result = apply_guess(**actor, word='кому')
        self.assertNotEqual(result['status'], 'initially_open')
        self.assertEqual(result['guesses'][-1]['token_ids'], [noun['id']])
        by_id = {t['id']: t for t in result['body_tokens']}
        self.assertTrue(by_id[noun['id']]['revealed'])

    def test_flag_on_updates_state_and_masks(self):

        from games.puzzles.censorly.play import apply_guess, get_play_state
        from games.puzzles.censorly.text.normalize import lemma_of
        game, task, _hash, puzzle = self._task()
        user = User.objects.create_user('cz_lex_on', password='x')
        before = get_play_state(game=game, task=task, user=user)
        opened = self._open_texts(before)
        self.assertIn(fold('просто'), opened)
        bee = apply_guess(game=game, task=task, word='пчела', user=user)
        self.assertEqual(
            self._surfaces_for_ids(puzzle, bee['guesses'][-1]['token_ids']),
            [fold('Пчёлами'), fold('Пчелиный'), fold('пчелы')],
        )
        texts = self._open_texts(bee)
        self.assertIn(fold('пчёлами'), texts)
        self.assertIn(fold('пчелиный'), texts)
        self.assertNotIn(fold('пчеловод'), texts)
        from games.models import StatisticsEvent
        logged = StatisticsEvent.objects.get(
            kind=StatisticsEvent.KIND_CENSORLY_LEXICAL_GUESS,
            payload__guess='пчела',
        )
        opened = {fold(item['lemma']) for item in logged.payload['opened']}
        rejected = {
            (fold(item['lemma']), item['reason'])
            for item in logged.payload['rejected']
        }
        self.assertIn(fold('пчелиный'), opened)
        self.assertIn(fold('пчела'), opened)
        self.assertNotIn(fold('пчеловод'), opened)
        self.assertNotIn(fold('пчеловод'), {lemma for lemma, _reason in rejected})
        honey = apply_guess(game=game, task=task, word='мёд', user=user)
        honey_texts = self._open_texts(honey)
        self.assertIn(fold('медовый'), honey_texts)
        self.assertNotIn(fold('медоносный'), honey_texts)
        protein = apply_guess(game=game, task=task, word='белок', user=user)
        self.assertIn(fold('белки'), self._open_texts(protein))
        squirrel = apply_guess(game=game, task=task, word='белка', user=user)
        self.assertIn(fold('белки'), self._open_texts(squirrel))
        walk = apply_guess(game=game, task=task, word='ходить', user=user)
        # Entry and exit are their own senses (audit 2026-12-15).
        self.assertNotIn(fold('выходить'), self._open_texts(walk))
        triple = apply_guess(game=game, task=task, word='третий', user=user)
        self.assertIn(fold('три'), self._open_texts(triple))
        steam = apply_guess(game=game, task=task, word='пара', user=user)
        self.assertNotIn(fold('испарять'), self._open_texts(steam))
        country = apply_guess(game=game, task=task, word='страна', user=user)
        self.assertNotIn(fold('странный'), self._open_texts(country))
        mother = apply_guess(game=game, task=task, word='мать', user=user)
        self.assertNotIn(fold('матка'), self._open_texts(mother))
        alias = apply_guess(game=game, task=task, word='универ', user=user)
        self.assertIn(fold('университет'), self._open_texts(alias))
        photo = apply_guess(game=game, task=task, word='фото', user=user)
        self.assertIn(fold('фотография'), self._open_texts(photo))
        revealed = self._revealed(game, task, user)
        self.assertIn(lemma_of('пчелиный'), revealed)
        self.assertNotIn(lemma_of('пчеловод'), revealed)

    def test_flag_on_rejects_words_that_are_rendered_open(self):

        from games.models import ChainTaskState
        from games.puzzles.censorly.play import apply_guess

        game, task, _hash, _puzzle = self._task()
        user = User.objects.create_user('cz_lex_initially_open', password='x')
        result = apply_guess(game=game, task=task, word='просто', user=user)

        self.assertEqual(result['status'], 'initially_open')
        self.assertEqual(result['guess_word'], 'просто')
        self.assertEqual(result['attempts'], 0)
        self.assertFalse(ChainTaskState.objects.filter(task=task, user=user).exists())

    def test_mir_does_not_reveal_sea(self):

        from games.puzzles.censorly.play import apply_guess
        from games.tests.test_censorly import _make_puzzle_task

        game, task, _hash, _puzzle = _make_puzzle_task(
            title='Корзина',
            body='Море шумит. Мирный договор. Умереть рано.',
        )
        user = User.objects.create_user('cz_mir', password='x')
        sea = apply_guess(game=game, task=task, word='мир', user=user)
        texts = self._open_texts(sea)
        self.assertIn(fold('мирный'), texts)
        self.assertNotIn(fold('море'), texts)
        self.assertNotIn(fold('умереть'), texts)
        death = apply_guess(game=game, task=task, word='умирать', user=user)
        self.assertIn(fold('умереть'), self._open_texts(death))


class ReviewedHomonymClusterTests(SimpleTestCase):
    def test_card_construction_and_measure_sense_boundaries(self):
        for guess, target in (
            ('картина', 'карты'),
            ('орудие', 'сооружений'),
            ('мера', 'непреднамеренно'),
            ('карточка', 'картинка'),
            ('карта', 'картежник'),
            ('оборудование', 'орудие'),
            ('оборудование', 'сооружение'),
            ('намерение', 'намерить'),
            ('пример', 'примерка'),
            ('мера', 'например'),
            ('мера', 'умеренность'),
            ('размер', 'размеренность'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
                self.assertFalse(opens(target, guess))
                self.assertFalse(matching_lemmas(tokenize_text(target), guess))

        for left, right in (
            ('карта', 'карточный'),
            ('картина', 'картинка'),
            ('картежник', 'картежный'),
            ('орудие', 'орудийный'),
            ('оборудование', 'переоборудовать'),
            ('сооружений', 'соорудить'),
            ('намерение', 'преднамеренный'),
            ('преднамеренный', 'непреднамеренно'),
            ('мера', 'намерить'),
            ('мера', 'измерение'),
            ('пример', 'беспримерный'),
            ('примерка', 'примерять'),
            ('умеренность', 'умерить'),
            ('размеренность', 'размеренный'),
        ):
            with self.subTest(left=left, right=right):
                self.assertTrue(opens(left, right))
                self.assertTrue(opens(right, left))

        # Service words are initially open and bypass ordinary matching.
        self.assertTrue(initially_open('например'))
        self.assertTrue(_has_sense_structure('например', 'sense:example'))

    def test_killing_aspect_pair_opens_in_both_directions(self):
        for guess, target in (
            ('убил', 'убивает'),
            ('убить', 'убивать'),
            ('убитый', 'убивать'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertEqual(explain(guess, target), 'root')
                self.assertEqual(explain(target, guess), 'root')
                tokens = tokenize_text(target)
                self.assertIn('убивать', matching_lemmas(tokens, guess))

        for word in ('бить', 'бой'):
            self.assertFalse(opens(word, 'убивает'))
            self.assertFalse(opens('убивает', word))

    def test_troy_article_candidates_keep_names_and_separate_other_senses(self):
        from games.puzzles.censorly.lexical.semantics import explain
        from games.puzzles.censorly.text.tokenize import all_tokens, build_puzzle_payload

        payload = build_puzzle_payload(
            wiki_title='Проверка статьи о Трое',
            body_text=(
                'Троя была у моря. К западу пришел упадок. '
                'Правило отличалось от правления. Мора у моря. '
                'Вмещало местные поселения. Возведены перевод и вывод.'
            ),
        )
        tokens = all_tokens(payload)
        for guess, closed_lemma in (
            ('западу', 'упадок'),
            ('правило', 'правление'),
            ('мора', 'море'),
            ('вмещало', 'место'),
            ('вмещало', 'местный'),
            ('возведены', 'перевод'),
            ('возведены', 'вывод'),
        ):
            self.assertNotIn(closed_lemma, matching_lemmas(tokens, guess), guess)

        # This is a useful proper-name connection in this article, so keep it.
        self.assertEqual(explain('троя', 'троянец'), 'root')
        self.assertTrue(_has_sense_structure('троянец', 'sense:review_troy'))
        for lemma, sense in (
            ('вмещать', 'sense:containment'), ('место', 'sense:location'),
            ('возвести', 'sense:erection'), ('перевод', 'sense:translation'),
            ('вывод', 'sense:deduction_output'), ('приводить', 'sense:bring'),
        ):
            self.assertTrue(_has_sense_structure(lemma, sense))

    def test_silver_article_root_collisions_are_split_or_context_filtered(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER
        from games.puzzles.censorly.text.tokenize import all_tokens, build_puzzle_payload

        payload = build_puzzle_payload(
            wiki_title='Проверка кластеров серебра',
            body_text=(
                'Вместе место. Есть объем. Всей поверхности сей металл. '
                'Источник течение. Выключатель заключаются исключением. '
                'Использование полезных веществ. Вредности повреждения.'
            ),
        )
        tokens = all_tokens(payload)
        for guess, closed_lemma in (
            ('вместе', 'место'),
            ('есть', 'объем'),
            ('сей', 'весь'),
            ('течение', 'источник'),
            ('выключатель', 'заключаться'),
            ('выключатель', 'исключение'),
            ('включиться', 'исключение'),
            ('включать', 'исключение'),
            ('вредность', 'повреждение'),
        ):
            self.assertNotIn(closed_lemma, matching_lemmas(tokens, guess), guess)

        for lemma, sense in (
            ('вместе', 'sense:together'), ('место', 'sense:location'),
            ('источник', 'sense:source_origin'), ('течение', 'sense:flow'),
            ('выключатель', 'sense:switching'), ('заключаться', 'sense:conclusion'),
            ('использование', 'sense:review_use'), ('полезный', 'sense:review_utility'),
            ('вредность', 'sense:review_harm'), ('повреждение', 'sense:review_physical_damage'),
        ):
            self.assertTrue(_has_sense_structure(lemma, sense))

        for guess, target in (
            ('вместе', 'совместный'),
            # место and местный are separate senses since complaint #541.
            ('место', 'местечко'),
            ('местный', 'местность'),
            ('источник', 'исток'),
            ('включать', 'выключить'),
            ('исключать', 'исключение'),
            ('использование', 'использовать'),
            ('полезный', 'полезность'),
            ('вредность', 'вредный'),
            ('повреждение', 'повредить'),
        ):
            self.assertEqual(
                MATCHER.relation(ANALYZER.guess(guess), ANALYZER.target(target)),
                'root',
                f'{guess} / {target} should remain connected within its cluster',
            )

    def test_reported_article_words_follow_reviewed_sense_clusters(self):
        from games.puzzles.censorly.lexical.match.rootbank import structures_of
        from games.puzzles.censorly.text.tokenize import all_tokens, build_puzzle_payload

        payload = build_puzzle_payload(
            wiki_title='Проверка жалоб на матчинг',
            body_text=(
                'В основном занимался делом. Она использовалась. '
                'По выручке судили.'
            ),
        )
        tokens = all_tokens(payload)
        for guess, target_lemma in (
            ('основать', 'основное'),
            ('снять', 'заниматься'),
            ('руки', 'выручка'),
        ):
            with self.subTest(guess=guess, target=target_lemma):
                self.assertNotIn(target_lemma, matching_lemmas(tokens, guess))
        # Audit 2026-12-15: using is not usefulness.
        self.assertNotIn('использоваться', matching_lemmas(tokens, 'польза'))

        for left, right in (
            ('основа', 'основать'),
            ('основной', 'основный'),
            ('заниматься', 'занятие'),
            ('снять', 'снимать'),
            ('пользоваться', 'использоваться'),
            ('рука', 'ручка'),
            ('выручка', 'недовыручка'),
            ('выручить', 'выручать'),
        ):
            with self.subTest(left=left, right=right):
                self.assertTrue(opens(left, right))
                self.assertTrue(opens(right, left))

        self.assertNotEqual(structures_of('выручка'), structures_of('рука'))
        self.assertNotEqual(structures_of('основной'), structures_of('основать'))

    def test_coral_reports_open_without_merging_neighboring_senses(self):
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        for guess, target in (
            ('Бывает', 'было'),
            ('Основа', 'основном'),
            ('Состав', 'состоят'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(matching_lemmas(tokenize_text(target), guess))

        self.assertFalse(matching_lemmas(tokenize_text('основном'), 'основать'))
        self.assertFalse(matching_lemmas(tokenize_text('состояние'), 'состав'))

    def test_reported_pour_settle_and_conduct_senses_are_split(self):
        for guess, target in (
            ('слияние', 'полей'),
            ('село', 'переселившим'),
            ('село', 'поселились'),
            ('проводимой', 'Повести'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))

        for left, right in (
            ('село', 'поселиться'),
            ('поселиться', 'переселить'),
            ('поселиться', 'население'),
            ('лить', 'слияние'),
            ('лить', 'литье'),
            ('лить', 'сливки'),
            ('лить', 'залив'),
            ('лить', 'прилив'),
            ('вести', 'провести'),
            ('вести', 'проводник'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

        for left, right in (
            ('село', 'сельский'),
            ('село', 'поселок'),
            ('поселиться', 'поселение'),
            ('переселить', 'переселенец'),
            ('лить', 'полить'),
            ('слияние', 'слиться'),
            ('слить', 'полить'),
            ('литье', 'слиток'),
            ('сливки', 'сливочный'),
            ('залив', 'пролив'),
            ('прилив', 'отлив'),
            ('провести', 'проводник'),
            ('проводить', 'провожать'),
            ('вести', 'повести'),
        ):
            with self.subTest(left=left, right=right):
                self.assertEqual(explain(left, right), 'root')
                self.assertEqual(explain(right, left), 'root')

    def test_reported_taste_side_sight_and_prefixed_conduct_senses_are_split(self):
        # Complaints 386, 390, 391, 392, 393.
        for guess, target in (
            ('вкусных', 'закуски'),
            ('вид', 'невидимым'),
            ('разведут', 'привела'),
            ('стороне', 'устранения'),
            ('вареный', 'вареникам'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))

        for left, right in (
            ('вкус', 'кушать'),
            ('сторонник', 'отстранить'),
            ('привести', 'отвести'),
            ('завести', 'свести'),
            ('вести', 'развести'),
            ('зависть', 'ненависть'),
            ('завидеть', 'завидовать'),
            ('навидаться', 'ненавидеть'),
            ('провод', 'провести'),
            ('проводимость', 'провести'),
            ('варенье', 'вареник'),
            ('варить', 'варенье'),
            ('сварка', 'варить'),
            ('переварить', 'варить'),
            ('заваруха', 'заварить'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

        for left, right in (
            ('вкус', 'привкус'),
            ('кушать', 'закуска'),
            ('устранить', 'отстранить'),
            ('сторона', 'посторонний'),
            ('видимый', 'невидимый'),
            ('невидимый', 'невидимка'),
            ('вид', 'подвид'),
            ('вести', 'привести'),
            ('водить', 'приводить'),
            ('вести', 'завести'),
            ('развести', 'развод'),
            ('привести', 'привод'),
            ('зависть', 'завидовать'),
            ('ненависть', 'возненавидеть'),
            ('завидеть', 'видеть'),
            ('завиднеться', 'виднеться'),
            ('провод', 'проводник'),
            ('проводить', 'проводимость'),
            ('провести', 'проводить'),
            ('варить', 'вареный'),
            ('варить', 'отвар'),
            ('сварка', 'приварить'),
            ('переварить', 'несварение'),
            ('заваруха', 'заварушка'),
        ):
            with self.subTest(left=left, right=right):
                self.assertEqual(explain(left, right), 'root')
                self.assertEqual(explain(right, left), 'root')

    def test_reported_explosion_surface_apart_exactness_and_lessening_senses_are_split(self):
        # Complaints 399-411 (Онежское озеро).
        for guess, target in (
            ('точка', 'Точное'),
            ('менее', 'уменьшительно'),
            ('поверхность', 'Верхне'),
            ('разные', 'разрозненными'),
            ('взрыв', 'обрывов'),
            ('взрыв', 'обрывающиеся'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))

        for left, right in (
            ('взорвать', 'оборвать'),
            ('подрыв', 'порвать'),
            ('поверхность', 'вершина'),
            ('разный', 'врозь'),
            ('разве', 'разница'),
            ('точка', 'точный'),
            ('точка', 'уточнить'),
            ('менее', 'уменьшить'),
            ('уменьшить', 'преуменьшить'),
            ('уменьшительный', 'уменьшить'),
            ('меньшевик', 'меньшинство'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

        for left, right in (
            ('взрыв', 'взрывчатка'),
            ('подрывник', 'взорвать'),
            ('обрыв', 'оборвать'),
            ('поверхность', 'поверхностный'),
            ('верх', 'верхний'),
            ('рвать', 'взрыв'),
            ('рвать', 'обрыв'),
            ('разница', 'разный'),
            ('врозь', 'разрозненный'),
            ('порознь', 'врозь'),
            ('точка', 'точечный'),
            ('точный', 'уточнить'),
            ('точно', 'точность'),
            ('менее', 'меньший'),
            ('уменьшить', 'уменьшение'),
            ('преуменьшить', 'приуменьшение'),
            ('меньшевик', 'меньшевистский'),
        ):
            with self.subTest(left=left, right=right):
                self.assertEqual(explain(left, right), 'root')
                self.assertEqual(explain(right, left), 'root')

    def test_reported_mermaid_and_mirror_senses_are_split(self):
        # Complaints 418-434 (Русалка, Зеркало).
        for guess, target in (
            ('сломать', 'преломления'),
            ('укол', 'осколки'),
            ('замок', 'мочку'),
            ('плохой', 'врасплох'),
            ('коньки', 'коня'),
            ('забрать', 'забирались'),
            ('забрать', 'забираются'),
            ('убийца', 'избили'),
            ('мнение', 'сомнение'),
            ('предание', 'давала'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))

        for left, right in (
            ('ломать', 'преломление'),
            ('колоть', 'околеть'),
            ('замыкание', 'мыкаться'),
            ('умыкать', 'смычка'),
            ('конь', 'конёк'),
            ('бить', 'убийство'),
            ('помнить', 'мнительный'),
            ('давать', 'предание'),
            ('забрать', 'добраться'),
            # Complaints 436-437: снова is again, повтор is repeating.
            ('новость', 'снова'),
            ('новый', 'вновь'),
            ('повтор', 'вторник'),
            ('повторить', 'вторичный'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

        for left, right in (
            ('колоть', 'укол'),
            ('колоть', 'осколок'),
            ('раскол', 'осколок'),
            ('замок', 'замыкание'),
            ('сомкнуть', 'примыкать'),
            ('мочка', 'мочковатый'),
            ('убить', 'убийца'),
            ('сомнение', 'несомненный'),
            ('мнение', 'мнить'),
            ('забраться', 'забираться'),
            ('снова', 'заново'),
            ('новый', 'новость'),
            ('повтор', 'неповторимый'),
            ('разбор', 'разобраться'),
            ('удалой', 'разудалый'),
            ('конь', 'конюшня'),
            ('преломление', 'преломлять'),
            ('ломать', 'перелом'),
            ('плохой', 'оплошность'),
        ):
            with self.subTest(left=left, right=right):
                self.assertEqual(explain(left, right), 'root')
                self.assertEqual(explain(right, left), 'root')
        # «выбираться» is also a passive of выбирать: константа должна выбираться.
        self.assertEqual(explain('выбор', 'выбираться'), 'root')

    def test_sense_coherence_sweep_splits(self):
        # 2026-12-09: Wiktionary «Родственные слова» split these families.
        for left, right in (
            ('попытка', 'опыт'),
            ('голубь', 'голубой'),
            ('скромный', 'кромка'),
            ('удобный', 'понадобиться'),
            ('повиноваться', 'вина'),
            ('присяга', 'посягательство'),
            ('препятствие', 'распятие'),
            ('пить', 'пир'),
            ('пить', 'пиявка'),
            ('постичь', 'достигнуть'),
            ('свергнуть', 'подвергаться'),
            ('извержение', 'подвергнуть'),
            ('приверженец', 'подвергнуться'),
            ('отчаяние', 'чай'),
            ('одолеть', 'доля'),
            ('переправа', 'направление'),
            ('кора', 'коричневый'),
            ('прочий', 'прочный'),
            ('прочь', 'прочный'),
            # User review of the sense_coherence queue.
            ('борьба', 'оборона'),
            ('воля', 'позволить'),
            ('неволя', 'позволять'),
            ('заряд', 'разряд'),
            ('клятва', 'проклятие'),
            ('ополчение', 'полк'),
            ('бездна', 'дно'),
            ('подонок', 'дно'),
            ('тень', 'оттенок'),
            ('полутень', 'оттенок'),
            ('товар', 'товарищ'),
            ('платье', 'полотно'),
            ('платье', 'платок'),
            ('кузнец', 'кузнечик'),
            ('чесать', 'чешуя'),
            ('проказа', 'исказить'),
            ('кратный', 'короткий'),
            ('выпуклый', 'пучок'),
            ('пучина', 'пучок'),
            ('погрешность', 'грех'),
            ('прах', 'порошок'),
            ('упрек', 'поперечный'),
            ('ухо', 'подушка'),
            ('ухо', 'внушительный'),
            ('шип', 'подшипник'),
            ('узник', 'узел'),
            ('маяк', 'маятник'),
            ('сечение', 'насекомое'),
            ('пресечь', 'пересечение'),
            ('жизнь', 'живот'),
            ('погода', 'погодить'),
            ('вязкий', 'связка'),
            ('вязкий', 'повязка'),
            ('копать', 'копыто'),
            ('чесать', 'чеснок'),
            ('дух', 'духовка'),
            ('дух', 'духовой'),
            ('носить', 'сношение'),
            ('день', 'обыденный'),
            ('прочий', 'прочить'),
            ('веселый', 'весло'),
            ('басня', 'обаяние'),
            ('нога', 'ноготь'),
            ('держать', 'дерн'),
            ('прясть', 'прядь'),
            ('шов', 'подошва'),
            ('борода', 'бородавка'),
            ('затвор', 'притворяться'),
            ('куст', 'кустарный'),
            ('спичка', 'спица'),
            ('мутный', 'возмущение'),
            ('смута', 'смущение'),
            ('смута', 'возмущение'),
            ('соха', 'посох'),
            ('ягода', 'ягодица'),
            ('бот', 'ботинок'),
            ('прямой', 'упрямый'),
            ('лук', 'лукавый'),
            ('май', 'майка'),
            ('наст', 'ненастье'),
            ('курица', 'курок'),
            ('луг', 'лужицкий'),
            ('орать', 'оральный'),
            ('сплюснуть', 'плюсна'),
            ('грива', 'гривна'),
            ('мерзкий', 'промерзнуть'),
            ('целый', 'поцеловать'),
            ('держать', 'дерен'),
            ('купаться', 'покупать'),
            ('снабжение', 'бдительность'),
            ('венок', 'веник'),
            ('материк', 'матерый'),
            ('внутренний', 'утроба'),
            ('плечо', 'подоплека'),
            ('боярин', 'боярышник'),
            ('зеленый', 'зелье'),
            ('кувшин', 'кувшинка'),
            ('топать', 'тапки'),
            ('хлопать', 'хлопья'),
            ('куст', 'кустарь'),
            ('запах', 'распахнуть'),
            ('потолок', 'дотла'),
            ('бубен', 'бубновый'),
            ('раскаяние', 'окаянный'),
            ('порхать', 'поршень'),
            ('стрекотать', 'подстрекать'),
            ('терпеть', 'терпкий'),
            ('тлеть', 'растление'),
            ('тлеть', 'тля'),
            ('крепкий', 'закрепостить'),
            ('переть', 'перила'),
            ('рубль', 'рубленый'),
            ('целый', 'бесцельный'),
            ('топать', 'топ'),
            ('очередь', 'учреждение'),
            ('нужно', 'вынудить'),
            ('нужно', 'нудный'),
            ('двор', 'дворец'),
            ('двор', 'дворянин'),
            ('двор', 'выдворить'),
            ('давление', 'подавить'),
            ('давить', 'удавка'),
            ('команда', 'командировка'),
            ('бежать', 'избежать'),
            ('купить', 'искупление'),
            ('лед', 'леденец'),
            ('луч', 'лучина'),
            ('игра', 'игристый'),
            ('город', 'град'),
            ('зрение', 'созреть'),
            ('заметать', 'заметка'),
            ('длина', 'долевой'),
            ('обман', 'манный'),
            ('течь', 'уточка'),
            ('топать', 'утопать'),
            ('форма', 'форменный'),
            ('великий', 'величать'),
            ('молодой', 'молодец'),
            ('школа', 'вышколить'),
            ('золото', 'золотуха'),
            ('золото', 'золотник'),
            ('дерево', 'одеревенеть'),
            ('кислый', 'кисель'),
            ('корень', 'коренастый'),
            ('бросить', 'броский'),
            ('против', 'противный'),
            ('торговать', 'заторжествовать'),
            ('язык', 'язычество'),
            ('край', 'краюха'),
            ('запретить', 'претить'),
            ('угроза', 'гроза'),
            ('клуб', 'клубника'),
            ('клуб', 'клубок'),
            ('груз', 'погружение'),
            ('ветер', 'ветреник'),
            ('ветер', 'ветрянка'),
            ('жара', 'жарить'),
            ('славянин', 'словак'),
            ('глаз', 'глазунья'),
            ('глаз', 'сглазить'),
            ('цепь', 'оцепенеть'),
            ('копить', 'копна'),
            ('тайна', 'тать'),
            ('пояс', 'поясница'),
            ('тесный', 'стесняться'),
            ('касаться', 'неукоснительный'),
            ('зуб', 'зубрить'),
            ('зубр', 'зубрить'),
            ('серебро', 'бессребреник'),
            ('мозг', 'размозжить'),
            ('крыло', 'крыльцо'),
            ('будить', 'возбудить'),
            ('будить', 'побудить'),
            ('сок', 'сочельник'),
            ('мост', 'вымостить'),
            ('мост', 'примоститься'),
            ('мыть', 'взмывать'),
            ('гость', 'погост'),
            ('ревность', 'соревнование'),
            ('ревность', 'ревностный'),
            ('плен', 'пленительный'),
            ('масло', 'маслина'),
            ('масло', 'масленица'),
            ('песок', 'пескарь'),
            ('череп', 'черепаха'),
            ('череп', 'черепица'),
            ('снег', 'снегирь'),
            ('белый', 'белуга'),
            ('белый', 'белуха'),
            ('вещать', 'увещевать'),
            ('вильнуть', 'извилистый'),
            ('вильнуть', 'развилка'),
            ('извилина', 'развилка'),
            ('отвращение', 'предотвратить'),
            ('держать', 'дерьмо'),
            ('кара', 'безукоризненный'),
            ('крыж', 'крыжовник'),
            ('лютый', 'лютик'),
            ('писк', 'пищаль'),
            ('сан', 'осанка'),
            ('сопля', 'сопло'),
            ('смрад', 'смородина'),
            ('смердеть', 'смерд'),
            ('дым', 'вздымать'),
            ('изгой', 'гой'),
            ('задача', 'незадача'),
            ('спор', 'распорка'),
            ('стрекотать', 'стрекоза'),
            ('мягкий', 'мякина'),
            ('нахал', 'подхалим'),
            ('нахал', 'холуй'),
            ('хруст', 'хрущ'),
            ('предварительный', 'проворный'),
            ('весна', 'веснушка'),
            ('винт', 'взвинченность'),
            ('гвоздь', 'гвоздика'),
            ('грядущий', 'нагрянуть'),
            ('вздох', 'подвздошный'),
            ('вдох', 'отдохнуть'),
            ('жерло', 'ожерелье'),
            ('колено', 'поколение'),
            ('кочан', 'кочка'),
            ('кочан', 'окоченеть'),
            ('разлука', 'случка'),
            ('гнуть', 'сгинуть'),
            ('город', 'загородить'),
            ('моча', 'мочалка'),
            ('мокрый', 'мокрица'),
            ('проникнуть', 'поникнуть'),
            ('блуждать', 'ублюдок'),
            ('прятать', 'опрятный'),
            ('рой', 'ринуться'),
            ('рой', 'рьяный'),
            ('стегать', 'застегнуть'),
            ('тошнота', 'истошный'),
            ('тошнота', 'дотошный'),
            ('шептать', 'шепелявить'),
            ('басня', 'баюкать'),
            ('боб', 'бобина'),
            ('белый', 'бельмо'),
            ('брать', 'пробор'),
            ('ворчать', 'ворковать'),
            ('держать', 'удирать'),
            ('вздор', 'задор'),
            ('держать', 'дерюга'),
            ('держать', 'задерновать'),
            ('дыхание', 'воздыхатель'),
            ('есть', 'въедливый'),
            ('день', 'денщик'),
            ('иначе', 'инок'),
            ('поквитаться', 'квитанция'),
            ('раскаяние', 'неприкаянный'),
            ('копать', 'копошиться'),
            ('клок', 'склока'),
            ('лизать', 'улизнуть'),
            ('люлька', 'улюлюкать'),
            ('мудрый', 'умудриться'),
            ('уныние', 'ныть'),
            ('ось', 'оселок'),
            ('кость', 'костяника'),
            ('пара', 'паровой'),
            ('пар', 'опарыш'),
            ('сплошной', 'плошка'),
            ('прочий', 'прок'),
            ('вспышка', 'пыхтеть'),
            ('вспышка', 'пышный'),
            ('свирель', 'свиристель'),
            ('свист', 'свищ'),
            ('семя', 'семенить'),
            ('слепой', 'слепень'),
            ('потеха', 'теша'),
            ('удочка', 'удила'),
            ('чураться', 'вычурный'),
            ('луна', 'лунатик'),
            ('истина', 'истец'),
            ('истина', 'неистовый'),
            ('устный', 'устье'),
            ('устный', 'наизусть'),
            ('смятение', 'мятеж'),
            ('смятение', 'безмятежный'),
            ('скала', 'оскал'),
            ('пузырь', 'пузо'),
            ('ухудшение', 'похудеть'),
            ('рог', 'рогатка'),
            ('совокупность', 'совокупление'),
            ('стена', 'застенок'),
            ('фигура', 'фигурировать'),
            ('струна', 'приструнить'),
            ('собака', 'насобачиться'),
            ('шея', 'перешеек'),
            ('нос', 'носок'),
            ('молитва', 'умолять'),
            ('молитва', 'неумолимый'),
            ('глухой', 'глухарь'),
            ('тело', 'тельняшка'),
            ('ловить', 'ловкий'),
            ('солнце', 'подсолнух'),
            ('князь', 'княженика'),
            ('клетка', 'клетчатка'),
            ('ядро', 'ядреный'),
            ('племя', 'племянник'),
            ('сеть', 'сетчатка'),
            ('машина', 'машинальный'),
            ('давно', 'подавно'),
            ('отверстие', 'верзила'),
            ('стараться', 'старатель'),
            ('коза', 'козявка'),
            ('коза', 'козлы'),
            ('кривой', 'кривичи'),
            ('глагол', 'разглагольствовать'),
            ('волк', 'волчок'),
            ('волк', 'волчанка'),
            ('клей', 'клеенка'),
            ('столб', 'столбняк'),
            ('столб', 'остолбенеть'),
            ('котел', 'котлован'),
            ('котел', 'котловина'),
            ('мешок', 'мех'),
            ('сосать', 'сосулька'),
            ('бремя', 'беременность'),
            ('благо', 'блаженство'),
            ('благо', 'поблажка'),
            ('благо', 'блажь'),
            ('свежий', 'освежевать'),
            ('шелк', 'шелковица'),
            ('хвост', 'расчихвостить'),
            ('хвост', 'прохвост'),
            ('обезьяна', 'обезьянничать'),
            ('слизь', 'слизнуть'),
            ('король', 'королек'),
            ('обитать', 'обитель'),
            ('хребет', 'захребетник'),
            ('орел', 'орлянка'),
            ('орел', 'орляк'),
            ('рот', 'артачиться'),
            ('куда', 'никудышный'),
            ('клин', 'клинок'),
            ('овца', 'овчарка'),
            ('шляпа', 'прошляпить'),
            ('тесать', 'утес'),
            ('щербина', 'ущерб'),
            ('скрип', 'скрипка'),
            ('беседа', 'беседка'),
            ('мазать', 'помазанник'),
            ('мазать', 'смазливый'),
            ('язва', 'уязвимый'),
            ('язва', 'язвительный'),
            ('сиять', 'сиятельство'),
            ('скорбь', 'оскорбление'),
            ('капля', 'кануть'),
            ('тыл', 'затылок'),
            ('бояться', 'небось'),
            ('трясти', 'трясина'),
            ('губа', 'губчатый'),
            ('забастовка', 'баста'),
            ('лоб', 'лобок'),
            ('шкура', 'шкурник'),
            ('очарование', 'разочарование'),
            ('дуть', 'дуло'),
            ('дуть', 'дуться'),
            ('небо', 'небный'),
            ('храм', 'хоромы'),
            ('палата', 'палатка'),
            ('палата', 'полати'),
            ('недра', 'внедрение'),
            ('кукла', 'окуклиться'),
            ('чума', 'очуметь'),
            ('луб', 'палуба'),
            ('луб', 'опалубка'),
            ('клещ', 'клещевина'),
            ('угнетать', 'нагнетать'),
            ('пес', 'песец'),
            ('перст', 'перчатка'),
            ('перст', 'наперсток'),
            ('перст', 'перстень'),
            ('роса', 'орошение'),
            ('мак', 'макушка'),
            ('горло', 'горлица'),
            ('намек', 'смекалка'),
            ('кулачный', 'раскулачить'),
            ('броня', 'забронировать'),
            ('молва', 'помолвка'),
            ('молва', 'размолвка'),
            ('приют', 'уютный'),
            ('шипеть', 'шиповник'),
            ('скважина', 'насквозь'),
            ('туловище', 'сутулый'),
            ('рать', 'ратовать'),
            ('борщ', 'переборщить'),
            ('борщ', 'борщевик'),
            ('пена', 'пеночка'),
            ('миндаль', 'миндальничать'),
            ('щель', 'прощелыга'),
            ('ковер', 'коверный'),
            ('рыжий', 'рыжик'),
            ('зола', 'золушка'),
            ('штат', 'штатский'),
            ('потом', 'потомок'),
            ('этаж', 'этажерка'),
            ('зенит', 'зенитка'),
            ('бор', 'боровик'),
            ('заклинание', 'проклинать'),
            ('гряда', 'грядка'),
            ('муравей', 'мурашка'),
            ('мошенник', 'мошонка'),
            ('завтра', 'завтрак'),
            ('еж', 'ежевика'),
            ('еж', 'съежиться'),
            ('малина', 'малиновка'),
            ('горб', 'горбуша'),
            ('тиски', 'натиск'),
            ('цыган', 'выцыганить'),
            ('рожь', 'ржанка'),
            ('томиться', 'утомление'),
            ('бархат', 'бархатцы'),
            ('пень', 'опенок'),
            ('скудный', 'паскудный'),
            ('лепить', 'облепиха'),
            ('лепить', 'лепешка'),
            ('рысь', 'рыскать'),
            ('масть', 'маститый'),
            ('масть', 'умастить'),
            ('радуга', 'радужка'),
            ('слюна', 'слюнтяй'),
            ('перси', 'наперсник'),
            ('возмездие', 'безвозмездный'),
            ('квас', 'квасцы'),
            ('рябь', 'рябина'),
            ('рябь', 'рябчик'),
            ('хрусталь', 'хрусталик'),
            ('будущий', 'незабудка'),
            ('полый', 'полынья'),
            ('камка', 'камчатка'),
            ('капуста', 'капустник'),
            ('труп', 'струп'),
            ('опричнина', 'опричь'),
            ('таможня', 'тамга'),
            ('дама', 'дамка'),
            ('буча', 'взбучка'),
            ('хрупкий', 'хрупать'),
            ('багровый', 'багор'),
            ('багровый', 'сбагрить'),
            ('лоск', 'лощина'),
            ('цапать', 'цапля'),
            ('стремя', 'стремянка'),
            ('конопля', 'конопатый'),
            ('застрять', 'встревать'),
            ('пупок', 'пупырчатый'),
            ('босой', 'босяк'),
            ('туз', 'тузить'),
            ('холостой', 'выхолостить'),
            ('трапеза', 'затрапезный'),
            ('исподний', 'преисподняя'),
            ('ничей', 'никчемный'),
            ('темя', 'втемяшить'),
            ('шесть', 'шестерня'),
            ('базар', 'разбазарить'),
            ('тулья', 'втулка'),
            ('тулья', 'притулиться'),
            ('укротить', 'кроткий'),
            ('зуд', 'подзуживать'),
            ('булава', 'булавка'),
            ('барин', 'барышня'),
            ('барин', 'барщина'),
            ('перл', 'перловка'),
            ('стужа', 'студень'),
            ('стужа', 'простуда'),
            ('осина', 'подосиновик'),
            ('шпага', 'шпажник'),
            ('плащ', 'плащаница'),
            ('пай', 'паек'),
            ('досуг', 'удосужиться'),
            ('гораздо', 'угораздить'),
            ('полова', 'плева'),
            ('чадо', 'исчадие'),
            ('злак', 'злачный'),
            ('застенчивый', 'стень'),
            ('дюжина', 'недюжинность'),
            ('лепота', 'нелепый'),
            ('черемуха', 'черемша'),
            ('халат', 'халатность'),
            ('волынка', 'волынить'),
            ('сорочка', 'сорока'),
            ('лаять', 'лайковый'),
            ('чирикать', 'чирок'),
            ('сорочка', 'сорока'),
            ('зябнуть', 'зяблик'),
            ('зябнуть', 'прозябать'),
            ('икота', 'заика'),
            ('латать', 'латы'),
            ('стог', 'стожар'),
            ('чрево', 'чреватый'),
            ('чрево', 'черевики'),
            ('сивый', 'сивуч'),
            ('сивый', 'сивуха'),
            ('шик', 'шикнуть'),
            ('вереница', 'вериги'),
            ('колпак', 'околпачить'),
            ('озноб', 'зазноба'),
            ('чело', 'челка'),
            ('остервенение', 'стервятник'),
            ('остервенение', 'стерва'),
            ('плаха', 'плашмя'),
            ('ряса', 'ряска'),
            ('воздымать', 'надменный'),
            ('кавычка', 'закавыка'),
            ('свита', 'свитка'),
            ('гиль', 'изгиляться'),
            ('чечет', 'чечетка'),
            ('шабаш', 'бесшабашный'),
            ('бирюк', 'бирюч'),
            ('бирюк', 'бирючина'),
            ('дребезжать', 'вдребезги'),
            ('полыхать', 'всполошиться'),
            ('огузок', 'подгузник'),
            ('окорок', 'карачки'),
            ('рожа', 'нарожать'),
            ('рожа', 'рожистый'),
            ('хмурый', 'охмурять'),
            ('хлыст', 'хлыстовский'),
            ('хлыст', 'хлыщ'),
            ('рогожа', 'рогоз'),
            ('сито', 'ситниковый'),
            ('бортник', 'забортный'),
            ('ерш', 'взъерошенный'),
            ('лопнуть', 'слопать'),
            ('канюк', 'канючить'),
            ('балда', 'набалдашник'),
            ('дыбом', 'дыба'),
            ('кадык', 'закадычный'),
            ('кокнуть', 'кокошник'),
            ('крынка', 'криница'),
            ('соловый', 'осоловеть'),
            ('стезя', 'настежь'),
            ('строп', 'стропило'),
            ('цыпочки', 'цыпки'),
            ('белена', 'взбелениться'),
            ('гомон', 'угомонить'),
            ('драп', 'драпать'),
            ('копер', 'закоперщик'),
            ('лобызать', 'лебезить'),
            ('брыжи', 'брыжейка'),
            ('тугой', 'тужить'),
            ('тюря', 'втюриться'),
            ('корчевать', 'корчи'),
            ('скулить', 'скулистый'),
            ('авось', 'авоська'),
            ('брюзжать', 'обрюзгший'),
            ('дрючок', 'удрученный'),
            ('лепетать', 'улепетывать'),
            ('тяпка', 'растяпа'),
            ('ухать', 'ухарь'),
            ('ухаб', 'похабный'),
            ('спорый', 'спорынья'),
            ('стряпать', 'стряпчий'),
            ('пикать', 'пичуга'),
            ('штука', 'подштукатуриваться'),
            ('блесна', 'блеснуть'),
            ('прочесть', 'честь'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

        for left, right in (
            ('опыт', 'испытание'),
            ('испытание', 'попытка'),
            ('попытка', 'пытаться'),
            ('голубь', 'голубка'),
            ('голубой', 'голубизна'),
            ('надобность', 'понадобиться'),
            ('вина', 'виновный'),
            ('присяга', 'присяжный'),
            ('пир', 'пиршество'),
            ('пить', 'напиток'),
            ('достижение', 'достичь'),
            ('свержение', 'свергнуть'),
            ('отчаяние', 'отчаянный'),
            ('одолеть', 'преодолеть'),
            ('доля', 'долька'),
            ('направить', 'отправиться'),
            ('кора', 'корка'),
            ('корица', 'коричневый'),
            ('прочный', 'упрочить'),
            ('оборона', 'оборонительный'),
            ('позволить', 'дозволить'),
            ('воля', 'вольный'),
            ('разрядка', 'разрядить'),
            ('клятва', 'поклясться'),
            ('проклятие', 'проклятый'),
            ('полк', 'полковник'),
            ('дно', 'бездонный'),
            ('тень', 'тенистый'),
            ('товарищ', 'товарищество'),
            ('полотно', 'полотенце'),
            ('проказник', 'проказа'),
            ('прокаженный', 'проказа'),
            ('краткий', 'короткий'),
            ('выпуклый', 'выпучить'),
            ('грех', 'грешник'),
            ('порошок', 'порошковый'),
            ('упрек', 'безупречный'),
            ('рожать', 'нарожать'),
            ('ерш', 'ершистый'),
            ('борт', 'забортный'),
            ('корчиться', 'корчи'),
            ('скула', 'скулистый'),
            ('ухо', 'ушной'),
            ('узы', 'узник'),
            ('сечение', 'пересечение'),
            ('живот', 'животик'),
            ('связь', 'связка'),
            ('связать', 'повязка'),
            ('копыто', 'копытный'),
            ('чеснок', 'чесночный'),
            ('дух', 'духовный'),
            ('притворство', 'притвориться'),
            ('затворить', 'притворить'),
            ('возмутить', 'возмущение'),
            ('смутить', 'смущение'),
            ('борода', 'бородатый'),
            ('смута', 'смутьян'),
            ('упрямый', 'упрямство'),
            ('прямой', 'выпрямить'),
            ('лукавый', 'лукавство'),
            ('лук', 'лучник'),
            ('мороз', 'промерзнуть'),
            ('целовать', 'поцеловать'),
            ('купить', 'покупать'),
            ('купить', 'выкупать'),
            ('купаться', 'купальня'),
            ('вытоптать', 'вытаптывать'),
            ('кустарь', 'кустарный'),
            ('пахать', 'распахивать'),
            ('крепостной', 'закрепостить'),
            ('рубить', 'рубленый'),
            ('цель', 'бесцельный'),
            ('топать', 'топнуть'),
            ('учредить', 'учредитель'),
            ('принуждение', 'вынудить'),
            ('двор', 'дворник'),
            ('давить', 'давление'),
            ('бежать', 'побег'),
            ('купить', 'покупка'),
            ('град', 'градина'),
            ('зреть', 'созреть'),
            ('зреть', 'зрение'),
            ('заметить', 'заметка'),
            ('доля', 'долевой'),
            ('манка', 'манный'),
            ('утка', 'уточка'),
            ('утонуть', 'утопать'),
            ('великий', 'величие'),
            ('молодец', 'молодчина'),
            ('золото', 'позолота'),
            ('дерево', 'деревянный'),
            ('корень', 'коренной'),
            ('торжествовать', 'заторжествовать'),
            ('угроза', 'угрожать'),
            ('груз', 'погрузить'),
            ('погружение', 'погрузить'),
            ('ветер', 'ветреный'),
            ('ветреник', 'ветреный'),
            ('жарить', 'жареный'),
            ('жара', 'пожар'),
            ('зубрить', 'вызубрить'),
            ('зубрить', 'зазубрить'),
            ('зуб', 'зазубрина'),
            ('зуб', 'зазубрить'),
            ('будить', 'разбудить'),
            ('мост', 'мостик'),
            ('ревность', 'ревнивый'),
            ('череп', 'черепок'),
            ('вильнуть', 'увиливать'),
            ('предотвратить', 'неотвратимый'),
            ('отвращение', 'отвратительный'),
            ('отвратить', 'предотвратить'),
            ('отвратить', 'отвращение'),
            ('укор', 'безукоризненный'),
            ('сопеть', 'сопля'),
            ('смрад', 'смердеть'),
            ('опора', 'распорка'),
            ('винт', 'завинтить'),
            ('отдых', 'отдохнуть'),
            ('отдыхать', 'передохнуть'),
            ('гибель', 'сгинуть'),
            ('загораживать', 'загородить'),
            ('ограда', 'отгородить'),
            ('город', 'пригород'),
            ('гражданин', 'согражданин'),
            ('мочало', 'мочалка'),
            ('никнуть', 'поникнуть'),
            ('рой', 'роиться'),
            ('застегнуть', 'расстегнуть'),
            ('стегать', 'подстегнуть'),
            ('баюкать', 'убаюкать'),
            ('ворчать', 'ворчун'),
            ('удрать', 'удирать'),
            ('задор', 'задорный'),
            ('иной', 'иначе'),
            ('склока', 'склочник'),
            ('мудрый', 'умудренный'),
            ('ныть', 'нытик'),
            ('уныние', 'унылый'),
            ('пар', 'паровой'),
            ('прок', 'впрок'),
            ('пыхтеть', 'запыхаться'),
            ('пышный', 'пышка'),
            ('вспышка', 'вспыхнуть'),
            ('лунный', 'луна'),
            ('истина', 'истинный'),
            ('уста', 'устный'),
            ('мятеж', 'мятежник'),
            ('оскал', 'скалиться'),
            ('пузо', 'пузатый'),
            ('худой', 'похудеть'),
            ('худой', 'ухудшение'),
            ('рог', 'рогатый'),
            ('фигура', 'фигурка'),
            ('молитва', 'молиться'),
            ('ловкий', 'ловкость'),
            ('ловить', 'уловка'),
            ('солнце', 'солнечный'),
            ('племя', 'соплеменник'),
            ('отверстие', 'разверзнуться'),
            ('стараться', 'старательный'),
            ('волк', 'волчица'),
            ('столб', 'столбик'),
            ('мех', 'меховой'),
            ('бремя', 'обременить'),
            ('благо', 'благостный'),
            ('свежий', 'освежить'),
            ('хвост', 'прихвостень'),
            ('лизать', 'слизнуть'),
            ('слизь', 'слизистый'),
            ('обитать', 'обитатель'),
            ('орел', 'орлиный'),
            ('щербина', 'щербатый'),
            ('скрипка', 'скрипач'),
            ('скрип', 'скрипеть'),
            ('мазать', 'смазка'),
            ('язва', 'язвенный'),
            ('скорбь', 'скорбный'),
            ('оскорбление', 'оскорбить'),
            ('губа', 'губной'),
            ('губка', 'губчатый'),
            ('очарование', 'очаровать'),
            ('дуть', 'вздутие'),
            ('небо', 'небесный'),
            ('храм', 'храмовой'),
            ('палатка', 'палаточный'),
            ('внедрить', 'внедрение'),
            ('куколка', 'кукольный'),
            ('куколка', 'окуклиться'),
            ('чума', 'чумной'),
            ('луб', 'лубок'),
            ('угнетать', 'угнетение'),
            ('роса', 'росинка'),
            ('мак', 'маковый'),
            ('смекать', 'смекалка'),
            ('кулак', 'раскулачить'),
            ('кулак', 'кулачный'),
            ('бронировать', 'забронировать'),
            ('броня', 'броневик'),
            ('молва', 'молвить'),
            ('приют', 'приютить'),
            ('сутулый', 'сутулиться'),
            ('потомок', 'потомство'),
            ('мошенник', 'мошенничество'),
            ('завтра', 'завтрашний'),
            ('завтрак', 'позавтракать'),
            ('еж', 'ежик'),
            ('тиски', 'стиснуть'),
            ('утомление', 'утомительный'),
            ('томиться', 'томление'),
            ('скудный', 'оскудеть'),
            ('лепить', 'слепок'),
            ('рябь', 'рябой'),
            ('хрусталь', 'хрустальный'),
            ('полый', 'полость'),
            ('капуста', 'капустный'),
            ('труп', 'трупный'),
            ('опричнина', 'опричник'),
            ('дама', 'дамский'),
            ('хрупкий', 'хрупкость'),
            ('багор', 'багорщик'),
            ('лоск', 'лощеный'),
            ('цапать', 'сцапать'),
            ('застрять', 'застревать'),
            ('пупок', 'пуповина'),
            ('босой', 'босиком'),
            ('холостой', 'холостяк'),
            ('шестерня', 'шестеренка'),
            ('укротить', 'укротитель'),
            ('барин', 'барский'),
            ('стужа', 'студеный'),
            ('простуда', 'простудиться'),
            ('досуг', 'досужий'),
            ('злак', 'злаковый'),
            ('нелепый', 'нелепость'),
            ('халат', 'халатик'),
            ('лаять', 'лай'),
            ('чирикать', 'чириканье'),
            ('сорока', 'сорочий'),
            ('зябнуть', 'озябнуть'),
            ('икота', 'икать'),
            ('латать', 'залатать'),
            ('сивый', 'сивка'),
            ('шик', 'шикарный'),
            ('озноб', 'знобить'),
            ('ряса', 'подрясник'),
            ('кавычка', 'закавычить'),
            ('шикать', 'шикнуть'),
            ('рясковые', 'ряска'),
            ('сменить', 'смениться'),
            ('поменять', 'поменяться'),
            ('потреблять', 'потребляться'),
            ('истреблять', 'истребляться'),
            ('опорочить', 'опорочиться'),
            ('электризовать', 'электризоваться'),
            ('убрать', 'убраться'),
            ('убирать', 'убираться'),
            ('убрать', 'уборка'),
            ('разорвать', 'разорваться'),
            ('разрешить', 'разрешиться'),
            ('решить', 'разрешиться'),
            ('копошить', 'копошиться'),
            ('жалить', 'жалиться'),
            ('штукатурка', 'подштукатуриваться'),
            ('громоздкий', 'взгромождаться'),
            ('хватать', 'хватить'),
            ('добиваться', 'добиться'),
            ('совпадать', 'совпасть'),
            ('сравнивать', 'сравнить'),
            ('доверять', 'доверить'),
            ('сменивать', 'сменить'),
            ('потребить', 'потреблять'),
            ('представать', 'предстать'),
            ('заставать', 'застать'),
            ('пролегать', 'пролечь'),
            ('залегать', 'залечь'),
            ('расхищать', 'расхитить'),
            ('начищать', 'начистить'),
            ('подчищать', 'подчистить'),
            ('чистить', 'чистка'),
            ('навещать', 'наведаться'),
            ('подстерегать', 'подстеречь'),
            ('выпятить', 'выпячивать'),
            ('отпятить', 'отпячивать'),
            ('скидывать', 'скинуть'),
            ('прибегать', 'прибегнуть'),
            ('поучать', 'поучить'),
            ('блестеть', 'блеснуть'),
            ('прочесть', 'прочитывать'),
            ('прочесть', 'читать'),
            ('перечесть', 'перечитывать'),
            ('покачать', 'покачивать'),
            ('вычитать', 'вычитание'),
            ('подпятник', 'пятка'),
            ('перечесть', 'пересчитать'),
            ('сравнять', 'сравнивать'),
            ('прибегать', 'бегать'),
        ):
            with self.subTest(left=left, right=right):
                self.assertEqual(explain(left, right), 'root')
                self.assertEqual(explain(right, left), 'root')

        # Not split: промер is measuring, and «суда» in this article are ships.
        for guess, target in (
            ('измерениям', 'промера'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))

    def test_affected_families_keep_distinct_meanings_apart(self):
        closed_pairs = (
            ('основать', 'засновать'),
            ('заниматься', 'призанимать'),
            ('занятный', 'занятие'),
            ('заем', 'перенаем'),
            ('заем', 'заимка'),
            ('заимка', 'займище'),
            ('съемка', 'съемный'),
            ('рука', 'вручение'),
            ('вручную', 'вручение'),
            ('рука', 'поручительство'),
            ('рука', 'приручение'),
            ('рука', 'обручение'),
            ('поручик', 'поручительство'),
            ('выручить', 'выручка'),
        )
        for left, right in closed_pairs:
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

        connected_pairs = (
            ('сновать', 'засновать'),
            ('заниматься', 'подзаняться'),
            ('занятный', 'занятность'),
            ('нанять', 'перенаем'),
            ('заем', 'призанимать'),
            ('заем', 'перезанять'),
            ('снять', 'съемный'),
            ('съем', 'съемный'),
            ('вынуть', 'вынимать'),
            ('принятие', 'принять'),
            ('поем', 'пойма'),
            ('заимка', 'заимочный'),
            ('вручить', 'вручение'),
            ('рука', 'вручную'),
            ('поручить', 'поручительство'),
            ('приручить', 'приручение'),
            ('обручить', 'обручение'),
            ('поручик', 'подпоручик'),
            ('выручка', 'недовыручка'),
        )
        for left, right in connected_pairs:
            with self.subTest(left=left, right=right):
                self.assertEqual(explain(left, right), 'root')
                self.assertEqual(explain(right, left), 'root')

    def test_three_article_root_collisions_are_separated(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER
        from games.puzzles.censorly.lexical.match.rootbank import structures_of
        from games.puzzles.censorly.text.tokenize import all_tokens, build_puzzle_payload

        payload = build_puzzle_payload(
            wiki_title='Проверка корневых семейств',
            body_text='Будучи добыча. Стекла течение. Всего весьма.',
        )
        tokens = all_tokens(payload)
        for guess, closed_lemma in (
            ('будучи', 'добыча'),
            ('стекла', 'течение'),
            ('всего', 'весьма'),
        ):
            self.assertNotIn(closed_lemma, matching_lemmas(tokens, guess))

        for lemma, sense in (
            ('быть', 'sense:be'), ('добыча', 'sense:review_extraction'),
            ('стекло', 'sense:review_glass'), ('стечь', 'sense:flow'),
            ('весь', 'sense:review_whole'), ('весьма', 'sense:review_intensifier'),
        ):
            self.assertTrue(_has_sense_structure(lemma, sense))
        self.assertEqual(structures_of('всякий'), structures_of('всяческий'))

        for left, right in (
            ('добыча', 'добывать'),
            ('стекло', 'стеклянный'),
        ):
            self.assertTrue(
                MATCHER.relation(ANALYZER.guess(left), ANALYZER.target(right)),
                f'{left} / {right} should remain connected within its sense cluster',
            )

    def test_summer_is_separate_from_years(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        self.assertTrue(_has_sense_structure('лето', 'sense:review_summer'))
        self.assertTrue(_has_sense_structure('год', 'sense:review_year'))
        self.assertEqual(MATCHER.relation(ANALYZER.guess('ЛЕТО'), ANALYZER.target('ЛЕТ')), '')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('ЛЕТ'), ANALYZER.target('ЛЕТО')), '')
        self.assertTrue(MATCHER.relation(ANALYZER.guess('лето'), ANALYZER.target('летний')))

    def test_pust_family_keeps_wasteland_and_trifle_labels(self):
        from games.puzzles.censorly.lexical.reviewed import SENSE_RULES

        family = 'пуст²|пущ¹'
        self.assertEqual(
            SENSE_RULES.classify(family, 'пустыня'),
            'sense:review_wasteland',
        )
        self.assertEqual(
            SENSE_RULES.classify(family, 'пустяк'),
            'sense:review_trifle',
        )

    def test_reviewed_homonym_clusters_stay_apart(self):
        groups = (
            ('несколько', 'количество'),
            ('сколько', 'количественный'),
            ('питаются', 'воспитательный'),
            ('природа', 'родственник'),
            ('список', 'описание'),
            ('сложный', 'предполагают', 'выложенное', 'располагается'),
            ('взятка', 'сняты', 'преимущество', 'иметь', 'вынули'),
            ('налог', 'предложение', 'предположение', 'располагавший', 'положение'),
            ('перелетные', 'года'),
            ('конец', 'закон'),
            ('налог', 'обложка', 'приложение'),
            ('запад', 'нападение'),
            ('находится', 'похоже'),
            ('бой', 'убит'),
            ('дело', 'понедельник'),
            ('собрание', 'выбор'),
            ('Путин', 'путей'),
        )
        for group in groups:
            for index, left in enumerate(group):
                for right in group[index + 1:]:
                    self.assertFalse(opens(left, right), f'{left} / {right}')
                    self.assertFalse(opens(right, left), f'{right} / {left}')

    def test_article_false_positive_roots_stay_apart_in_runtime_matcher(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER
        from games.puzzles.censorly.text.tokenize import all_tokens, build_puzzle_payload

        payload = build_puzzle_payload(
            wiki_title='Проверка',
            body_text='Был была. Быть. Ш расширенный. Открытые покров. Образовать изображение.',
        )
        tokens = all_tokens(payload)
        opened_by_e = matching_lemmas(tokens, 'Е')
        self.assertNotIn('быть', opened_by_e)
        self.assertFalse(opens('Е', 'быть'))
        self.assertFalse(opens('быть', 'Е'))
        self.assertFalse(MATCHER.relation(ANALYZER.guess('Е'), ANALYZER.target('быть')))
        self.assertFalse(MATCHER.relation(ANALYZER.guess('быть'), ANALYZER.target('Е')))
        self.assertNotIn('расширить', matching_lemmas(tokens, 'Ш'))
        self.assertNotIn('покров', matching_lemmas(tokens, 'открытые'))
        self.assertNotIn('изображение', matching_lemmas(tokens, 'образовать'))
        self.assertNotIn('образовать', matching_lemmas(tokens, 'изображение'))

        for left, right in (
            ('открыть', 'открытие'),
            ('покрыть', 'покрытие'),
            ('изображать', 'изображение'),
            ('преобразовать', 'преобразование'),
        ):
            self.assertTrue(
                MATCHER.relation(ANALYZER.guess(left), ANALYZER.target(right)),
                f'{left} / {right} should remain connected within its sense cluster',
            )

    def test_day_off_and_transition_senses_stay_apart(self):
        self.assertTrue(_has_sense_structure('выходной', 'sense:review_day_off'))
        self.assertTrue(_has_sense_structure('переход', 'sense:review_transition'))
        self.assertFalse(opens('переход', 'выходных'))
        self.assertFalse(opens('переход', 'выходной'))
        # The broader family still links ordinary movement forms.
        self.assertTrue(opens('перейти', 'переходить'))
        self.assertTrue(opens('выходить', 'входить'))

    def test_heavy_does_not_open_extension_or_lawsuit(self):
        self.assertNotIn('протяжение', matching_lemmas(tokenize_text('протяжении'), 'тяжелой'))
        for target in ('протяженность', 'протяжный', 'подтяжка', 'тяжба'):
            self.assertEqual(explain('тяжелый', target), '', target)
        self.assertEqual(explain('тягота', 'протяжении'), '')

        self.assertEqual(explain('протяжение', 'протяженность'), 'root')
        self.assertEqual(explain('протянуть', 'протяжении'), 'root')
        self.assertEqual(explain('подтяжка', 'подтягивать'), 'root')
        self.assertEqual(explain('тяжба', 'тяжебный'), 'root')
        self.assertEqual(explain('тяжелый', 'тяжесть'), 'root')
        self.assertEqual(explain('тягота', 'тяжесть'), 'root')

    def test_let_family_splits_into_fine_senses(self):
        for guess, target in (
            ('выпускник', 'запущенного'), ('выпуск', 'пропуск'), ('пустить', 'выпуск'),
            ('выпуск', 'спуск'), ('распущенный', 'допуск'), ('упустить', 'запуск'),
            ('выпускник', 'запущенность'),
        ):
            self.assertEqual(explain(guess, target), '', (guess, target))
        for guess, target in (
            ('выпускник', 'выпуск'), ('запуск', 'запущенного'), ('пустить', 'запуск'),
            ('пустить', 'впустить'), ('допуск', 'пропуск'), ('спуск', 'опустить'),
            ('распущенный', 'роспуск'), ('упущение', 'упустить'),
            ('запущенность', 'запущенный'),
        ):
            self.assertEqual(explain(guess, target), 'root', (guess, target))

    def test_given_and_transfer_senses_stay_apart(self):
        self.assertFalse(opens('данный', 'передачи'))
        self.assertTrue(opens('передать', 'передача'))

    def test_intentional_is_not_the_participle_of_measure_out(self):
        for guess, target in (
            ('измерение', 'намеренного'), ('мера', 'намеренные'), ('измерить', 'намерен'),
        ):
            self.assertEqual(explain(guess, target), '', (guess, target))
        for guess, target in (
            ('намерение', 'намеренного'), ('намереваться', 'намеренная'),
        ):
            self.assertEqual(explain(guess, target), 'root', (guess, target))

    def test_evgeniy_does_not_open_zhenu(self):
        self.assertFalse(opens('евгений', 'жену'))
        self.assertFalse(opens('жену', 'евгений'))

    def test_merit_and_service_meanings_stay_apart(self):
        self.assertFalse(opens('заслуги', 'службу'))
        self.assertFalse(opens('службу', 'заслуги'))
        self.assertTrue(opens('заслуга', 'заслуженный'))
        self.assertTrue(opens('заслужить', 'заслуженный'))

    def test_divine_service_subfamily_is_narrow(self):
        self.assertTrue(opens('богослужение', 'богослужебный'))
        self.assertFalse(opens('богослужение', 'служение'))
        self.assertFalse(opens('священнослужитель', 'церковнослужитель'))

    def test_servility_subfamily_is_narrow(self):
        self.assertTrue(opens('прислуживать', 'прислужливый'))
        self.assertTrue(opens('услужливость', 'услужливый'))
        self.assertFalse(opens('прислужливый', 'служба'))
        self.assertFalse(opens('услужливый', 'услуга'))

    def test_show_and_meaning_families_are_narrow(self):
        self.assertFalse(opens('показатели', 'оказалась'))
        self.assertFalse(opens('оказалась', 'показатели'))
        self.assertFalse(opens('ознаменовало', 'назначить'))
        self.assertFalse(opens('назначить', 'ознаменовало'))
        self.assertTrue(opens('показатель', 'показательный'))
        self.assertTrue(opens('оказаться', 'оказать'))
        self.assertTrue(opens('ознаменовать', 'ознаменование'))
        self.assertTrue(opens('назначить', 'назначение'))

    def test_creation_and_building_families_are_narrow(self):
        self.assertFalse(opens('создатель', 'здание'))
        self.assertFalse(opens('здание', 'создатель'))
        self.assertTrue(opens('создатель', 'создание'))
        self.assertTrue(opens('здание', 'зданьице'))
        self.assertTrue(opens('созидатель', 'создание'))
        self.assertFalse(opens('зиждитель', 'создатель'))
        self.assertFalse(opens('зодчий', 'здание'))
        self.assertFalse(opens('назидание', 'создание'))

    def test_additional_safe_family_splits_stay_apart(self):
        pairs = (
            ('гладкий', 'голодный'),
            ('глодать', 'голодать'),
            ('гнилой', 'гнойный'),
            ('жатва', 'ужин'),
            ('жирный', 'жрать'),
            ('кликнуть', 'кличка'),
            ('крепкий', 'крепость'),
            ('творить', 'затвор'),
            ('чертить', 'чёрт'),
            ('хитрый', 'восхищение'),
            ('хищение', 'восхищение'),
            ('видеть', 'зависть'),
            ('велеть', 'воля'),
            ('кровь', 'крыша'),
            ('напечатать', 'впечатление'),
            ('печать', 'запечатлеть'),
            ('запечатать', 'запечатлеть'),
            ('круглый', 'кружиться'),
            ('дуб', 'дубить'),
            ('земля', 'заземлить'),
        )
        for left, right in pairs:
            self.assertFalse(opens(left, right), f'{left} / {right}')
            self.assertFalse(opens(right, left), f'{right} / {left}')

    def test_second_safe_family_split_batch_stays_apart(self):
        pairs = (
            ('гром', 'погром'),
            ('лазить', 'лестница'),
            ('ползти', 'полоз'),
            ('ползти', 'оползень'),
            ('строгий', 'строгать'),
            ('хлеб', 'хлебать'),
        )
        for left, right in pairs:
            self.assertFalse(opens(left, right), f'{left} / {right}')
            self.assertFalse(opens(right, left), f'{right} / {left}')

    def test_new_semantic_split_batch_stays_apart(self):
        pairs = (
            ('отдых', 'дыхание'),
            ('восторг', 'вторжение'),
            ('восторг', 'исторгнуть'),
            ('расторгнуть', 'торжество'),
            ('крест', 'крещение'),
            ('крестец', 'крестовина'),
            ('теребить', 'требовать'),
            ('требовать', 'истребить'),
            ('страсть', 'страх'),
            ('застращивать', 'застраховать'),
            ('высота', 'вышка'),
            ('порожний', 'испражнение'),
            ('упражнение', 'праздник'),
            ('праздник', 'упразднить'),
            ('трусики', 'натрусить'),
            ('труха', 'трусить'),
            ('изнанка', 'проникать'),
            ('никнуть', 'вникать'),
            ('пластина', 'распластать'),
            ('красть', 'красивый'),
        )
        for left, right in pairs:
            self.assertFalse(opens(left, right), f'{left} / {right}')
            self.assertFalse(opens(right, left), f'{right} / {left}')

    def test_sunday_and_resurrection_senses_stay_apart(self):
        self.assertFalse(opens('воскресенье', 'воскрешение'))
        self.assertFalse(opens('воскресеньем', 'воскрешение'))
        self.assertTrue(opens('воскресить', 'воскрешение'))

    def test_followup_semantic_split_batch_stays_apart(self):
        pairs = (
            ('страдание', 'страсть'),
            ('пустой', 'пуща'),
            ('совок', 'засов'),
            ('засов', 'совать'),
            ('пять', 'пятиться'),
            ('пятиться', 'выпячивать'),
            ('спелый', 'поспешить'),
            ('поспешить', 'успешный'),
            ('доспехи', 'спелый'),
            ('кость', 'Кощей'),
            ('молоток', 'молотить'),
            ('рушить', 'рухлый'),
        )
        for left, right in pairs:
            self.assertFalse(opens(left, right), f'{left} / {right}')
            self.assertFalse(opens(right, left), f'{right} / {left}')

    def test_latest_semantic_split_batch_stays_apart(self):
        pairs = (
            ('хотеть', 'охотиться'),
            ('охота', 'похоть'),
            ('очерк', 'почерк'),
            ('почерк', 'зачеркнуть'),
            ('чувствовать', 'чуть'),
            ('жёлтый', 'желчь'),
            ('опрыскивать', 'прыщ'),
            ('похоронить', 'хранить'),
            ('пыль', 'опыление'),
            ('трещина', 'треск'),
            ('тонуть', 'затон'),
            ('затон', 'затопить'),
            ('дозваниваться', 'звенеть'),
        )
        for left, right in pairs:
            self.assertFalse(opens(left, right), f'{left} / {right}')
            self.assertFalse(opens(right, left), f'{right} / {left}')

    def test_additional_semantic_split_batch_stays_apart(self):
        pairs = (
            ('блеск', 'блесна'),
            ('гладкий', 'гладить'),
            ('грыжа', 'грызть'),
            ('чёрный', 'вчерне'),
            ('вчерне', 'очернить'),
            ('щепка', 'расщепить'),
            ('расщепить', 'прищепка'),
            ('отщепенец', 'щепка'),
            ('пошлый', 'пошлина'),
            ('пошлый', 'прошлый'),
            ('прошлый', 'пришлый'),
            ('пришлый', 'шествие'),
        )
        for left, right in pairs:
            self.assertFalse(opens(left, right), f'{left} / {right}')
            self.assertFalse(opens(right, left), f'{right} / {left}')

    def test_more_semantic_split_batch_stays_apart(self):
        pairs = (
            ('оплеуха', 'плевок'),
            ('владеть', 'властвовать'),
            ('власть', 'волость'),
            ('мужчина', 'замужество'),
            ('взбалтывать', 'болтовня'),
            ('грань', 'граница'),
            ('гранить', 'ограничение'),
            ('хлестать', 'захлестнуть'),
            ('трудиться', 'затруднение'),
            ('затруднение', 'сотрудничество'),
        )
        for left, right in pairs:
            self.assertFalse(opens(left, right), f'{left} / {right}')
            self.assertFalse(opens(right, left), f'{right} / {left}')

    def test_sleep_and_poke_followup_splits_stay_apart(self):
        pairs = (
            ('распарывать', 'порка'),
            ('порка', 'порочный'),
            ('пешня', 'пихать'),
            ('покой', 'беспокойство'),
            ('беспокоиться', 'покойник'),
            ('спать', 'усопший'),
        )
        for left, right in pairs:
            self.assertFalse(opens(left, right), f'{left} / {right}')
            self.assertFalse(opens(right, left), f'{right} / {left}')

    def test_semantic_review_batch_stays_apart(self):
        pairs = (
            ('верста', 'верстать'),
            ('верстать', 'сверстник'),
            ('твёрдый', 'твердить'),
            ('подтвердить', 'затвердеть'),
            ('наяву', 'заявление'),
            ('заявление', 'проявиться'),
            ('пустой', 'пустыня'),
            ('пустыня', 'пустяк'),
            ('смех', 'насмешка'),
            ('межа', 'между'),
            ('между', 'перемежать'),
        )
        for left, right in pairs:
            self.assertFalse(opens(left, right), f'{left} / {right}')
            self.assertFalse(opens(right, left), f'{right} / {left}')

    def test_careful_homonym_split_batch_stays_apart(self):
        pairs = (
            ('лес', 'леший'),
            ('прогалина', 'голый'),
            ('синий', 'синяк'),
            ('синий', 'синица'),
            ('кланяться', 'наклон'),
            ('поклон', 'склон'),
            ('щуп', 'щупальце'),
            ('щуплый', 'щупальце'),
        )
        for left, right in pairs:
            self.assertFalse(opens(left, right), f'{left} / {right}')
            self.assertFalse(opens(right, left), f'{right} / {left}')

    def test_careful_split_keeps_requested_bridges(self):
        self.assertTrue(opens('щуп', 'щуплый'))
        self.assertTrue(opens('льстить', 'обольстить'))

    def test_latest_careful_split_batch_stays_apart(self):
        pairs = (
            ('вередить', 'вредить'),
            ('здание', 'назидание'),
            ('создать', 'зодчий'),
            ('сукно', 'засучить'),
            ('добрый', 'удобрение'),
            ('удобрение', 'сдабривать'),
            ('страж', 'предостеречь'),
            ('предостеречь', 'подстерегать'),
            ('лесть', 'прелесть'),
        )
        for left, right in pairs:
            self.assertFalse(opens(left, right), f'{left} / {right}')
            self.assertFalse(opens(right, left), f'{right} / {left}')


class ConfirmedSingleTokenRelationTests(SimpleTestCase):
    def test_cremation_family_keeps_its_participle_and_excludes_cosmetic_cream(self):
        for guess, target in (
            ('кремация', 'кремировать'),
            ('кремация', 'кремированный'),
            ('кремировать', 'кремационный'),
            ('кремированный', 'крематорий'),
            ('кремироваться', 'кремация'),
        ):
            self.assertEqual(explain(guess, target), 'root', f'{guess} / {target}')
        self.assertEqual(explain('крем', 'кремация'), '')
        self.assertEqual(explain('кремация', 'кремовый'), '')

    def test_companion_does_not_open_travel_verb(self):
        self.assertEqual(explain('спутник', 'путешествуют'), '')
        self.assertEqual(explain('путешествовать', 'спутник'), '')
        self.assertEqual(explain('спутниковый', 'путешественник'), '')
        self.assertEqual(explain('попутчик', 'путешествие'), '')
        self.assertEqual(explain('спутник', 'спутница'), 'root')
        self.assertEqual(explain('сопутник', 'спутник'), 'root')
        self.assertEqual(explain('путешествие', 'путешествуют'), 'root')

    def test_reviewed_missing_root_assignments_are_structural(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        self.assertEqual(assignment_of('сенат')['source'], 'REVIEWED_OPAQUE_ROOT')
        self.assertEqual(structures_of('сенат'), (('tikh:сенат',),))
        self.assertEqual(structures_of('сенатор'), (('tikh:сенат',),))
        self.assertEqual(structures_of('сенатский'), (('tikh:сенат',),))
        self.assertEqual(structures_of('сенаторство'), (('tikh:сенат',),))

        self.assertEqual(assignment_of('иволговый')['source'], 'REVIEWED_DERIVED_ROOT')
        self.assertEqual(structures_of('иволговый'), (('fam:иволг',),))
        self.assertTrue(opens('сенат', 'сенатор'))
        self.assertTrue(opens('сенатор', 'сенатский'))
        self.assertTrue(opens('иволга', 'иволговый'))
        self.assertTrue(opens('иволга', 'иволговые'))
        self.assertEqual(assignment_of('атом')['source'], 'REVIEWED_OPAQUE_ROOT')
        self.assertEqual(structures_of('атом'), (('tikh:атом',),))
        self.assertEqual(structures_of('атомный'), (('tikh:атом',),))
        self.assertTrue(opens('атом', 'атомным'))

        proza_family = ('проза', 'прозаик', 'прозаический', 'прозаичный', 'прозаизм')
        for lemma in proza_family:
            self.assertEqual(assignment_of(lemma)['source'], 'REVIEWED_OPAQUE_ROOT')
            self.assertEqual(structures_of(lemma), (('tikh:проз',),))
        for left in proza_family:
            for right in proza_family:
                if left != right:
                    self.assertTrue(opens(left, right), f'{left}/{right}')

    def test_reviewed_assignments_keep_semantic_splits_closed(self):
        for left, right in (
            ('страна', 'странный'),
            ('крупа', 'крупный'),
            ('свет', 'светский'),
            ('червь', 'червовый'),
            ('мара', 'маревый'),
            ('год', 'годный'),
            ('душа', 'душный'),
        ):
            self.assertFalse(opens(left, right), f'{left}/{right}')
            self.assertFalse(opens(right, left), f'{right}/{left}')

    def test_root_sense_migration_keeps_confirmed_false_negatives_open(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        pairs = (
            ('предпочесть', 'предпочитать'),
            ('близкий', 'неблизкий'),
            ('плотнеть', 'уплотнение'),
            ('почет', 'почитание'),
            ('чертёжный', 'черчение'),
            ('связь', 'связать'),
            ('оставление', 'оставлять'),
            ('пихать', 'пихаться'),
            ('пустынник', 'пустыня'),
        )
        for left, right in pairs:
            with self.subTest(left=left, right=right):
                self.assertTrue(opens(left, right))
                self.assertTrue(opens(right, left))
                self.assertTrue(structures_of(left))
                self.assertTrue(structures_of(right))
                self.assertNotEqual(assignment_of(left)['source'], 'UNRESOLVED')
                self.assertNotEqual(assignment_of(right)['source'], 'UNRESOLVED')

        # The assignments apply to the semantic families, not just the two
        # submitted surfaces.  Inflectional and ordinary derivatives remain
        # rooted as well.
        for left, right in (
            ('предпочтение', 'предпочтительный'),
            ('уплотнить', 'уплотненный'),
            ('почтить', 'чтить'),
            ('оставить', 'оставление'),
            ('пихнуть', 'пихание'),
            ('пустынный', 'пустынница'),
        ):
            with self.subTest(left=left, right=right):
                self.assertTrue(opens(left, right))

        for left, right in (
            ('оставить', 'остальной'),
            ('остаться', 'остаток'),
            ('оставление', 'останки'),
            ('оставление', 'остаток'),
            ('оставлять', 'остаточный'),
            ('останки', 'остаток'),
            ('остальной', 'остаточный'),
            ('пустыня', 'пустошь'),
            ('пустыня', 'пустырь'),
            ('пустынник', 'пустырник'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))

        self.assertTrue(opens('остаток', 'остаточный'))

    def test_reviewed_root_alternants_and_semantic_boundaries(self):
        for left, right in (
            ('идти', 'ходить'),
            ('найти', 'находить'),
            ('перелететь', 'лететь'),
            ('перелетать', 'лететь'),
            ('показание', 'показания'),
            ('чертить', 'чертёж'),
            ('горе', 'пригорюниться'),
            ('сходственный', 'сходство'),
        ):
            with self.subTest(left=left, right=right):
                self.assertTrue(opens(left, right))
                self.assertTrue(opens(right, left))

        self.assertFalse(opens('идти', 'найти'))
        self.assertFalse(opens('найти', 'идти'))

        for left, right in (
            ('применение', 'приложение'),
            ('показание', 'свидетельство'),
            ('убирать', 'чистить'),
            ('добывать', 'вынимать'),
            ('звонить', 'взывать'),
            ('нарушать', 'громить'),
            ('поддерживать', 'опираться'),
            ('страсть', 'пристрастие'),
            ('родина', 'отечество'),
            ('посылать', 'посол'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

        # The compound reading of «простой» remains complete and does not
        # leak into the unrelated forgiveness/standing families.
        self.assertTrue(opens('простой', 'упростить'))
        self.assertFalse(opens('простой', 'простить'))
        self.assertFalse(opens('простой', 'состоять'))

        # «ведение» is polysemous: the knowledge reading can match «ведать»,
        # while its administration reading remains separately represented.
        self.assertTrue(opens('ведать', 'ведение'))
        self.assertTrue(opens('честь', 'почет'))

    def test_single_root_unresolved_semantic_members_are_authorized(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        expected = {
            'двоешка': 'fam:дв',
            'солодовенный': 'fam:слад|слажд|сласт|слащ|солаж|солод|солож|солощ',
            'горняцкий': 'fam:гор¹',
            'отягощение': 'fam:тя|тяг|тяж|тяз',
            'обожествление': 'fam:бог|бож',
            'столешник': 'fam:сл²|стел|стил|стл|стол',
            'узорочье': 'fam:зар|зер|зир|зор|зр',
            'литейщик': 'fam:ле(j)|ли|ло(j)|ль²',
            'обобществление': 'fam:общ',
            'верховенство': 'fam:верх|верш¹',
            'трешка': 'fam:тр¹',
            'родненький': 'fam:род|рож²|рожд',
            'синюшка': 'fam:син',
            'мальчишечка': 'fam:мал¹',
            'чистюля': 'fam:чист|чищ',
            'трещоточный': 'fam:трес|треск¹|трещ',
            'твердыня': 'fam:тверд|тверж|твержд',
            'крышечный': 'fam:кров²|кры',
            'боевитость': 'fam:би(j)|бо(j)¹|бь',
            'праматерь': 'fam:мат¹|мач¹',
        }
        for lemma, root in expected.items():
            with self.subTest(lemma=lemma):
                self.assertEqual(structures_of(lemma)[0][0], root)
                self.assertEqual(
                    assignment_of(lemma)['source'], 'SEMANTIC_ROOT_ASSIGNMENT',
                )

    def test_prefixed_unresolved_semantic_members_restore_existing_root_families(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        expected = {
            'россказни': 'fam:каж¹|кажд¹|каз¹',
            'приказчичий': 'fam:каж¹|кажд¹|каз¹',
            'складчинный': 'fam:кла|клад|клаж|клас',
            'врастяжку': 'fam:тя|тяг|тяж|тяз',
            'враскачку': 'fam:кат¹|кач¹',
            'росплывь': 'fam:пла|плав|плов|плы',
            'роспуск': 'fam:пуск|пуст¹|пущ²',
            'роспуски': 'fam:пуск|пуст¹|пущ²',
            'росчисть': 'fam:чист|чищ',
            'росчерк': 'fam:черк',
            'роспись': 'fam:пис|пиш',
            'враструску': 'fam:трус³|трух²|труш',
        }
        for lemma, root in expected.items():
            with self.subTest(lemma=lemma):
                self.assertEqual(structures_of(lemma)[0][0], root)
                self.assertEqual(
                    assignment_of(lemma)['source'], 'SEMANTIC_ROOT_ASSIGNMENT',
                )

        for left, right in (
            ('россказни', 'рассказ'),
            ('приказчичий', 'приказчик'),
            ('складчинный', 'складчина'),
            ('врастяжку', 'растяжение'),
            ('враскачку', 'раскачиваться'),
            ('росплывь', 'сплывать'),
            ('роспуск', 'распустить'),
            ('роспуски', 'распустить'),
            ('росчисть', 'расчистить'),
            ('росчерк', 'прочерк'),
            ('роспись', 'писать'),
            ('враструску', 'раструсить'),
        ):
            with self.subTest(left=left, right=right):
                self.assertTrue(opens(left, right))
                self.assertTrue(opens(right, left))

    def test_reviewed_unresolved_sense_boundaries(self):
        from games.puzzles.censorly.lexical.match.rootbank import structures_of

        exclamation = (
            'fam:клик|клиц|клич', 'sense:review_exclamation',
        )
        for lemma in (
            'восклицание', 'восклицательный', 'восклицать', 'воскликнуть',
        ):
            with self.subTest(lemma=lemma):
                self.assertIn(exclamation, structures_of(lemma))

        self.assertIn(
            ('fam:клик|клиц|клич', 'sense:review_click'),
            structures_of('кликнуть'),
        )
        self.assertTrue(opens('восклицание', 'воскликнуть'))
        self.assertFalse(opens('воскликнуть', 'кликнуть'))

        self.assertIn(
            ('fam:мал¹', 'sense:review_small_creature'),
            structures_of('малявка'),
        )
        self.assertNotEqual(
            structures_of('малявка'), structures_of('маленький'),
        )

        self.assertIn(
            ('fam:пут²', 'sense:ticket'),
            structures_of('путевка'),
        )
        self.assertFalse(opens('путевка', 'путевой'))

        # «Лермонтов происходит из дворян»: происходить also means descent.
        for lemma in ('происходить', 'происходящий', 'происхождение'):
            self.assertIn(
                ('fam:хаж|ход|хож|хожд', 'sense:review_outcome_origin'),
                structures_of(lemma),
            )
        self.assertTrue(opens('происходит', 'происхождения'))
        self.assertTrue(opens('премьера', 'премьерный'))
        self.assertTrue(opens('фольклор', 'фольклорный'))

    def test_article_root_review_batch(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        for left, right in (
            ('беспомощный', 'мочь'),
            ('близкий', 'приблизительный'),
        ):
            self.assertFalse(opens(left, right), f'{left}/{right}')
            self.assertFalse(opens(right, left), f'{right}/{left}')

        for root, left, right in (
            ('ассоци', 'ассоциация', 'ассоциировать'),
            ('благодар', 'благодарность', 'благодарный'),
        ):
            self.assertEqual(assignment_of(left)['source'], 'REVIEWED_OPAQUE_ROOT')
            self.assertEqual(structures_of(left), ((f'tikh:{root}',),))
            self.assertEqual(structures_of(right), ((f'tikh:{root}',),))
            self.assertTrue(opens(left, right), f'{left}/{right}')
            self.assertTrue(opens(right, left), f'{right}/{left}')

        self.assertTrue(opens('биограф', 'биография'))
        self.assertTrue(opens('биография', 'биографический'))
        self.assertTrue(opens('выписать', 'написать'))

    def test_article_play_family_links_and_semantic_splits(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        linked = (
            ('география', 'географическая'),
            ('романтизм', 'роман'),
            ('поэт', 'поэтическому'),
            ('кадет', 'кадетский'),
            ('написал', 'письме'),
            ('писать', 'писатель'),
            ('писать', 'писательница'),
            ('писарь', 'писательница'),
            ('большой', 'большинстве'),
        )
        for left, right in linked:
            with self.subTest(left=left, right=right):
                self.assertTrue(opens(left, right))
                self.assertTrue(opens(right, left))

        split = (
            ('толика', 'столько'),
            ('данное', 'удалось'),
            ('удалось', 'данной'),
            ('удалось', 'раздав'),
            ('удалось', 'преданию'),
            ('убирает', 'приборы'),
            ('отец', 'Отечественной'),
            ('отца', 'вотчин'),
            ('конец', 'скончавшейся'),
            ('состоятельных', 'состоянии'),
            ('поездка', 'проезжей'),
            ('поездка', 'уезде'),
            ('послание', 'ссылаясь'),
            ('показания', 'оказало'),
            ('показания', 'показан'),
            ('разрыв', 'порывы'),
            ('старших', 'староста'),
        )
        for left, right in split:
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

        # «дорога» has a valid short-adjective homograph in pymorphy.  The
        # article path knows which lemma was selected, so certify the intended
        # noun-vs-adjective split with contextual packs rather than deleting a
        # valid existential reading globally.
        self.assertNotEqual(
            MATCHER.relation(
                ANALYZER.guess('дорогое'), ANALYZER.target('дорога', article_lemma='дорога')
            ),
            'root',
        )

    def test_article_context_filters_send_homographs(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        for surface, lemma in (
            ('вышел', 'выйти'),
            ('вышла', 'выйти'),
            ('вышли', 'выйти'),
            ('нашли', 'найти'),
        ):
            with self.subTest(surface=surface, lemma=lemma):
                self.assertNotEqual(
                    MATCHER.relation(ANALYZER.guess('послание'), ANALYZER.target(surface, article_lemma=lemma)),
                    'root',
                )

    def test_article_context_separates_stat_article_from_become(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        article = ANALYZER.target('статью', article_lemma='статья')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('стал'), article), '')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('стать'), article), '')
        self.assertEqual(MATCHER.relation(ANALYZER.guess('статья'), article), 'lexeme')

        self.assertTrue(opens('стать', 'становиться'))
        self.assertFalse(opens('стать', 'статья'))
        # The guess «стать» is also the noun стать² (stature), like знать → знатный;
        # the verb forms do not reach it (audit 2026-12-19, Мем).
        self.assertTrue(opens('стать', 'статный'))
        self.assertFalse(opens('стал', 'статный'))

    def test_operation_and_opera_families_are_separate(self):
        operation = (
            'операция', 'операционный', 'оперировать', 'оператор', 'оперативный',
        )
        opera = ('опера', 'оперный', 'оперетта', 'оперетка')
        for left in operation:
            for right in operation:
                with self.subTest(cluster='operation', left=left, right=right):
                    self.assertTrue(opens(left, right))
        for left in opera:
            for right in opera:
                with self.subTest(cluster='opera', left=left, right=right):
                    self.assertTrue(opens(left, right))
        for left in operation:
            for right in opera:
                with self.subTest(cluster='split', left=left, right=right):
                    self.assertFalse(opens(left, right))

        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        self.assertIn('операционный', matching_lemmas(
            tokenize_text('операционная'), 'операция',
        ))

    def test_program_and_programmatic_adjective_share_reviewed_family(self):
        self.assertTrue(opens('программа', 'программного'))
        self.assertTrue(opens('программой', 'программы'))

    def test_man_hour_and_carry_families_are_split_by_sense(self):
        self.assertFalse(opens('муж', 'мужчин'))
        self.assertTrue(opens('мужчина', 'мужской'))

        self.assertFalse(opens('перенесли', 'относиться'))
        self.assertTrue(opens('перенесли', 'перенести'))
        self.assertTrue(opens('относиться', 'отношение'))

        self.assertFalse(opens('час', 'часовне'))
        self.assertTrue(opens('часовня', 'часовенка'))
        self.assertFalse(opens('час', 'часовщик'))
        self.assertTrue(opens('часовщик', 'часовщичий'))

    def test_application_and_attachment_families_are_separate(self):
        for left, right in (
            ('применение', 'применять'),
            ('приложение', 'приложить'),
            ('приложение', 'приложений'),
        ):
            with self.subTest(left=left, right=right):
                self.assertTrue(opens(left, right))
        self.assertFalse(opens('применение', 'приложение'))
        self.assertFalse(opens('применение', 'приложений'))

    def test_send_family_has_narrow_modern_senses(self):
        for left, right in (
            ('послать', 'послание'),
            ('послание', 'посланник'),
            ('выслать', 'высылка'),
            ('наслать', 'насылать'),
        ):
            with self.subTest(left=left, right=right):
                self.assertTrue(opens(left, right))
                self.assertTrue(opens(right, left))

        for left, right in (
            ('выслать', 'послание'),
            ('наслать', 'послание'),
            ('выслать', 'наслать'),
            ('прислать', 'отослать'),
            ('разослать', 'переслать'),
            ('дослать', 'заслать'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

    def test_citation_nouns_do_not_use_gerund_or_adjective_homographs(self):
        for left, right in (
            ('дорога', 'дорогой'),
            ('разрыв', 'разрыть'),
            ('порыв', 'порыть'),
            ('устав', 'устать'),
        ):
            with self.subTest(left=left, right=right):
                self.assertFalse(opens(left, right))
                self.assertFalse(opens(right, left))

        # Genuine noun/noun alternatives remain available; this is not a
        # blanket "one citation reading wins" rule.
        self.assertTrue(opens('улей', 'улья'))
        self.assertTrue(opens('улья', 'улей'))

    def test_light_and_enlightenment_families_are_split(self):
        for right in (
            'просвет', 'просветить', 'просветление', 'просвещённый',
        ):
            with self.subTest(right=right):
                self.assertFalse(opens('свет', right))
                self.assertFalse(opens(right, 'свет'))

    def test_falling_and_west_families_are_separate(self):
        falling = ('упадок', 'упадёт', 'упадет', 'падать')
        west = ('запад', 'западник')
        for left in falling:
            for right in west:
                with self.subTest(left=left, right=right):
                    self.assertFalse(opens(left, right))
                    self.assertFalse(opens(right, left))
        self.assertTrue(opens('запад', 'западник'))
        self.assertTrue(opens('западник', 'запад'))

    def test_reviewed_chemistry_and_norm_subfamilies(self):
        from games.puzzles.censorly.lexical.match.rootbank import assignment_of, structures_of

        for left, right in (
            ('норма', 'норматив'),
            ('антисептик', 'антисептический'),
            ('сульфид', 'сульфидный'),
            ('хлор', 'хлорид'),
            ('химически', 'химический'),
        ):
            self.assertTrue(opens(left, right), f'{left}/{right}')
            self.assertTrue(opens(right, left), f'{right}/{left}')

        self.assertEqual(assignment_of('норма')['source'], 'REVIEWED_OPAQUE_ROOT')
        self.assertEqual(structures_of('норма'), (('tikh:норм',),))

        for left, right in (
            ('сульфид', 'сульфат'),
            ('сульфид', 'сульфит'),
            ('сульфид', 'сульфирование'),
            ('сульфид', 'сульфированный'),
            ('сульфид', 'сульфидин'),
            ('хлор', 'хлорат'),
            ('хлор', 'хлорит'),
            ('хлор', 'хлороз'),
            ('культура', 'культурный'),
            ('датироваться', 'датировка'),
            ('эллинистический', 'эллинский'),
            ('археолог', 'археологический'),
            ('античность', 'античный'),
            ('троя', 'троянец'),
            ('троянец', 'троянский'),
        ):
            self.assertTrue(opens(left, right), f'{left}/{right}')
            self.assertTrue(opens(right, left), f'{right}/{left}')

        for left, right in (
            ('мать', 'матушка'),
            ('мать', 'материнский'),
            ('матка', 'маточный'),
            ('матка', 'маточник'),
        ):
            self.assertTrue(opens(left, right), f'{left}/{right}')
            self.assertTrue(opens(right, left), f'{right}/{left}')

        self.assertFalse(opens('мать', 'матка'))
        self.assertFalse(opens('матка', 'мать'))
        self.assertFalse(opens('мама', 'матка'))

        for left, right in (
            ('антисептик', 'септима'),
            ('хлор', 'хлоропласт'),
            ('химически', 'биохимия'),
        ):
            self.assertFalse(opens(left, right), f'{left}/{right}')
            self.assertFalse(opens(right, left), f'{right}/{left}')

PRODUCTION_CONFIRMED_CENSORLY_CASES = (
    # Snapshot of the confirmed Censorly word reports from production.
    ('моос', 'Мооса', 'OPEN'),
    ('пропп', 'Проппа', 'OPEN'),
    ('сказка', 'высказать', 'CLOSED'),
    ('имеются', 'занимался', 'CLOSED'),
    ('народ', 'рождественской', 'CLOSED'),
    ('был', 'Е', 'CLOSED'),
    ('понятие', 'внимания', 'CLOSED'),
    ('смерть', 'умом', 'CLOSED'),
    ('понятие', 'внимание', 'CLOSED'),
    ('женился', 'женщиной', 'CLOSED'),
    ('известный', 'Повести', 'CLOSED'),
    ('писатель', 'надпись', 'CLOSED'),
    ('главный', 'заглавием', 'CLOSED'),
    ('видеть', 'свидания', 'CLOSED'),
    ('известный', 'навещал', 'CLOSED'),
    ('видеть', 'свидетельствует', 'CLOSED'),
    ('проза', 'прозаик', 'OPEN'),
    ('область', 'Обладала', 'CLOSED'),
    ('советский', 'советоваться', 'CLOSED'),
    ('прослеживаться', 'впоследствии', 'CLOSED'),
    ('открытые', 'покров', 'CLOSED'),
    ('образовать', 'изображение', 'CLOSED'),
    ('были', 'Е', 'CLOSED'),
    ('География', 'Географическая', 'OPEN'),
    ('дорога', 'дорогое', 'CLOSED'),
    ('толика', 'столько', 'CLOSED'),
    ('другой', 'друга', 'CLOSED'),
    ('романтизм', 'роман', 'OPEN'),
    ('поэт', 'поэтическому', 'OPEN'),
    ('данное', 'удалось', 'CLOSED'),
    ('кадет', 'кадетский', 'OPEN'),
    ('Вторжение', 'торжествующая', 'CLOSED'),
    ('иногда', 'иных', 'CLOSED'),
    ('убирает', 'приборы', 'CLOSED'),
    ('удалось', 'данной', 'CLOSED'),
    ('отец', 'Отечественной', 'CLOSED'),
    ('любую', 'предпочитают', 'CLOSED'),
    ('конец', 'скончавшейся', 'CLOSED'),
    ('написал', 'письме', 'OPEN'),
    ('состоятельных', 'состоянии', 'CLOSED'),
    ('поездка', 'проезжей', 'CLOSED'),
    ('послание', 'вышел', 'CLOSED'),
    ('послание', 'вышли', 'CLOSED'),
    ('послание', 'вышла', 'CLOSED'),
    ('послание', 'ссылаясь', 'CLOSED'),
    ('послание', 'нашли', 'CLOSED'),
    ('показания', 'оказало', 'CLOSED'),
    ('показания', 'показан', 'CLOSED'),
    ('разрыв', 'порывы', 'CLOSED'),
    ('отца', 'вотчин', 'CLOSED'),
    ('старших', 'староста', 'CLOSED'),
    ('поездка', 'уезде', 'CLOSED'),
    ('удалось', 'раздав', 'CLOSED'),
    ('удалось', 'преданию', 'CLOSED'),
)


class NewConfirmedSingleTokenRelationTests(SimpleTestCase):
    def test_mohs_surname_opens_article_form(self):
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = tokenize_text('Твёрдость по шкале Мооса.')
        self.assertIn('мооса', matching_lemmas(tokens, 'моос'))
        self.assertNotIn('мооса', matching_lemmas(tokens, 'оса'))

    def test_propp_surname_opens_every_case_form(self):
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = tokenize_text('По Проппу, у Проппа, с Проппом, о Проппе.')
        self.assertEqual({'проппа', 'пропп'}, matching_lemmas(tokens, 'пропп'))
        self.assertEqual({'проппа', 'пропп'}, matching_lemmas(tokens, 'проппом'))
        self.assertFalse(matching_lemmas(tokens, 'проп'))

    def test_substantivized_pltm_nouns_share_adjective_root(self):
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        # Reported on «Коралл»: «близкие» parses as the Pltm noun first.
        tokens = tokenize_text('Его близкие и родные платили наличные.')
        self.assertEqual(matching_lemmas(tokens, 'Близкий'), {'близкий'})
        self.assertEqual(matching_lemmas(tokens, 'наличный'), {'наличный'})
        self.assertEqual(matching_lemmas(tokens, 'родной'), {'родный'})

    def test_cyrus_opens_instrumental_form(self):
        from games.puzzles.censorly.lexical.match import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        # Reported on «Томирис»: pymorphy lacks a nominative «Кир».
        tokens = tokenize_text('Томирис воевала с царём Киром.')
        self.assertEqual(matching_lemmas(tokens, 'Кир'), {'кир'})
        self.assertEqual(matching_lemmas(tokens, 'Кирилл'), set())

    def test_confirmed_production_reports(self):
        for guess, target, expected in PRODUCTION_CONFIRMED_CENSORLY_CASES:
            with self.subTest(guess=guess, target=target):
                actual = explain_pair(guess, target)['runtime_reason'] != 'CLOSED'
                self.assertEqual(actual, expected == 'OPEN')

    def test_confirmed_pair_reports_have_regressions(self):
        # Keep the user-reviewed report set visible in the executable
        # regression suite.  A typed «пара» prefers its citation-form
        # readings over the inflected homonym «пар».
        expected_open = (
            ('сенат', 'сенатор'),
            ('иволга', 'иволговый'),
            ('белка', 'белки'),
            ('белок', 'белки'),
            ('центральный', 'центр'),
            ('Наполеон', 'Наполеоновский'),
        )
        expected_closed = (
            ('мир', 'море'),
            ('пчела', 'пчеловод'),
            ('мёд', 'медоносный'),
            ('страна', 'странный'),
            ('крупа', 'крупный'),
            ('свет', 'светский'),
            ('червь', 'червовый'),
            ('мара', 'маревый'),
            ('год', 'годный'),
            ('душа', 'душный'),
            ('устав', 'уставать'),
            ('строить', 'три'),
        )
        for left, right in expected_open:
            self.assertTrue(opens(left, right), f'{left}/{right}')
            self.assertTrue(opens(right, left), f'{right}/{left}')
        for left, right in expected_closed:
            self.assertFalse(opens(left, right), f'{left}/{right}')
            self.assertFalse(opens(right, left), f'{right}/{left}')
        self.assertFalse(opens('пара', 'испарять'))

    def test_confirmed_proper_pairs_are_bidirectional(self):
        from games.puzzles.censorly.lexical.match.proper_names import PAIR_RELATIONS

        self.assertEqual(len(PAIR_RELATIONS), 699)
        def article(word):
            # Names are capitalized in article text; a lowercase word is not a name.
            return word[:1].upper() + word[1:]

        for left, right in PAIR_RELATIONS:
            if left == 'воз':
                left = 'ВОЗ'
            self.assertEqual(explain(left, article(right)), 'proper', f'{left}/{right}')
            self.assertEqual(explain(right, article(left)), 'proper', f'{right}/{left}')
            self.assertTrue(opens(left, article(right)), f'{left}/{right}')
            self.assertTrue(opens(right, article(left)), f'{right}/{left}')

    def test_proper_pairs_support_inflected_forms(self):
        cases = (
            ('Алжира', 'алжирскому'),
            ('Пекином', 'пекинского'),
            ('Венгрии', 'венгром'),
            ('Чехии', 'чехом'),
        )
        for left, right in cases:
            self.assertEqual(explain(left, right), 'proper', f'{left}/{right}')
            self.assertEqual(explain(right, left), 'proper', f'{right}/{left}')

    def test_middle_east_batch_opens_countries_and_keeps_homographs_apart(self):
        for left, right in (
            ('Сирия', 'сирийский'),
            ('Сирии', 'сирийцы'),
            ('Ливана', 'ливанский'),
            ('Йемен', 'йеменцы'),
            ('Катар', 'катарский'),
            ('Ливии', 'ливийцев'),
            ('Афганистан', 'афганский'),
            ('Курдистан', 'курды'),
            ('Ассирия', 'ассирийский'),
            ('Вавилон', 'вавилонянин'),
            ('Дамаск', 'дамасский'),
            ('Казахстан', 'казахский'),
            ('Узбекистан', 'узбеки'),
            ('Корея', 'корейский'),
            ('Чечня', 'чеченцы'),
            ('Латвия', 'латыши'),
            ('Финикия', 'финикийцы'),
            ('балтийский', 'прибалтийский'),
            ('тибетский', 'тибетка'),
            ('ислам', 'исламист'),
            ('джихад', 'джихадисты'),
            ('султан', 'султанат'),
            ('Средиземноморье', 'средиземный'),
            ('Аравия', 'арабы'),
            ('арабский', 'арабов'),
            ('польский', 'поляков'),
            ('саудовский', 'саудиты'),
            ('Ливане', 'ливанцы'),
            ('Коринф', 'коринфский'),
            ('Асад', 'асадизм'),
        ):
            self.assertTrue(opens(left, right), f'{left}/{right}')
            self.assertTrue(opens(right, left), f'{right}/{left}')
        for left, right in (
            ('вена', 'венский'),
            ('катаральный', 'катар'),
            ('куб', 'кубинец'),
            ('Галилей', 'галилейский'),
            ('Олимп', 'олимпийский'),
            ('арабский', 'арабеска'),
            ('море', 'средиземноморье'),
        ):
            self.assertFalse(opens(left, right), f'{left}/{right}')

    def test_article_token_takes_the_sentence_lemma_when_its_citation_is_rootless(self):
        # «Рима» is also the citation form of the name Рима, «арабов» of the
        # surname Арабов; the sentence chose рим and араб.
        for text, guess in (
            ('Стены Рима высоки.', 'римский'),
            ('Из Берлина и Милана.', 'берлинский'),
            ('Из Берлина и Милана.', 'миланский'),
            ('У Мурома.', 'муромский'),
            ('Много арабов.', 'арабский'),
        ):
            self.assertTrue(matching_lemmas(tokenize_text(text), guess), (text, guess))

    def test_track_b_rooted_derivatives(self):
        for guess, target in (
            ('канал', 'телеканал'), ('директор', 'гендиректор'), ('запись', 'видеозапись'),
            ('плата', 'зарплата'), ('вид', 'разновидность'), ('святой', 'пресвятой'),
            ('маршрут', 'маршрутизатор'), ('еврей', 'еврейство'), ('готы', 'остготы'),
            ('психоз', 'психотический'), ('бейсбол', 'бейсбольный'), ('Уэльс', 'валлийский'),
            ('Баку', 'бакинский'), ('противоречивый', 'непротиворечивый'),
        ):
            self.assertTrue(opens(guess, target), f'{guess}/{target}')
        # Compounds open from their part only through compound_heads.
        self.assertFalse(opens('террор', 'теракт'))
        self.assertFalse(opens('вид', 'видовой'))

    def test_batch_two_countries_and_places(self):
        for left, right in (
            ('Мьянма', 'бирманский'),
            ('Нидерланды', 'голландский'),
            ('США', 'американский'),
            ('Кипр', 'киприоты'),
            ('Спарта', 'спартанцы'),
            ('Каспий', 'прикаспийский'),
            ('Казань', 'казанский'),
            ('Пифагор', 'пифагорейский'),
            ('Таиланд', 'тайский'),
            ('Бельгия', 'бельгиец'),
        ):
            self.assertTrue(opens(left, right), f'{left}/{right}')
            self.assertTrue(opens(right, left), f'{right}/{left}')
        self.assertFalse(opens('бостонный', 'Бостон'))

    def test_proper_pair_components_connect_adjectives_and_demonyms(self):
        from collections import defaultdict

        from games.puzzles.censorly.lexical.deciders.layers import PROPER
        from games.puzzles.censorly.lexical.match import ANALYZER
        from games.puzzles.censorly.lexical.match.proper_names import PAIR_RELATIONS

        def _proper_pair(left, right):
            return PROPER.opens(ANALYZER.guess(left), ANALYZER.guess(right))

        related = defaultdict(list)
        for left, right in PAIR_RELATIONS:
            related[left].append(right)
        for base, words in related.items():
            adjectives = [word for word in words if word.endswith(('ский', 'цкий', 'жский'))]
            demonyms = [
                word for word in words
                if word not in adjectives
            ]
            for adjective in adjectives:
                for demonym in demonyms:
                    self.assertTrue(_proper_pair(adjective, demonym))
                    self.assertTrue(_proper_pair(demonym, adjective))

    def test_new_pairs_are_not_accidentally_clustered(self):
        from games.puzzles.censorly.lexical.match.proper_names import CLUSTERS, PAIR_RELATIONS

        clustered = {word for _name, words in CLUSTERS for word in words}
        legacy_cluster_bases = {
            'бразилия', 'беларусь', 'германия', 'канада', 'россия', 'украина',
        }
        for left, right in PAIR_RELATIONS:
            # пушкин is a legacy CLUSTERS member predating the explicit
            # eponym pair; its new derivative is tested for non-transitivity
            # separately in test_censorly_eponyms.py. платон is the
            # philosopher's cluster and also a given name (платоша).
            if left in {'пушкин', 'российский', 'русь', 'платон'} or left in legacy_cluster_bases:
                continue
            self.assertNotIn(left, clustered)
            self.assertNotIn(right, clustered)

    def test_measurement_aliases_are_bidirectional_and_non_transitive(self):
        aliases = (
            ('мл', 'миллилитр'),
            ('вт', 'ватт'),
            ('квт', 'киловатт'),
            ('мвт', 'мегаватт'),
            ('гц', 'герц'),
            ('втб', 'внешторгбанк'),
            ('авто', 'автомобиль'),
            ('факс', 'факсимиле'),
        )
        for short, full in aliases:
            self.assertEqual(explain(short, full), 'alias', f'{short}/{full}')
            self.assertEqual(explain(full, short), 'alias', f'{full}/{short}')
        for left, right in (
            ('мл', 'млн'),
            ('миллилитр', 'миллиграмм'),
            ('ватт', 'киловатт'),
            ('мегаватт', 'герц'),
            ('втб', 'автомобиль'),
            ('авто', 'факсимиле'),
            ('факс', 'внешторгбанк'),
        ):
            self.assertFalse(opens(left, right), f'{left}/{right}')
            self.assertFalse(opens(right, left), f'{right}/{left}')

    def test_article_abbreviations_open_from_the_full_word(self):
        from games.puzzles.censorly.lexical.deciders.index import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        for full, short in (
            ('триллион', 'трлн'), ('доллар', 'долл'), ('гектар', 'га'),
            ('рубль', 'руб'), ('экземпляр', 'экз'), ('издание', 'изд'),
            ('сутки', 'сут'), ('штука', 'шт'), ('месяц', 'мес'),
            ('область', 'обл'), ('улица', 'ул'), ('посёлок', 'пос'),
            ('профессор', 'проф'),
        ):
            self.assertEqual(explain(full, short), 'alias', f'{full}/{short}')
            self.assertEqual(explain(short, full), 'alias', f'{short}/{full}')
        self.assertFalse(opens('доллар', 'руб'))

        tokens = tokenize_text('Площадь 54 000 га, бюджет 45 тыс. руб. и 2 трлн долл.')
        self.assertEqual(matching_lemmas(tokens, 'гектаров'), {'га'})
        self.assertEqual(matching_lemmas(tokens, 'рубль'), {'руб'})
        self.assertEqual(matching_lemmas(tokens, 'триллион'), {'трлн'})

    def test_lowercase_only_abbreviations_skip_capitalised_names(self):
        from games.puzzles.censorly.lexical.deciders.index import matching_lemmas
        from games.puzzles.censorly.text.tokenize import tokenize_text

        tokens = tokenize_text('Дочь Сон Га Ён. Пустыня Руб-эль-Хали. Картины Эдгара де Га.')
        self.assertEqual(matching_lemmas(tokens, 'гектар'), set())
        self.assertEqual(matching_lemmas(tokens, 'рубль'), set())

    def test_article_matcher_uses_explicit_proper_pairs(self):
        from games.puzzles.censorly.lexical.match import ANALYZER, MATCHER

        self.assertEqual(
            MATCHER.relation(ANALYZER.target('алжир'), ANALYZER.target('алжирский')),
            'proper',
        )
        self.assertEqual(
            MATCHER.relation(ANALYZER.target('мл'), ANALYZER.target('миллилитр')),
            'alias',
        )


class ComparativeAdverbGuessTests(SimpleTestCase):
    # «больше» and «лучше» are also adverb/particle citation forms; the
    # comparative reading must still carry the adjective's root.
    def test_comparative_guess_reaches_the_adjective_family(self):
        self.assertTrue(opens('больше', 'небольшой'))
        self.assertTrue(opens('больше', 'большинство'))
        self.assertTrue(opens('лучше', 'хороший'))
        self.assertTrue(opens('выше', 'высота'))


class MemeAuditTests(SimpleTestCase):
    # Audit 2026-12-19 (Цензурка №67 «Мем»).
    def test_satisfaction_is_apart_from_will(self):
        for guess, target in (('удовольствие', 'воле'), ('воля', 'удовольствие'), ('удовольствие', 'безволие')):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))
        for guess, target in (('довольный', 'удовольствие'), ('вдоволь', 'довольный'), ('воля', 'безволие')):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))

    def test_hackneyed_is_neither_walking_nor_income(self):
        for guess in ('идти', 'ходить', 'доход', 'расходиться'):
            with self.subTest(guess=guess):
                self.assertFalse(opens(guess, 'расхожую'))
        self.assertTrue(opens('расхожий', 'расхожую'))

    def test_meme_and_virus_compounds_and_new_roots(self):
        for guess, target in (
            ('мем', 'медиамемы'), ('мем', 'меметика'), ('меметика', 'меметический'),
            ('вирус', 'медиавирусы'), ('пейджер', 'пейджерный'),
            ('видоизмениться', 'видоизменяться'), ('всеохватный', 'всеохватности'),
            ('манипулировать', 'манипулировании'), ('эгоист', 'эгоистичный'),
            ('эгоизм', 'эгоистический'), ('публицист', 'публицистической'),
            ('публицистический', 'публицистически'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertTrue(opens(guess, target))
        for guess, target in (
            ('медиамем', 'мем'), ('медиа', 'медиамем'), ('изменяться', 'видоизменяться'),
            ('охватить', 'всеохватный'), ('эгоист', 'эгоцентризм'), ('публика', 'публицист'),
        ):
            with self.subTest(guess=guess, target=target):
                self.assertFalse(opens(guess, target))

    def test_stature_noun_is_apart_from_the_verb(self):
        tokens = tokenize_text('Она вспомнила названия статей. Они стали мемами.')
        stored = {tok['surface']: tok['lemma'] for tok in tokens if tok.get('lemma')}
        self.assertEqual(stored['статей'], 'стать²')
        self.assertEqual(stored['стали'], 'стать')
        self.assertNotIn('стать²', matching_lemmas(tokens, 'стал'))
        self.assertNotIn('стать', matching_lemmas(tokens, 'статью'))
        self.assertIn('стать²', matching_lemmas(tokens, 'статный'))

    def test_dawkins_opens_every_case_form(self):
        tokens = tokenize_text('Ричардом Докинзом. Докинз предложил. По мнению Докинза. Докинзу. О Докинзе.')
        self.assertEqual(matching_lemmas(tokens, 'докинз'), {'докинз', 'докинза'})
        self.assertEqual(matching_lemmas(tokens, 'докинзом'), {'докинз', 'докинза'})
        self.assertFalse(matching_lemmas(tokens, 'кинза'))

    def test_spellings_of_one_foreign_name_open_each_other(self):
        tokens = tokenize_text('Статья Сьюзан Блэкмор. Чарльза Дарвина. Аластера Крили. Дугласом Рашкоффым.')
        for guess, lemma in (
            ('сьюзен', 'сьюзан'), ('сюзан', 'сьюзан'), ('чарлз', 'чарльз'), ('чарльс', 'чарльз'),
            ('аластэр', 'аластер'), ('даглас', 'дуглас'),
        ):
            with self.subTest(guess=guess):
                self.assertIn(lemma, matching_lemmas(tokens, guess))
        self.assertFalse(matching_lemmas(tokens, 'сюзанна'))

    def test_mary_and_russell_read_only_as_names(self):
        tokens = tokenize_text(
            'Бертран Рассел. Труды Рассела, Расселу, с Расселом, о Расселе. Мери Шелли.'
        )
        russell = {tok['lemma'] for tok in tokens if tok['surface'].startswith('Рассел')}
        for guess in ('рассел', 'расселл'):
            with self.subTest(guess=guess):
                self.assertTrue(russell <= matching_lemmas(tokens, guess))
        self.assertFalse(matching_lemmas(tokens, 'рассесть'))
        self.assertFalse(matching_lemmas(tokens, 'сесть'))
        self.assertIn('мери', matching_lemmas(tokens, 'мэри'))
        self.assertFalse(matching_lemmas(tokens, 'меря'))

    def test_lawrence_spellings_without_lawrencium(self):
        tokens = tokenize_text('Лоренс Аравийский и Лоуренса. Лоуренсий открыт.')
        self.assertEqual(matching_lemmas(tokens, 'лоренс'), {'лоренс', 'лоуренс'})
        self.assertEqual(matching_lemmas(tokens, 'лоуренс'), {'лоренс', 'лоуренс'})
        self.assertEqual(matching_lemmas(tokens, 'лоуренсий'), {'лоуренсий'})
