"""Explainable HEX vocabulary and episode recognizers, independent of old data."""
import re

# category: code | label | Russian morphological search fragments
VOCAB = {
'characters': '''LOC|Локонс|локонс|локхарт
NIC|Почти Безголовый Ник|безголов.*ник
HAR|Гарри|гарри
HER|Гермиона|гермион
RON|Рон|\\bрон[ауе]?\\b
SNP|Снегг|снегг|снейп
MOL|Молли|молли
DRA|Драко|драко
REG|Регулус|регулус
KRE|Кикимер|кикимер|кричер
LUN|Полумна|полумн|луна лавгуд
SIR|Сириус|сириус
REM|Люпин|люпин|ремус
JAM|Джеймс|джеймс
LIL|Лили|лили
NEV|Невилл|невилл
ALB|Дамблдор|дамблдор
HAG|Хагрид|хагрид
DOB|Добби|добби
VOL|Волан-де-Морт|волан|волдеморт|реддл
MIN|Макгонагалл|макгонагалл
BEL|Беллатриса|беллатрис
FLE|Флёр|флер|флёр
BIL|Билл|билл
FRE|Фред|фред
GEO|Джордж|джордж
GIN|Джинни|джинни
PET|Петунья|петунь
TRE|Трелони|трелони
BIN|Биннс|бинн?с
RIT|Рита Скитер|скитер
QUI|Квиррелл|квиррелл
UMR|Амбридж|амбридж
WAT|Эмма Уотсон|эмма|уотсон
FEL|Том Фелтон|фелтон
RAD|Дэниел Рэдклифф|рэдклифф|редклифф
RIC|Алан Рикман|рикман''',
'objects': '''POR|Портрет|портрет
QUD|Квиддич|квиддич
ART|Иллюстрация|иллюстрац|арты|артов
TRN|Поезд|поезд
TOR|Торт|торт
SPL|Заклинание|заклинан
HRX|Крестраж|крестраж
BOG|Боггарт|боггарт
PAT|Патронус|патронус
LCK|Медальон|медальон
ANI|Анимагия|анимаг
MIR|Зеркало|зеркал
WAN|Волшебная палочка|палочк
CLK|Часы|часов|часы
ALB|Фотоальбом|альбом
POT|Зелье|зель
SNT|Снитч|снитч
INV|Мантия-невидимка|манти.*невидим
SWD|Меч|меч[аоу]?\\b
PHX|Феникс|феникс|фоукс
DRG|Дракон|дракон
OWL|Сова|сов[ауы]\\b
WLF|Оборотень|оборотн
ELF|Домовик|домовик|домов.*эльф
CRU|Круциатус|круциат
SNW|Снежки|снежк
LET|Письмо|письм
HAT|Распределяющая шляпа|шляп
TMT|Маховик времени|маховик
HLL|Дары Смерти|дары смерти|дарах смерти''',
'places': '''LAK|Озеро|озер|озёр
HAL|Большой зал|большой зал|большом зал
SLY|Слизерин|слизерин
BUS|Ночной рыцарь|ночном рыцар|ночной рыцар
HOG|Хогвартс|хогвартс
CAV|Пещера|пещер
GRI|Гринготтс|гринготтс
AZK|Азкабан|азкабан
MIN|Министерство|министерств
FOR|Запретный лес|запретн.*лес
PLT|Платформа|платформ
CHM|Тайная комната|тайн.*комнат''',
'themes': '''FAM|Семья|семь|родител|мам[ау]|отец|матер
FEA|Страх|страх|боял|испуг|боится
LOV|Любовь|любов|любим|влюб
FRI|Дружба|друж|друз
SAC|Самопожертвование|пожертв|самопожертв
LOY|Преданность|предан|верност
BET|Предательство|предатель
DEA|Смерть|смерт|умер|погиб
LOG|Логика|логик|загадк
LON|Одиночество|одиноч|одинок
RED|Искупление|искуп|раская
POW|Власть|власт
FRE|Свобода|свобод|рабств
MEM|Память|памят|воспомин
CHO|Выбор|выбор|выбира
WRK|Работа|работ|расписани
JUS|Справедливость|справедлив
EDU|Образование|урок|учител|преподав
IDN|Идентичность|личност|идентич
MOR|Мораль|морал|оправд''',
'delivery': '''MEME|Мем|мем
XOV|Кроссовер|кроссовер
HUM|Юмор|😂|😅|😁|шутк|смешн|юмор
EMO|Эмоциональная подача|❤️|трогатель|горьк|слез|больно
DIF|Книга и фильм|в фильм|в книг|экранизац
THR|Теория|теори|возможно|предполож
DEB|Дискуссия|\\?|спор|как считаете
BTS|Закулисье|съемк|съёмк|актер|актёр|сценари|закулис|снимали
FIC|Фанфик|фанфик|драмион|\\bфф\\b
NOS|Ностальгия|детств|прошло.*лет
FCT|Деталь|детал|помните|оказывается''',
'direction': '''BOOK|Литература|достоевск|пушкин|преступлен|франкенштейн|маленьк.*принц|дориан|книг|литератур|робинзон|андреев|шариков|собачьем сердце
CAT|Авторский кот|\\bкот[ауе]?\\b|кош|котен|котён''',
'format': 'TXT|Текст|^$\nIMG|Изображение|^$\nVID|Видео|^$\nCAR|Карусель|^$'}

