"""
agent/search.py — the web_search tool implementation.

Uses the Brave Search API (https://api.search.brave.com). Requires
BRAVE_API_KEY, loaded via agent/config.py.
"""

import requests

from .config import get_brave_api_key

SEARCH_URL = "https://api.search.brave.com/res/v1/web/search"
TIMEOUT_SECONDS = 8
MAX_RESULTS = 5


def web_search(query: str) -> dict:
    """
    Searches the web for `query`. Returns a dict with a "results" list
    (each item: title, url, snippet), or a dict with an "error" key on
    failure — never raises.
    """
    try:
        resp = requests.get(
            SEARCH_URL,
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": get_brave_api_key(),
            },
            params={"q": query, "count": MAX_RESULTS},
            timeout=TIMEOUT_SECONDS,
        )
    except requests.exceptions.Timeout:
        return {"error": "timeout", "message": "The search service timed out."}
    except requests.exceptions.RequestException as e:
        return {"error": "upstream_error", "message": f"Search service failed: {e}"}

    if resp.status_code == 429:
        return {"error": "rate_limited", "message": "Search service rate limit hit. Try again shortly."}
    if resp.status_code != 200:
        return {"error": "upstream_error", "message": f"Search service returned status {resp.status_code}."}

    data = resp.json()
    web_results = (data.get("web") or {}).get("results") or []

    if not web_results:
        return {"query": query, "results": [], "note": "No results found for this query."}

    results = [
        {
            "title": r.get("title", ""),
            "url": r.get("url", ""),
            "snippet": r.get("description", ""),
        }
        for r in web_results[:MAX_RESULTS]
    ]
    return {"query": query, "results": results}