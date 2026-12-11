"""
agent/loop.py — the agent loop.

This is a plain Python generator, not a framework. It is the one place in
the whole app that talks to the LLM; everything else (tools, API routes,
frontend) is intentionally "dumb" by comparison.

High level, each call to run_agent_turn():
  1. Send the conversation history + both tool schemas to Gemini.
  2. If Gemini responds with text -> stream it out, turn is done.
  3. If Gemini responds with one or more tool calls -> run them, feed the
     results back into the conversation, and go back to step 1 so Gemini can
     see the results and either call another tool or write a final answer.
  4. Hard cap of MAX_ITERATIONS passes through this loop, so a confused
     model can never hang a request forever.

`history` is a list of google.genai `types.Content` objects, owned and
persisted by the caller (api/chat.py) per session. This function appends to
it in place — the model's turns and every tool result — so the next call in
the same session sees everything that happened before (this is what makes
"what about tomorrow?" resolve correctly).
"""

from datetime import date

from google import genai
from google.genai import types

from .config import get_gemini_api_key
from .tools import ALL_TOOLS, dispatch

MAX_ITERATIONS = 5
MODEL_NAME = "gemini-3.5-flash-lite"

_client = None


def _client_instance():
    global _client
    if _client is None:
        _client = genai.Client(api_key=get_gemini_api_key())
    return _client


def _system_instruction() -> str:
    # The model has no inherent sense of "today" — left unguided, it reasons
    # as if the present is still its training cutoff, which is exactly what
    # causes it to under-trust fresh web_search results for anything
    # time-sensitive ("the last final", "current champion", etc.).
    today_str = date.today().strftime("%A, %B %d, %Y")
    return (
        f"Today's date is {today_str}. Your own training knowledge may be "
        "stale or simply wrong about anything that changes over time: "
        "winners, scores, rankings, prices, schedules, or ongoing events. "
        "For any question involving words like 'latest', 'last', 'current', "
        "'most recent', 'this week', 'now', or an ongoing competition, you "
        "must call web_search and base your answer strictly on the "
        "returned results — not on what you already believe. If a search "
        "result conflicts with your prior assumption, trust the search "
        "result: it reflects the real current state of the world, and your "
        "training data does not."
    )


def _tool_config():
    return types.GenerateContentConfig(
        tools=[types.Tool(function_declarations=ALL_TOOLS)],
        system_instruction=_system_instruction(),
    )


def run_agent_turn(history: list):
    """
    Runs one full turn of the agent loop (which may involve several LLM
    calls if tools are used) and yields event dicts as things happen:

        {"type": "tool_start", "tool": str, "args": dict}
        {"type": "tool_end",   "tool": str, "summary": str}
        {"type": "text_delta", "delta": str}
        {"type": "citations",  "sources": [{"title": str, "url": str}, ...]}
        {"type": "error",      "message": str}

    `history` must already include the latest user message when this is
    called.
    """
    client = _client_instance()
    collected_citations = []

    for _ in range(MAX_ITERATIONS):
        try:
            stream = client.models.generate_content_stream(
                model=MODEL_NAME,
                contents=history,
                config=_tool_config(),
            )
        except Exception as e:
            yield {"type": "error", "message": f"The model couldn't be reached: {e}"}
            return

        text_so_far = ""
        function_calls = []
        # Gemini 3.x attaches a thought_signature to function-call parts
        # (and sometimes a trailing text part) that MUST be sent back
        # verbatim on the next call, or the API rejects the request with a
        # 400. So we keep the real Part objects the SDK returns, rather
        # than rebuilding "equivalent" parts ourselves — rebuilding them
        # silently drops the signature.
        raw_parts = []

        try:
            for chunk in stream:
                candidates = getattr(chunk, "candidates", None) or []
                if not candidates:
                    continue
                parts = candidates[0].content.parts or []
                for part in parts:
                    raw_parts.append(part)
                    if getattr(part, "text", None):
                        text_so_far += part.text
                        yield {"type": "text_delta", "delta": part.text}
                    fc = getattr(part, "function_call", None)
                    if fc:
                        function_calls.append(fc)
        except Exception as e:
            yield {"type": "error", "message": f"Streaming from the model failed: {e}"}
            return

        # Record what the model actually said/asked for — using the exact
        # parts it returned — so the next loop iteration (if any) and the
        # next user turn both see it, signatures intact.
        if raw_parts:
            history.append(types.Content(role="model", parts=raw_parts))

        if not function_calls:
            # Plain answer, no (more) tools needed — turn is done.
            if collected_citations:
                yield {"type": "citations", "sources": collected_citations}
            return

        # Execute every requested tool call, then feed ALL results back in
        # one turn before looping again. (Gemini can ask for several tools
        # at once — e.g. weather + search for the "outdoor match" case —
        # and every call must get a matching response before the next
        # generate_content call.)
        response_parts = []
        for fc in function_calls:
            args = dict(fc.args)
            yield {"type": "tool_start", "tool": fc.name, "args": args}

            result = dispatch(fc.name, args)
            yield {"type": "tool_end", "tool": fc.name, "summary": _summarize(fc.name, result)}

            if fc.name == "web_search" and isinstance(result, dict):
                for r in result.get("results", []):
                    collected_citations.append({"title": r.get("title"), "url": r.get("url")})

            response_parts.append(types.Part.from_function_response(name=fc.name, response=result))

        history.append(types.Content(role="user", parts=response_parts))

    # Hit MAX_ITERATIONS without a final answer — stop instead of hanging.
    yield {
        "type": "text_delta",
        "delta": (
            "I wasn't able to fully resolve this after several tool calls — "
            "could you rephrase or simplify the request?"
        ),
    }


def _summarize(tool_name: str, result: dict) -> str:
    """One-line human summary shown in the UI's collapsed tool strip."""
    if "error" in result:
        return f"{tool_name} failed: {result.get('message', result['error'])}"

    if tool_name == "get_weather":
        if result.get("when") == "now":
            return f"{result['location']}: {result['condition']}, {result['temperature_c']}°C"
        return (
            f"{result['location']} ({result.get('when')}): {result.get('condition')}, "
            f"{result.get('temp_min_c')}–{result.get('temp_max_c')}°C"
        )

    if tool_name == "web_search":
        n = len(result.get("results", []))
        q = result.get("query", "")
        return f'Found {n} result(s) for "{q}"' if n else f'No results for "{q}"'

    return "Done"