# Each recognizer requires every fragment. IDs remain fixed when wording changes.
EPISODES = [
 ('ron-toy-spider','Фред превращает игрушку Рона в паука',['рон','фред','паук|арахнофоб','плюш|медвед']),
 ('harry-letter-address','Адрес Гарри на письме из Хогвартса',['гарри','письм','адрес|чулан']),
 ('percy-return-battle','Возвращение Перси перед битвой',['перси','битв','вернул|возвращ']),
 ('dobby-ministry-warning','Добби колдует, предупреждение получает Гарри',['добби','министерств','несовершеннолетн|предупрежден']),
 ('molly-boggart','Боггарт Молли',['молли','боггарт']),
 ('sirius-death','Смерть Сириуса',['сириус','смерт|погиб|арка|завес']),
 ('sirius-mirror','Зеркало Сириуса',['сириус','зеркал']),
 ('regulus-horcrux','Регулус и крестраж',['регулус','крестраж|пещер|медальон']),
 ('kreacher-locket','Медальон Кикимера',['кикимер|кричер','медальон']),
 ('snape-bottles','Загадка Снегга с бутылочками',['снегг|снейп','бутыл|логик|загадк.*зель']),
 ('binns-death-teaching','Биннс продолжает преподавать после смерти',['бинн?с','умер|смерт|призрак']),
 ('molly-fabian-watch','Часы Фабиана для Гарри',['фабиан','час']),
 ('hagrid-photo-album','Альбом Хагрида',['хагрид','альбом']),
 ('fleur-bill-scars','Флёр и шрамы Билла',['флер|флёр','билл','шрам|ран']),
 ('rita-beetle-jar','Рита Скитер в банке',['скитер','жук|банк']),
 ('petunia-letter','Письмо Петуньи Дамблдору',['петунь','письм|написа']),
 ('twins-quirrell-snow','Снежки близнецов и Квиррелл',['снежк','квиррелл|тюрбан']),
 ('trelawney-greyback-ball','Трелони и хрустальный шар',['трелони','сивый|грейбек','шар']),
 ('luna-harry-escape','Полумна помогает Гарри уйти после битвы',['полумн','хрензляк']),
 ('emma-mouths-lines','Эмма Уотсон повторяет чужие реплики',['уотсон|эмма','реплик','повтор']),
 ('snape-neville-toad','Снегг испытывает зелье на Треворе',['снегг|снейп','жаб|тревор','зель']),
 ('marauders-animagi','Мародёры становятся анимагами',['анимаг','люпин|ремус']),
 ('dobby-bludger','Добби заколдовал бладжер',['добби','бладжер']),
 ('harry-first-broom','Первая метла Гарри от Сириуса',['сириус','метл','перв']),
]


def dictionary():
    out=[]
    for category, lines in VOCAB.items():
        for line in lines.splitlines():
            code,label,pattern=line.split('|',2)
            if category=='direction' and code=='CAT':
                pattern=r'\b(?:кот(?:а|у|ом|е|ы|ов|ик\w*|ен\w*)?|кош(?:к\w*|еч\w*))\b'
            out.append(dict(category=category,code=code,label=label,pattern=pattern))
    return out


def classify(text, fmt):
    folded=text.lower().replace('ё','е')
    codes={}
    positions=[]
    for item in dictionary():
        if item['category']=='format':continue
        match=re.search(item['pattern'].replace('ё','е'),folded)
        if match:
            codes.setdefault(item['category'],[]).append(item['code'])
            if item['category']=='characters':positions.append((match.start(),item['code']))
    codes['format']=[fmt]
    hypothetical=bool(re.search(r'литературн\w* эксперимент|альтернативн\w* сцен|воображаем\w*|не канон|что,? если',folded))
    from curation import query_episodes,review
    customized={g['id'] for g in review()[1].values() if g.get('pattern_sets') or g.get('negative_patterns')}
    episodes=[] if hypothetical else list(dict.fromkeys(query_episodes(text)+[e[0] for e in EPISODES if e[0] not in customized and all(re.search(p.replace('ё','е'),folded) for p in e[2])]))
    if 'sirius-mirror' in episodes:
        episodes.remove('sirius-mirror');episodes.insert(0,'sirius-mirror')
    primary=[c for _,c in sorted(positions)[:2]]
    # Labels are extractive: never assert generated canon facts.
    summary=re.sub(r'\s+',' ',text).strip()[:230]
    return dict(codes=codes,episode=episodes[0] if episodes else None,episodes=episodes,
                summary=summary,primary_characters=primary,
                secondary_characters=[c for _,c in positions if c not in primary],
                narrow_themes=episodes,classification_method='rules-v1',
                classification_review_required=True,
                content_mode='hypothetical' if hypothetical else 'unspecified',structure=None,
                structure_family='question' if text.strip().endswith('?') else 'list' if re.search(r'(?m)^\s*[1-9][.)]',text) else 'narrative')
