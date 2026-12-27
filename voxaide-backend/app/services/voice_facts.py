"""Bounded, read-only evidence for simple browser-voice price questions."""
import re
import unicodedata

from app.core.relevance import tokens


_AMOUNT = re.compile(
    r"(₹|\bINR\b|\$|\bUSD\b|€|\bEUR\b|£|\bGBP\b)\s*(\d[\d,]*(?:\.\d+)?)", re.I
)
_CURRENCIES = {"₹": "inr", "$": "usd", "€": "eur", "£": "gbp"}
_PRICE_QUERY = re.compile(
    r"\b(?:prices?|costs?|fees?|how much|charges?|kitne\s+me(?:in)?|kitna|kitni|daam)\b"
    r"|कीमत|क़ीमत|प्राइस|खर्च|शुल्क|कितने\s+में|कितना|कितनी", re.I
)
_OTHER_INTENT = re.compile(
    r"\b(?:and\s+(?:also|can|what|when|where|how)|also tell|or how|book|schedule|reschedule|cancel|"
    r"appointment|confirm|available|refund|order|payment|pay|lookup|urgent|emergency|spark\w*|smoke|"
    r"burn\w*|fire|shock|gas leak|bleed\w*|pain|help me|ignore|tax|discount|insurance|include\w*)\b"
    r"|बुक|अपॉइंटमेंट|रद्द|भुगतान|आपात|खून|दर्द|धुआँ|आग|छूट|शामिल", re.I
)


def price_facts(chunks):
    """Only offer exact sentences when the compact evidence has one clear amount."""
    facts = {}
    amounts = set()
    for chunk in chunks:
        for sentence in re.split(r"(?<=[.?!।])\s+|\n+", chunk["content"]):
            sentence = sentence.strip()
            found = _AMOUNT.findall(sentence)
            for currency, amount in found:
                amounts.add((_CURRENCIES.get(currency, currency.casefold()), amount.rstrip(",").replace(",", "")))
            if len(found) == 1 and 10 <= len(sentence) <= 210:
                facts[sentence] = {**chunk, "quote": sentence}
    if len(amounts) != 1 or len(facts) > 8:
        return ()
    return tuple(facts.values())


def is_simple_price_question(message):
    return (len(message) <= 220 and message.count("?") <= 1
            and bool(_PRICE_QUERY.search(message)) and not _OTHER_INTENT.search(message))


_GENERIC = set("""clinic service price prices costs cost fees fee visit charges charge
like routine professional indian rupees inr kitne kitna kitni mein me hai hoti pe aapki aapke ki ka daam
दाम प्राइस कीमत क्लिनिक रुपये रुपया विज़िट अपने आपकी हमारे सकता जान करवाने""".split())
_ROMAN_HINDI = re.compile(r"\b(?:aapke|aapki|aap|daant|safai|kitne|kitna|kitni|mein|hai|hain|hoti|ki|ka|kya|nahi|aur)\b", re.I)
_EXCLUSION = re.compile(r"\b(?:does not include|doesn't include|excludes)\s+([^.!?;]+)", re.I)
_ASK_INCLUDED = re.compile(r"does (?:that|this|the) (?:price|fee|cost) include (.+?)\??", re.I)
_ASK_BILLING_UNIT = re.compile(
    r"is (?:that|this|the) (?:price|fee|cost) (?:per|for (?:each|every)) (visit|session|appointment)\??", re.I
)


def topic_terms(text):
    for word in set(tokens(text)) - _GENERIC:
        stem = "".join(ch for ch in unicodedata.normalize("NFKD", word) if not unicodedata.combining(ch)
                       and ch.isalpha())
        minimum = 2 if re.search(r"[\u0900-\u097f]", stem) else 4
        if len(stem) >= minimum:
            yield stem


def writing_style(text):
    if re.search(r"[\u0900-\u097f]", text):
        return "devanagari"
    if len(set(_ROMAN_HINDI.findall(text.casefold()))) >= 2:
        return "roman_hindi"
    return "latin"


def match_price_fact(message, facts):
    """Trust only clear overlaps with the service named in an exact source quote."""
    if not facts or not is_simple_price_question(message):
        return None
    query = tuple(topic_terms(message))
    style = writing_style(message)
    ranked = []
    for fact in facts:
        quote = fact["quote"]
        terms = tuple(topic_terms(quote))
        matched = {q for q in query if any(t.startswith(q) or q.startswith(t) for t in terms)}
        if len(matched) >= 2:
            same_style = writing_style(quote) == style
            ranked.append(((len(matched), same_style), fact))
    ranked.sort(key=lambda entry: entry[0], reverse=True)
    if ranked and (len(ranked) == 1 or ranked[0][0] > ranked[1][0]):
        return ranked[0][1]
    return None


def exclusion_facts(chunks):
    for source in chunks:
        for sentence in re.split(r"(?<=[.?!।])\s+|\n+", source["content"]):
            if len(sentence) <= 210 and (match := _EXCLUSION.search(sentence)):
                yield {**source, "quote": sentence.strip(), "excluded_terms": set(topic_terms(match[1])),
                       "subject_terms": set(topic_terms(sentence[:match.start()]))}


def match_price_followup(message, previous, chunks):
    """Resolve a narrow follow-up only against the previously cited, current price source."""
    source_context = previous.get("metadata", {}).get("voice_price_context") if previous.get("role") == "assistant" else None
    if not source_context:
        return None
    same_document = [chunk for chunk in chunks if chunk["document_id"] == source_context.get("document_id")]
    price = next((fact for fact in price_facts(same_document)
                  if fact["chunk_id"] == source_context.get("chunk_id")
                  and fact["quote"] == source_context.get("quote")), None)
    if not price:
        return None
    message = message.strip()
    if match := _ASK_BILLING_UNIT.fullmatch(message):
        billing_unit = match[1]
        if re.search(rf"\b(?:per|for each) {billing_unit}\b", price["quote"], re.I) and not re.search(
                r"\b(?:not|unless|except)\b", price["quote"], re.I):
            return price, source_context
    if match := _ASK_INCLUDED.fullmatch(message):
        asked = set(topic_terms(match[1]))
        if not asked or _OTHER_INTENT.search(match[1]):
            return None
        anchored = set(topic_terms(price["quote"]))
        matches = [fact for fact in exclusion_facts(same_document)
                   if fact["subject_terms"] and fact["subject_terms"] <= anchored
                   and asked & fact["excluded_terms"] and asked <= anchored | fact["excluded_terms"]]
        if len(matches) == 1:
            return matches[0], source_context
    return None
