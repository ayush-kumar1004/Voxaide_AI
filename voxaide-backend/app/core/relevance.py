"""Shared lexical evidence for ranking and extractive fallback."""
import re
import unicodedata

STOP = set("""a an the in on at to for of with is are was were be been do does did
have has had can could will would shall should and or but so if what which who whom
this that these those am it its you your i me my we our us they them their how why
when where about please tell also any more much give know क्या है का की के में कितने हैं""".split())


def tokens(text):
    # Preserve combining marks in words such as वारंटी. Treat X-1 and X1 alike.
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"(?<=[a-z])[-‐‑](?=[0-9])", "", text)
    words = "".join(ch if ch.isalnum() or unicodedata.category(ch).startswith("M")
                    else " " for ch in text).split()
    return [w for w in words if w not in STOP]


def models(words):
    return {w for w in words if re.fullmatch(r"[a-z]+\d+[a-z0-9]*", w)}


def score(query, text):
    terms = tokens(query)
    if not terms:
        return 0.0
    document = tokens(text)
    found = set(document)
    if not models(terms).issubset(found):
        return 0.0
    overlap = len(set(terms) & found) / len(set(terms))
    pairs = set(zip(terms, terms[1:]))
    bonus = 0.15 if pairs.intersection(zip(document, document[1:])) else 0
    return min(1.0, overlap + bonus)
