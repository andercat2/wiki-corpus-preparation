"""Статистика сырого и очищенного корпусов.

    python3 src/analyze.py
"""
import json
import re
import statistics
from collections import Counter
from pathlib import Path

from wikiclean import clean_article

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / 'data/raw/articles/articles_raw_1000.jsonl'
CLEAN = ROOT / 'data/processed/articles_cleaned.jsonl'

RAW_PATTERNS = {  # элемент разметки -> регулярное выражение
    'шаблоны {{…}}': r'\{\{',
    'вики-ссылки [[…]]': r'\[\[',
    'файлы и изображения': r'\[\[\s*(?:Файл|File|Изображение|Image)\s*:',
    'категории': r'\[\[\s*(?:Категория|Category)\s*:',
    'сноски <ref>': r'<ref[\s>/]',
    'внешние ссылки [http…]': r'\[https?://',
    'голые URL': r'(?<![\[=|/])https?://',
    'таблицы {|…|}': r'^\s*\{\|',
    'HTML-комментарии': r'<!--',
    'прочие HTML-теги': r'<(?!ref|!--)/?[a-zA-Z]+',
    '<br>': r'<br',
    'HTML-сущности (&nbsp; …)': r'&[a-zA-Z#0-9]+;',
    'формулы <math>': r'<math',
    'галереи <gallery>': r'<gallery',
    "жирный/курсив ''": r"''",
    'заголовки разделов': r'^=+[^=].*=+\s*$',
    'списки (* #)': r'^[*#]',
    'знак ударения U+0301': '\u0301',
    'неразрывный пробел U+00A0': '\u00a0',
    'нулевой ширины / мягкий перенос': '[\u200b-\u200f\u2060\ufeff\u00ad]',
    'магические слова __…__': r'__[A-ZА-Я]+__',
    'функции парсера {{#…}}': r'\{\{\s*#',
}

LEFTOVERS = {  # чего не должно остаться в итоговом тексте
    '{{ или }}': r'\{\{|\}\}', '[[ или ]]': r'\[\[|\]\]', "''": r"''", '<тег>': r'</?[a-zA-Z]+[\s/>]',
    'HTML-сущность': r'&[a-zA-Z#0-9]+;', 'URL': r'https?://', 'строка таблицы |…': r'^[|!]',
    'атрибут style=': r'\b(?:style|align|colspan|rowspan|bgcolor)\s*=', 'U+0301 / U+00A0': '[\u0301\u00a0]',
}


def load(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f]


def table(rows, header):
    lines = ['| ' + ' | '.join(header) + ' |', '|' + '---|' * len(header)]
    cell = lambda v: str(v).replace('|', '\\|')
    return '\n'.join(lines + ['| ' + ' | '.join(map(cell, r)) + ' |' for r in rows])


def describe_raw(raw):
    texts = [r['text'] for r in raw]
    lens = [len(t) for t in texts]
    print('## Сырой корпус\n')
    print(f"- записей: {len(raw)}, поля: {sorted(Counter(k for r in raw for k in r))}")
    print(f"- уникальных page_id: {len({r['page_id'] for r in raw})}, заголовков: {len({r['title'] for r in raw})}")
    print(f"- пустых текстов: {sum(not t.strip() for t in texts)}, "
          f"редиректов: {sum(bool(re.match(r'#(REDIRECT|перенаправление)', t, re.IGNORECASE)) for t in texts)}, "
          f"дублей текста: {len(texts) - len(set(texts))}")
    ts = sorted(r['revision_timestamp'] for r in raw)
    print(f'- ревизии: {ts[0]} … {ts[-1]}')
    print(f'- длина text, симв.: мин {min(lens)}, медиана {int(statistics.median(lens))}, макс {max(lens)}\n')

    rows = []
    for name, pattern in RAW_PATTERNS.items():
        rx = re.compile(pattern, re.MULTILINE)
        rows.append((name, sum(bool(rx.search(t)) for t in texts), sum(len(rx.findall(t)) for t in texts)))
    print(table(rows, ['элемент', 'статей', 'вхождений']), '\n')

    names = Counter()
    for t in texts:
        names.update({m.group(1).strip().lower() for m in re.finditer(r'\{\{\s*([^|{}\n]+?)\s*(?=[|}\n])', t)})
    print(f'Разных шаблонов: {len(names)}. Самые частые (по числу статей):\n')
    print(', '.join(f'{n} ({c})' for n, c in names.most_common(40)), '\n')

    headings = Counter(m.group(1) for t in texts for m in re.finditer(r'^==+\s*(.*?)\s*==+\s*$', t, re.MULTILINE))
    print('Частые заголовки разделов:', ', '.join(f'{h} ({c})' for h, c in headings.most_common(15)), '\n')


def describe_clean(raw, clean):
    print('## Очищенный корпус\n')
    same = [(r['page_id'], r['title']) for r in raw] == [(c['page_id'], c['title']) for c in clean]
    print(f'- записей: {len(clean)}; page_id и title совпадают с исходными (в том же порядке): {same}')
    raw_len = sum(len(r['text']) for r in raw)
    clean_len = sum(len(c['text']) for c in clean)
    lens = [len(c['text']) for c in clean]
    print(f'- объём текста: {raw_len:,} -> {clean_len:,} симв. ({clean_len / raw_len:.0%})'.replace(',', ' '))
    print(f'- длина text: мин {min(lens)}, медиана {int(statistics.median(lens))}, макс {max(lens)}; '
          f'короче 300 симв.: {sum(n < 300 for n in lens)}')
    print(f"- страниц неоднозначностей: {sum(c['is_disambiguation'] for c in clean)}")
    print(f"- с инфобоксом: {sum(bool(c['infobox']) for c in clean)}, с категориями: "
          f"{sum(bool(c['categories']) for c in clean)}")
    print(f"- разделов на статью (медиана): {statistics.median(len(c['sections']) for c in clean)}\n")

    rows = []
    for name, pattern in LEFTOVERS.items():
        rx = re.compile(pattern, re.MULTILINE)
        rows.append((name, sum(bool(rx.search(c['text'])) for c in clean)))
    print('Остатки разметки в итоговом text (число статей):\n')
    print(table(rows, ['что ищем', 'статей']), '\n')

    dropped = Counter()
    for r in raw:
        dropped.update(clean_article(r['text'])[1].dropped.keys())
    print('Удалённые шаблоны (по числу статей):', ', '.join(f'{n} ({c})' for n, c in dropped.most_common(30)))


if __name__ == '__main__':
    raw = load(RAW)
    describe_raw(raw)
    if CLEAN.exists():
        describe_clean(raw, load(CLEAN))
