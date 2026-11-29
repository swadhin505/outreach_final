"""Fact verification as plain code: is the quote really on the page, with the same numbers?"""
import re

from rapidfuzz import fuzz

from src.config import RULES
from src.safety import acronyms, norm_org

D = RULES["discovery"]
_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def _norm(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-").replace(" ", " ")
    return re.sub(r"\s+", " ", s).strip().lower()


def _numbers(s: str) -> set[str]:
    return {n.replace(",", "") for n in _NUM.findall(s)}


def check_fact(value: str, quote: str, page: str) -> tuple[bool, str]:
    """(verified, reason). Quote must fuzzy-match the page; every number must match exactly."""
    q, p = _norm(quote), _norm(page)
    if len(q) < 20:
        return False, "quote too short"
    score = fuzz.partial_ratio(q, p)
    if score < D["quote_match_threshold"]:
        return False, f"quote not on page ({score:.0f})"
    if missing := _numbers(quote) - _numbers(page):
        return False, f"numbers not on page: {sorted(missing)}"
    if missing := _numbers(value) - _numbers(quote):
        return False, f"value has numbers not in quote: {sorted(missing)}"
    return True, f"quote match {score:.0f}"


def name_in(name: str, text: str) -> bool:
    return fuzz.partial_ratio(norm_org(name), _norm(text)) >= D["name_match_threshold"]


def mentions(name: str, text: str) -> bool:
    """Name (fuzzy) or one of its acronyms (exact word) appears in the text."""
    return name_in(name, text) or bool(acronyms(name) & set(re.sub(r"[^a-z0-9 ]", " ", _norm(text)).split()))


def named_near_quote(name: str, quote: str, page: str, window: int = 300) -> bool:
    """The org is named in the quote, or within `window` characters of where the quote sits on the page
    ('SBI Life ... The insurer committed Rs 50 crore' still counts; a quote about someone else doesn't)."""
    if mentions(name, quote):
        return True
    p = _norm(page)
    at = fuzz.partial_ratio_alignment(_norm(quote), p)
    return bool(at) and mentions(name, p[max(0, at.dest_start - window): at.dest_end + window])


if __name__ == "__main__":
    page = "IFC will invest $25 million in Trifecta Capital's fourth venture debt fund, the company said."
    assert check_fact("$25 million", "IFC will invest $25 million in Trifecta Capital's fourth venture debt fund", page)[0]
    assert not check_fact("$250 million", "IFC will invest $250 million in Trifecta Capital's fourth venture debt fund", page)[0]
    assert not check_fact("$40 million", "IFC will invest $25 million in Trifecta Capital's fourth venture debt fund", page)[0]
    assert not check_fact("x", "IFC is the largest pension fund in Canada and loves startups", page)[0]
    assert name_in("International Finance Corp", "The International Finance Corporation (IFC) said")
    long_page = ("SBI Life Insurance reported strong results this year. " + "Filler text about markets. " * 4 +
                 "The insurer committed Rs 50 crore to a venture debt fund in March." + " Unrelated news follows." * 40)
    assert named_near_quote("SBI Life Insurance", "The insurer committed Rs 50 crore to a venture debt fund", long_page)
    assert not named_near_quote("HDFC Life", "The insurer committed Rs 50 crore to a venture debt fund", long_page)
    print("verify ok")
