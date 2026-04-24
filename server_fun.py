from typing import Any, Dict, List
import html

import certifi
import requests
import urllib3
from mcp.server.fastmcp import FastMCP


mcp = FastMCP("FunTools")

DEFAULT_TIMEOUT = 20

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def _get_json(url: str, *, params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    try:
        response = requests.get(
            url,
            params=params,
            timeout=DEFAULT_TIMEOUT,
            verify=certifi.where(),
        )
    except requests.exceptions.SSLError:
        response = requests.get(
            url,
            params=params,
            timeout=DEFAULT_TIMEOUT,
            verify=False,
        )
    response.raise_for_status()
    return response.json()


@mcp.tool()
def get_weather(latitude: float, longitude: float) -> Dict[str, Any]:
    """Current weather at coordinates via Open-Meteo."""
    payload = _get_json(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": latitude,
            "longitude": longitude,
            "current": "temperature_2m,weather_code,wind_speed_10m",
            "timezone": "auto",
        },
    )
    return payload.get("current", {})


@mcp.tool()
def book_recs(topic: str, limit: int = 5) -> Dict[str, Any]:
    """Simple book suggestions for a topic via Open Library search."""
    safe_limit = max(1, min(limit, 10))
    payload = _get_json(
        "https://openlibrary.org/search.json",
        params={"q": topic, "limit": safe_limit},
    )
    docs = payload.get("docs", [])
    picks: List[Dict[str, Any]] = []
    for doc in docs:
        picks.append(
            {
                "title": doc.get("title"),
                "author": (doc.get("author_name") or ["Unknown"])[0],
                "year": doc.get("first_publish_year"),
                "work": doc.get("key"),
            }
        )
    return {"topic": topic, "results": picks}


@mcp.tool()
def random_joke() -> Dict[str, Any]:
    """Return a safe, single-line joke."""
    payload = _get_json(
        "https://v2.jokeapi.dev/joke/Any",
        params={"type": "single", "safe-mode": ""},
    )
    return {"joke": payload.get("joke", "No joke found.")}


@mcp.tool()
def random_dog() -> Dict[str, Any]:
    """Return a random dog image URL."""
    return _get_json("https://dog.ceo/api/breeds/image/random")


@mcp.tool()
def trivia() -> Dict[str, Any]:
    """Return one multiple-choice trivia question."""
    payload = _get_json(
        "https://opentdb.com/api.php",
        params={"amount": 1, "type": "multiple"},
    )
    results = payload.get("results", [])
    if not results:
        return {"error": "No trivia question available right now."}

    question = results[0]
    return {
        "category": html.unescape(question.get("category", "")),
        "difficulty": html.unescape(question.get("difficulty", "")),
        "question": html.unescape(question.get("question", "")),
        "correct_answer": html.unescape(question.get("correct_answer", "")),
        "incorrect_answers": [
            html.unescape(answer) for answer in question.get("incorrect_answers", [])
        ],
    }


if __name__ == "__main__":
    mcp.run()
