"""
agent/tools.py — the two tools the agent is allowed to use, and a single
dispatch() function that executes them.

The `description` fields below are what the LLM actually reads to decide
*when* to call each tool — they matter as much as the Python implementation.
Vague descriptions here are the most common cause of the model picking the
wrong tool (or no tool), so keep them specific.
"""

from .search import web_search
from .weather import get_weather

WEATHER_TOOL = {
    "name": "get_weather",
    "description": (
        "Get current conditions or a short-term (0-2 day) forecast for a "
        "specific place. Use this whenever the user asks about temperature, "
        "rain, forecast, or general weather conditions for a named location. "
        "Do not use this for historical weather or long-range forecasts."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "location": {
                "type": "string",
                "description": "A city name, optionally with state/country, e.g. 'Bengaluru' or 'Hyderabad, India'.",
            },
            "days_ahead": {
                "type": "integer",
                "description": "0 for current conditions/today, 1 for tomorrow, 2 for the day after. Defaults to 0.",
            },
        },
        "required": ["location"],
    },
}

SEARCH_TOOL = {
    "name": "web_search",
    "description": (
        "Search the web for current information: news, facts, events, scores, "
        "schedules, or anything else that may have happened or changed recently. "
        "Always use this for questions containing words like 'latest', 'last', "
        "'current', 'most recent', or about any ongoing competition or event — "
        "your own training knowledge is frequently stale or wrong about these, "
        "even when it feels confident. Once you have results, answer from them "
        "directly rather than falling back on what you already believed."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "A focused search query capturing what the user wants to know.",
            },
        },
        "required": ["query"],
    },
}

ALL_TOOLS = [WEATHER_TOOL, SEARCH_TOOL]

_DISPATCH = {
    "get_weather": get_weather,
    "web_search": web_search,
}


def dispatch(tool_name: str, args: dict) -> dict:
    """
    Executes a tool call by name with the given arguments.

    Never raises: any problem (unknown tool, malformed args, unexpected
    exception inside the tool) comes back as a dict with an "error" key, so
    the agent loop always has something valid to hand back to the LLM.
    """
    fn = _DISPATCH.get(tool_name)
    if fn is None:
        return {"error": "unknown_tool", "message": f"No such tool: {tool_name}"}

    try:
        return fn(**args)
    except TypeError as e:
        # Malformed / missing arguments from the LLM.
        return {"error": "bad_arguments", "message": f"Invalid arguments for {tool_name}: {e}"}
    except Exception as e:
        # Last-resort guard — a bug in a tool must never crash the server.
        return {"error": "tool_failed", "message": f"{tool_name} failed unexpectedly: {e}"}