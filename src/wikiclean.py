"""Raw wikitext русской Википедии -> чистый текст с разделами, инфобокс, категории.

Сделал через стандартную библиотеку. Как пример на который смотрел - парсер: mwparserfromhell Порядок обработки:
<math>/<nowiki> -> сноски и комментарии -> шаблоны -> вики-ссылки ->
таблицы -> внешние ссылки, HTML, оформление -> Unicode и пробелы -> разделы. Ужас как тут много всего
"""
import html
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

# ------------------------------------------------------------------ справочники

KEEP_TAGS = 'nowiki|math|chem|ce|pre|code|syntaxhighlight|source'  # содержимое — текст
DROP_TAGS = 'ref|gallery|timeline|references|imagemap|mapframe|graph|templatestyles|score'

FILE_NS = {'файл', 'file', 'изображение', 'image', 'медиа', 'media'}
CATEGORY_NS = {'категория', 'category'}

SERVICE_SECTIONS = {'примечания', 'комментарии', 'сноски', 'литература', 'ссылки',
                    'внешние ссылки', 'см. также', 'источники', 'источник', 'галерея'}

DISAMBIG = {'неоднозначность', 'многозначность', 'disambig', 'список однофамильцев',
            'список полных тёзок', 'список тёзок', 'однофамильцы-тёзки'}

# служебные поля инфобоксов: масштаб карты, подписи на карте, дубли для таблиц, размеры картинок
INFOBOX_SKIP = re.compile(r'coord|^c? ?в регион$|в таблице$|ширина|^(lat|lon)_dir$', re.IGNORECASE)

MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля',
          'августа', 'сентября', 'октября', 'ноября', 'декабря']


def _first(p, n):
    return p[0] if p else ''


def _label(p, n):  # {{нп5|Статья|Текст|en|Original}} -> Текст или Статья
    return p[1] if len(p) > 1 and p[1] else _first(p, n)


def _join(sep):
    return lambda p, n: sep.join(x for x in p if x)


def _date(p, n):  # {{ДатаРождения|5|3|1900}} -> 5 марта 1900
    try:
        d, m, y = (int(x) for x in p[:3])
        return f'{d} {MONTHS[m - 1]} {y}'
    except (ValueError, IndexError):
        return ' '.join(p[:3])


def _const(s):
    return lambda p, n: s


# Шаблоны, которые выводят текст статьи. Все остальные удаляются:
# это сноски, оформление, навигация, служебные плашки, иконки флагов.
TEMPLATES = {
    '!': _const('|'), '=': _const('='), 'nbsp': _const(' '), '-': _const('\n'),
    'rus': _const('Россия'), 'urs': _const('СССР'), 'ussr': _const('СССР'), 'usa': _const('США'),
    'км2': _const('км²'), 'актёр': _const('актёр'), 'актриса': _const('актриса'),
    'н. в.': _const('н. в.'), 'н.в.': _const('н. в.'), 'нв': _const('н. в.'),
    'м.': _const('М.'), 'м': _const('М.'), 'л.': _const('Л.'), 'спб.': _const('СПб.'),
    'lang': lambda p, n: p[1] if len(p) > 1 else '', 'langi': lambda p, n: p[1] if len(p) > 1 else '',
    'цитата': lambda p, n: p[0] if p else n.get('текст', ''),
    'нихонго': lambda p, n: f'{p[0]} ({p[1]})' if len(p) > 1 and p[1] else _first(p, n),
    'bt-ruslat': lambda p, n: f'{p[0]} ({p[1]})' if len(p) > 1 and p[0] else _join(' ')(p[1:], n),
    'bt-latrus': lambda p, n: f'{p[0]} ({p[1]})' if len(p) > 1 and p[1] else _first(p, n),
    'сс2': lambda p, n: f'{p[3]} ({p[0]}) {p[1]} {p[2]}' if len(p) > 3 and p[3] else ' '.join(p[:3]),
    'спортивная карьера': lambda p, n: '\n'.join(' — '.join(p[i:i + 3]) for i in range(0, len(p), 3)),
    'численность населения': lambda p, n: '; '.join(f'{k}: {v}' for k, v in n.items() if k.isdigit()),
    'tracklist': lambda p, n: '\n'.join(f'{i}. {n[f"title{i}"]}' for i in range(1, 100) if n.get(f'title{i}')),
}
for _names, _fn in [
    ('nl nobr nowrap s nts число sub sup small big center comment abbr флагификация flagcountry сс3 '
     'мр мс месторождения местосмерти место_рождения место_смерти турнир', _first),
    ('iw нп нп3 нп4 нп5 не_переведено не_переведено_3 не_переведено_5', _label),
    ('родился умер умерла др дс датарождения датасмерти дата_рождения дата_смерти date', _date),
    ('num bt btname учёная_степень церковная_учёная_степень', _join(' ')),
    ('вфильме вкфильме всериале вксериале вролях медаль', _join(' — ')),
]:
    for _name in _names.split():
        TEMPLATES[_name.replace('_', ' ')] = _fn

