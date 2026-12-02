"""Validate library v2 indexes and optionally refresh derived count fields.

Usage:
    python tools/validate_index.py
    python tools/validate_index.py --write
"""

import argparse
import json
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "docs"


def load_json(path):
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def dump_json(path, data):
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def require(cond, message, errors):
    if not cond:
        errors.append(message)


def validate(write=False):
    errors = []
    sentence_total = 0
    explanation_total = 0
    shot_total = 0
    root_path = DOCS / "library.json"
    root = load_json(root_path)
    require(root.get("version") == 2, "root.version must be 2", errors)
    require(bool(root.get("series")), "root.series must be non-empty", errors)

    for si, series in enumerate(root.get("series", []), 1):
        label = "series #%d" % si
        require(bool(series.get("name")), label + " missing name", errors)
        index_field = series.get("index")
        require(bool(index_field), label + " missing index", errors)
        if not index_field:
            continue
        series_path = (DOCS / index_field).resolve()
        require(series_path.is_file(), label + " index not found: " + index_field, errors)
        if not series_path.is_file():
            continue
        series_doc = load_json(series_path)
        require(series_doc.get("name") == series.get("name"), label + " name mismatch", errors)
        books = series_doc.get("books", [])
        require(bool(books), label + " books must be non-empty", errors)

        article_total = 0
        for bi, book in enumerate(books, 1):
            book_label = "%s book #%d" % (label, bi)
            require(bool(book.get("name")), book_label + " missing name", errors)
            child = book.get("index")
            require(bool(child), book_label + " missing index", errors)
            if not child:
                continue
            book_path = (series_path.parent / child).resolve()
            require(book_path.is_file(), book_label + " index not found: " + child, errors)
            if not book_path.is_file():
                continue
            book_doc = load_json(book_path)
            require(book_doc.get("name") == book.get("name"), book_label + " name mismatch", errors)
            articles = book_doc.get("articles", [])
            require(bool(articles), book_label + " articles must be non-empty", errors)
            for ai, article in enumerate(articles, 1):
                article_label = "%s article #%d" % (book_label, ai)
                target = article.get("file")
                require(bool(target), article_label + " missing file", errors)
                if not target:
                    continue
                article_path = (book_path.parent / target).resolve()
                require(article_path.is_file(), article_label + " file not found: " + target, errors)
                if article_path.is_file():
                    try:
                        data = load_json(article_path)
                        require(bool(data.get("sentences")), article_label + " empty sentences", errors)
                        for sn, sentence in enumerate(data.get("sentences", []), 1):
                            sentence_total += 1
                            if "explanation" in sentence:
                                value = sentence.get("explanation")
                                require(isinstance(value, str) and bool(value.strip()),
                                        "%s sentence #%d explanation must be non-empty string" % (article_label, sn), errors)
                                explanation_total += 1
                            if "shot" in sentence:
                                value = sentence.get("shot")
                                require(isinstance(value, str) and bool(value.strip()),
                                        "%s sentence #%d shot must be non-empty string" % (article_label, sn), errors)
                                if isinstance(value, str) and value.strip():
                                    shot_path = (article_path.parent / value).resolve()
                                    require(shot_path.is_file() and shot_path.stat().st_size > 200,
                                            "%s sentence #%d shot file not found: %s" % (article_label, sn, value), errors)
                                shot_total += 1
                    except (ValueError, OSError) as exc:
                        errors.append(article_label + " unreadable: %s" % exc)
            actual = len(articles)
            article_total += actual
            if write:
                book["articleCount"] = actual
            else:
                require(book.get("articleCount") == actual,
                        "%s articleCount %r != %d" % (book_label, book.get("articleCount"), actual),
                        errors)

        if write:
            series["bookCount"] = len(books)
            series["articleCount"] = article_total
        else:
            require(series.get("bookCount") == len(books),
                    "%s bookCount %r != %d" % (label, series.get("bookCount"), len(books)),
                    errors)
            require(series.get("articleCount") == article_total,
                    "%s articleCount %r != %d" % (label, series.get("articleCount"), article_total),
                    errors)
        if write:
            dump_json(series_path, series_doc)

    if write:
        dump_json(root_path, root)

    if errors:
        for err in errors:
            print("ERROR:", err)
        raise SystemExit(1)

    total = sum(s.get("articleCount", 0) for s in root["series"])
    books = sum(s.get("bookCount", 0) for s in root["series"])
    print("OK: %d series / %d books / %d articles; explanation %d/%d sentences; shot %d/%d sentences" % (
        len(root["series"]), books, total, explanation_total, sentence_total, shot_total, sentence_total))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="rewrite derived count fields")
    validate(parser.parse_args().write)
