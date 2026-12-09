"""Очистка корпуса: из data/raw/articles/articles_raw_1000.jsonl к -> data/processed/articles_cleaned.jsonl

    python3 src/prepare_corpus.py [input] [output]
"""
import json
import sys
from pathlib import Path

from wikiclean import clean_article

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'data/raw/articles/articles_raw_1000.jsonl'
DST = ROOT / 'data/processed/articles_cleaned.jsonl'


def to_record(raw):
    sections, page = clean_article(raw['text'])
    blocks = []
    for s in sections:
        if s['title']:
            blocks.append('#' * s['level'] + ' ' + s['title'])
        if s['text']:
            blocks.append(s['text'])
    return {
        'page_id': raw['page_id'],
        'title': raw['title'],
        'revision_timestamp': raw['revision_timestamp'],
        'is_disambiguation': page.disambiguation or raw['title'].endswith('(значения)'),
        'text': '\n\n'.join(blocks),
        'sections': sections,
        'infobox': page.infobox,
        'categories': list(dict.fromkeys(page.categories)),
    }


def main(src=SRC, dst=DST):
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(src, encoding='utf-8') as fin, open(dst, 'w', encoding='utf-8') as fout:
        for line in fin:
            fout.write(json.dumps(to_record(json.loads(line)), ensure_ascii=False) + '\n')
            n += 1
    print(f'{n} статей -> {dst}')


if __name__ == '__main__':
    main(*sys.argv[1:3])
