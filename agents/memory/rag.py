"""Лексический поиск по разделам шпаргалки тренажёра."""
import json
from pathlib import Path
import re

NOTES = json.loads(Path(__file__).with_name("notes.json").read_text(encoding="utf-8"))


def retrieve_note(question: str):
    words = set(re.findall(r"\w+|//|%", question.casefold().replace("ё", "е")))

    def matches(tag):
        if tag.isascii():
            return tag in words
        return any(word.startswith(tag) for word in words)

    ranked = [(sum(matches(tag) for tag in note["tags"].split()), note) for note in NOTES]
    score, best = max(ranked, key=lambda pair: pair[0])
    return best if score else None
