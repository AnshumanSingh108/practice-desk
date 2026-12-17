"""Tiny text helpers shared by retrieval and the answer gate (no external NLP dependency)."""
import re

STOP = set("""a an the of to in on for and or is are was were be been what which who whom whose when where why how do does did
can could should would will shall may might must this that these those it its by with from at as about into than then
there their they them we our you your i me my not no any all if so such per under over after before between within
tell give show find please""".split())
_TOK = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*")


def stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def tokens(text: str) -> list[str]:
    return _TOK.findall(text.lower())


def content_terms(text: str) -> list[str]:
    """Distinct, stemmed, non-stopword terms in order of appearance."""
    seen, out = set(), []
    for t in tokens(text):
        if t in STOP:
            continue
        s = stem(t)
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def coverage(terms: list[str], text: str) -> float:
    if not terms:
        return 0.0
    have = {stem(t) for t in tokens(text)}
    return sum(1 for t in terms if t in have) / len(terms)