DROP = '\x01'  # след удалённого элемента; убирается в _normalize

MAGIC_FUNCTIONS = {'formatnum', 'lc', 'uc', 'lcfirst', 'ucfirst'}  # {{formatnum:123}} -> 123


@dataclass
class Page:
    """Что собирается по ходу очистки одной статьи."""
    lead_end: int = 0
    kept: list = field(default_factory=list)          #  фрагменты <math> и т. п.
    infobox: dict | None = None
    categories: list = field(default_factory=list)
    disambiguation: bool = False
    dropped: Counter = field(default_factory=Counter)  # удалённые шаблоны (для отчёта)


# ------------------------------------------------------------------ шаблоны {{ }}

def _top_level(text, open_='{{', close='}}'):
    """Позиции конструкций верхнего уровня с учётом вложенности."""
    spans, depth, start = [], 0, 0
    for m in re.finditer(re.escape(open_) + '|' + re.escape(close), text):
        if m.group() == open_:
            depth, start = depth + 1, (m.start() if depth == 0 else start)
        elif depth:
            depth -= 1
            if depth == 0:
                spans.append((start, m.end()))
    return spans


def _split_args(body):
    """Делит тело шаблона по '|' верхнего уровня (не внутри {{ }} и [[ ]])."""
    parts, depth, start = [], 0, 0
    for m in re.finditer(r'\{\{|\}\}|\[\[|\]\]|\|', body):
        tok = m.group()
        if tok in ('{{', '[['):
            depth += 1
        elif tok in ('}}', ']]'):
            depth = max(depth - 1, 0)
        elif depth == 0:
            parts.append(body[start:m.start()])
            start = m.end()
    parts.append(body[start:])
    return parts


def _expand(text, page, top=False):
    out, pos = [], 0
    for start, end in _top_level(text):
        out.append(text[pos:start])
        in_lead = top and start < page.lead_end
        out.append(_render_template(text[start + 2:end - 2], page, in_lead))
        pos = end
    out.append(text[pos:])
    return ''.join(out)


def _render_template(body, page, in_lead):
    raw_name, *args = _split_args(body)
    name = re.sub(r'[\s_]+', ' ', raw_name).strip()
    key = re.sub(r'^(шаблон|template):', '', name.lower())

    prefix, colon, rest = key.partition(':')
    if colon:  # функции парсера и магические слова
        return _expand(raw_name.split(':', 1)[1], page) if prefix in MAGIC_FUNCTIONS else DROP

    positional, named = [], {}
    for arg in args:
        k, eq, v = arg.partition('=')
        if eq and not re.search(r'[\[{<]', k):
            named[k.strip()] = v.strip()
        else:
            positional.append(arg.strip())

    if key in DISAMBIG:
        page.disambiguation = True
        return DROP
    if in_lead and page.infobox is None and sum(bool(v) for v in named.values()) >= 3:
        page.infobox = {'template': name, 'fields': _infobox_fields(named, page)}
        return DROP

    render = TEMPLATES.get(key) or (_first if key.startswith('lang-') else None)
    if render is None and re.fullmatch(r'[A-Z]{3}', name):  # {{GDR}}: флаг страны с кодом МОК
        return name
    if render is None and any(re.fullmatch(r'[IVX]+ века', p) for p in positional):
        return name  # {{геолог|Чехии|XIX века}}: шаблон-профессия выводит своё название
    if render is None:
        page.dropped[key] += 1
        return DROP
    return render([_expand(p, page) for p in positional], {k: _expand(v, page) for k, v in named.items()})


