"""Tools: web_search (Tavily) and fetch_page (our own HTTP fetch, Tavily extract as fallback)."""
from urllib.parse import urlparse

import httpx
import trafilatura
from tavily import TavilyClient

from src.config import RULES

D = RULES["discovery"]
_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"}
_tavily = None
TAVILY_CALLS = {"search_advanced": 0, "search_basic": 0, "extract": 0}  # for cost per investor


def _client() -> TavilyClient:
    global _tavily
    _tavily = _tavily or TavilyClient()
    return _tavily


def host(url: str) -> str:
    """'https://www.rbl.bank.in/en' -> 'rbl.bank.in'. Exact host, no 'registered domain' guessing
    (Indian banks share the .bank.in suffix, so last-two-labels rules wrongly merge them)."""
    return urlparse(url if "//" in url else "//" + url).netloc.lower().split(":")[0].removeprefix("www.")


def blocked_domain(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(host == d or host.endswith("." + d) for d in D["blocked_domains"])


def web_search(query: str, depth: str | None = None, max_results: int | None = None) -> list[dict]:
    """Search results as [{url, title}], minus blocked domains (social media, document dumps)."""
    TAVILY_CALLS[f"search_{depth or D['search_depth']}"] += 1
    r = _client().search(query, max_results=max_results or D["results_per_search"],
                         search_depth=depth or D["search_depth"])
    return [{"url": x["url"], "title": x.get("title", "")} for x in r["results"] if not blocked_domain(x["url"])]


def fetch_page(url: str) -> dict:
    """Load a page ourselves. If blocked/paywalled/timeout, ask Tavily extract. A 404/410 is never rescued."""
    status, text, date, via, html, title, final_url = None, "", None, "direct", "", "", url
    try:
        r = httpx.get(url, headers=_UA, follow_redirects=True, timeout=D["fetch_timeout_seconds"])
        status, final_url = r.status_code, str(r.url)
        if status == 200:
            html = r.text
            text = trafilatura.extract(html) or ""
            meta = trafilatura.extract_metadata(html)
            date, title = (meta.date, meta.title or "") if meta else (None, "")
    except httpx.HTTPError as e:
        status = type(e).__name__
    if len(text) < D["min_page_chars"] and status not in (404, 410):
        try:
            TAVILY_CALLS["extract"] += 1
            res = _client().extract(urls=[url])["results"]
            if res and len(res[0].get("raw_content") or "") > len(text):
                text, via = res[0]["raw_content"], "tavily_extract"
        except Exception:
            pass
    return {"url": url, "final_url": final_url, "status": str(status), "via": via, "text": text, "html": html,
            "title": title, "date": date, "ok": len(text) >= D["min_page_chars"]}
