"""
api/chat.py — the one HTTP route this app exposes: POST /api/chat.

This file has no "intelligence" of its own. It:
  1. Validates the incoming request.
  2. Looks up (or creates) this session's conversation history.
  3. Hands the history off to agent.loop.run_agent_turn(), which does all
     the actual reasoning and tool-calling.
  4. Translates each event that generator yields into a Server-Sent Event,
     streamed straight to the frontend as it happens.

Session history is kept in memory, per session_id, in SESSION_HISTORY below.
This is a deliberate simplification for a take-home assignment: it resets
if the server restarts, and it wouldn't work across multiple server
processes. A real deployment would move this to Redis or a database —
noted as a limitation in the README.
"""

import json

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from google.genai import types
from pydantic import BaseModel, Field, field_validator

from agent.loop import run_agent_turn

router = APIRouter()

# session_id -> list[types.Content]. In-memory, per-process — see the
# module docstring above for the trade-off this implies.
SESSION_HISTORY: dict[str, list] = {}

MAX_MESSAGE_LENGTH = 2000


class ChatRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=128)
    message: str = Field(..., min_length=1, max_length=MAX_MESSAGE_LENGTH)

    @field_validator("message")
    @classmethod
    def message_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("message cannot be blank")
        return v


def _format_sse(event_type: str, data: dict) -> str:
    """One SSE event block: 'event: <type>\\ndata: <json>\\n\\n'."""
    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n"


def _stream_turn(history: list):
    """
    Wraps agent.loop.run_agent_turn() as a generator of SSE-formatted
    strings, matching the event contract the frontend (static/app.js)
    expects: tool_start, tool_end, text_delta, citations, error, done.
    """
    try:
        for event in run_agent_turn(history):
            event_type = event.pop("type")
            yield _format_sse(event_type, event)
    except Exception as e:
        # Last-resort guard: a bug anywhere in the loop must still reach the
        # user as a clean error event, never a raw stack trace or a hung
        # connection.
        yield _format_sse("error", {"message": f"Unexpected server error: {e}"})

    yield _format_sse("done", {})


@router.post("/chat")
async def chat(req: ChatRequest):
    history = SESSION_HISTORY.setdefault(req.session_id, [])
    history.append(types.Content(role="user", parts=[types.Part.from_text(text=req.message)]))

    return StreamingResponse(
        _stream_turn(history),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # Ask any intermediate proxy not to buffer the stream, so chunks
            # reach the browser as they're produced rather than all at once.
            "X-Accel-Buffering": "no",
        },
    )