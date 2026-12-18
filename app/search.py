"""FAQ search: lexical, deterministic, and strict about relevance.

Ranking is deliberately simple so it can be explained. A query is reduced to its
content word-stems. An FAQ counts as a candidate only when a majority of those stems
appear in its *question*, or when every one of them appears across its question and
answer together; candidates scoring under 40% of the best match are then dropped as
too weak to be worth showing. Question hits outweigh answer hits, so an FAQ whose
question matches the query exactly always ranks first.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from .records import Faq

STOPWORDS = frozenset(
    """
    a an the and or but if of to in on at by for with from as is are was were be been
    being am do does did done i you he she it we they me him her us them my your his
    its our their this that these those there here what when where who whom which why
    how can could should would will shall may might must have has had get gets got need
    needs needed please also just too very so than then again once any some all up out
    over under not no much many per way
    """.split()  # noqa: SIM905 -- a paragraph of words reads better than a 70-item literal
)
MAX_RESULTS = 5
MIN_SHARE_OF_BEST = 0.4


def stem(word: str) -> str:
    """Strip common English suffixes so 'rescheduled', 'rescheduling' and
    'reschedule' compare equal. Deliberately small; it only has to be consistent."""
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith("sses"):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    if word.endswith("e") and len(word) > 4:
        word = word[:-1]
    return word


def normalize_text(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def content_terms(text: str) -> list[str]:
    return [stem(token) for token in normalize_text(text).split() if token not in STOPWORDS]


def rank(faqs: Sequence[Faq], query: str, limit: int = MAX_RESULTS) -> list[Faq]:
    """Return the FAQs that answer `query`, best first. Empty when nothing matches."""
    phrase = normalize_text(query)
    terms = list(dict.fromkeys(content_terms(query)))
    if not terms:
        return []
    needed = len(terms) // 2 + 1

    candidates: list[tuple[int, str, Faq]] = []  # (-score, faq_id, faq)
    for faq in faqs:
        question = set(content_terms(faq.question))
        answer = set(content_terms(faq.answer))
        category = set(content_terms(faq.category))
        in_question = [term for term in terms if term in question]
        in_answer = [term for term in terms if term in answer]
        every_term_found = len(set(in_question) | set(in_answer)) == len(terms)
        if len(in_question) < needed and not every_term_found:
            continue
        score = 5 * len(in_question) + len(in_answer) + sum(term in category for term in terms)
        question_text = normalize_text(faq.question)
        if question_text == phrase:
            score += 100
        elif phrase in question_text:
            score += 20
        candidates.append((-score, faq.faq_id, faq))

    best = max(-entry[0] for entry in candidates) if candidates else 0
    strong = [entry for entry in candidates if -entry[0] >= MIN_SHARE_OF_BEST * best]
    strong.sort(key=lambda entry: entry[:2])
    return [faq for _, _, faq in strong[:limit]]