def _infobox_fields(named, page):
    fields = {}
    for k, v in named.items():
        if INFOBOX_SKIP.search(k):
            continue
        value = _fragment_to_text(_expand(v, page), page)
        value = '; '.join(line.lstrip('- ') for line in value.split('\n') if line.strip())
        if '|' in value and ' | ' not in value:  # «Статья{{!}}Текст» — собранная шаблоном ссылка
            value = value.split('|')[-1]
        if re.search(r'\w', value) and not re.search(r'\.(jpe?g|png|svg|gif|tiff?|webp)$|^\d+\s*px$', value, re.IGNORECASE):
            fields[k] = value
    return fields


# ------------------------------------------------------------------ ссылки и таблицы

def _render_link(match, page):
    target, pipe, label = match.group(1).partition('|')
    target = target.strip()
    namespace = target.split(':', 1)[0].strip().lower() if ':' in target else ''
    if namespace in FILE_NS:
        return DROP
    if namespace in CATEGORY_NS:
        page.categories.append(target.split(':', 1)[1].strip())
        return DROP
    if label.strip():
        return label
    if pipe:  # «трюк с вертикальной чертой»: [[Москва (река)|]] -> Москва
        return re.sub(r'\s*\(.*\)$', '', target)
    return target.lstrip(':').lstrip('#')


def _links(text, page):
    """[[...]] обрабатываются изнутри наружу: подпись к файлу может содержать ссылки."""
    pattern = re.compile(r'\[\[([^\[\]]*)\]\]')
    while True:
        text, n = pattern.subn(lambda m: _render_link(m, page), text)
        if not n:
            return text


def _table_rows(body):
    """Тело {| ... |} -> строки вида «ячейка | ячейка»."""
    rows, cells = [], []
    for line in body.split('\n')[1:]:  # первая строка — атрибуты таблицы
        line = line.strip()
        if line.startswith('|}'):
            continue
        if line.startswith('|-'):
            rows.append(cells)
            cells = []
        elif line.startswith('|+'):
            rows.append([line[2:]])
        elif line.startswith(('|', '!')):
            for cell in re.split(r'\|\||!!', line[1:]):
                attrs, bar, content = cell.partition('|')
                if bar and ('=' in attrs or not attrs.strip()):  # style="..." | текст
                    cell = content
                cells.append(cell)
        elif line:  # текст на отдельной строке (в т.ч. строки вложенной таблицы) — своя строка
            rows += [cells, [line]]
            cells = []
    rows.append(cells)
    lines = [' | '.join(c for c in map(_clean_cell, row) if c) for row in rows]
    return '\n'.join(line for line in lines if line)


def _clean_cell(cell):
    cell = re.sub(r'<br\s*/?>|' + DROP, ' ', cell, flags=re.IGNORECASE)
    cell = re.sub(r'\b(?:style|align|valign|colspan|rowspan|width|height|bgcolor|class|scope)'
                  r'\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s|]+)', '', cell)  # атрибуты без «|» после них
    return re.sub(r'\s+', ' ', cell).strip()


def _tables(text):
    pattern = re.compile(r'^[ \t]*\{\|((?:(?!^[ \t]*\{\|).)*?)^[ \t]*\|\}', re.MULTILINE | re.DOTALL)
    while True:  # изнутри наружу: таблицы бывают вложенными
        text, n = pattern.subn(lambda m: '\n\n' + _table_rows(m.group(1)) + '\n\n', text)
        if not n:
            break
    # строки таблиц, чьё начало {| выводит шаблон (например, {{electiontable}})
    orphan = re.compile(r'(?:^[ \t]*[|!].*(?:\n|$))+', re.MULTILINE)
    return orphan.sub(lambda m: '\n' + _table_rows('\n' + m.group()) + '\n', text)


# ------------------------------------------------------------------ текст

def _inline(text):
    text = re.sub(r'\[(?:https?:|ftp:)?//[^\s\]]*\s*([^\]]*)\]', r'\1', text)  # [url подпись]
    text = re.sub(r'(?:https?|ftp)://[^\s<>\[\]|]+', '', text)                 # голые URL
    text = re.sub(r"'{2,5}", '', text)                                          # ''курсив'', '''жирный'''
    text = re.sub(r'<br\s*/?>|</br>', '\n', text, flags=re.IGNORECASE)
    text = re.sub(r'</?[a-zA-Z][a-zA-Z0-9]*(?:\s[^<>]*)?/?>', '', text)        # прочие HTML-теги
    text = re.sub(r'__[A-ZА-ЯЁ_]+__', '', text)                                 # __NOTOC__ и т. п.
    text = re.sub(r'^[*#]+[:;]?[ \t]*', '- ', text, flags=re.MULTILINE)                 # маркированные списки
    text = re.sub(r'^[;:]+[ \t]*', '', text, flags=re.MULTILINE)                        # определения, отступы
    return re.sub(r'^-{4,}\s*$', '', text, flags=re.MULTILINE)                          # горизонтальная черта


