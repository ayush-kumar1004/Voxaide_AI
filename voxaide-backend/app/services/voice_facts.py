"""Bounded, read-only evidence for simple browser-voice price questions."""
import re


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