def _normalize(text, page):
    text = re.sub(r'\{\{|\}\}|\[\[|\]\]|' + DROP, '', text)  # остатки несбалансированной разметки
    text = re.sub(r'\x00(\d+)\x00', lambda m: page.kept[int(m.group(1))], text)
    text = unicodedata.normalize('NFC', html.unescape(text))
    text = re.sub('[\u0300\u0301\u00ad\u200b-\u200f\u2060\ufeff]', '', text)  # ударения, мягкие переносы
    text = re.sub(r'[^\S\n]+', ' ', text)                                       # NBSP, табы -> пробел
    text = re.sub(r' *\n? *([,.;:!?)\]»])(?=\s|$)', r'\1', text)  # «слово\n.» после удалённой сноски
    text = re.sub(r' +([,.;:!?)\]»])', r'\1', text)
    text = re.sub(r'([(\[«]) +', r'\1', text)
    text = re.sub(r'\(\s*[,;:]?\s*\)', '', text)                                # пустые скобки
    text = re.sub(r'\(\s*[,;]\s*', '(', text)
    text = re.sub(r'\s*[,;]\s*\)', ')', text)
    text = re.sub(r' {2,}', ' ', text)
    lines = [line.strip() for line in text.split('\n')]
    text = '\n'.join(line if re.search(r'\w', line) else '' for line in lines)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def _fragment_to_text(text, page):
    return _normalize(_inline(_tables(_links(text, page))), page)


# ------------------------------------------------------------------ разделы

def _is_service(title):
    t = title.lower().replace('ё', 'е').strip(' .:')
    return all(part.strip(' .') in SERVICE_SECTIONS for part in re.split(r',| и ', t))


def _sections(text):
    parts = re.split(r'^(={1,6})\s*(.+?)\s*=+\s*$', text, flags=re.MULTILINE)
    sections = [{'title': '', 'level': 1, 'text': parts[0].strip()}]
    for i in range(1, len(parts), 3):
        sections.append({'title': parts[i + 1], 'level': len(parts[i]), 'text': parts[i + 2].strip()})

    kept, skip_below = [], None  # служебный раздел удаляется вместе с подразделами
    for s in sections:
        if skip_below is not None and s['level'] > skip_below:
            continue
        skip_below = s['level'] if s['title'] and _is_service(s['title']) else None
        if skip_below is None:
            kept.append(s)

    def has_content(i):  # раздел с текстом или с непустым подразделом
        if kept[i]['text']:
            return True
        for s in kept[i + 1:]:
            if s['level'] <= kept[i]['level']:
                return False
            if s['text']:
                return True
        return False

    return [s for i, s in enumerate(kept) if has_content(i) and (s['title'] or s['text'])]


# ------------------------------------------------------------------ точка входа

def clean_article(wikitext):
    """Возвращает (разделы, Page) для одной статьи."""
    page = Page()

    def protect(m):
        page.kept.append(m.group(2).strip())
        return f'\x00{len(page.kept) - 1}\x00'

    text = re.sub(rf'<({KEEP_TAGS})\b[^>]*>(.*?)</\1\s*>', protect, wikitext, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'<!--.*?(?:-->|$)', '', text, flags=re.DOTALL)
    text = re.sub(rf'<({DROP_TAGS})\b[^>]*/>', '', text, flags=re.IGNORECASE)
    text = re.sub(rf'<({DROP_TAGS})\b[^>]*>.*?</\1\s*>', '', text, flags=re.DOTALL | re.IGNORECASE)
    for _ in range(3):  # параметры шаблонов {{{1|...}}} в статьях — мусор
        text = re.sub(r'\{\{\{[^{}]*\}\}\}', '', text)

    heading = re.search(r'^=.+=\s*$', text, re.MULTILINE)
    bold = text.find("'''")
    page.lead_end = min(heading.start() if heading else len(text), bold if bold >= 0 else len(text))

    text = _fragment_to_text(_expand(text, page, top=True), page)
    return _sections(text), page
