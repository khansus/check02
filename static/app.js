// ---------------------------------------------------------------------------
// Tool-Using Agent — frontend
//
// No framework, no build step. This file is responsible for exactly three
// things:
//   1. Sending the user's message to POST /api/chat
//   2. Reading the streamed Server-Sent-Events response as it arrives
//   3. Turning each event into the right bit of UI (text, a tool-activity
//      strip, citation chips, or an error banner)
//
// The backend does ALL of the thinking (which tool to call, when, etc).
// This file has zero "intelligence" in it — it's a dumb renderer for events
// the agent loop produces.
// ---------------------------------------------------------------------------

const messagesEl = document.getElementById("messages");
const composerEl = document.getElementById("composer");
const inputEl = document.getElementById("input");
const sendBtn = document.getElementById("send-btn");
const chatEl = document.getElementById("chat");

// A random session id, kept for the life of this tab. The backend keeps
// conversation history in memory, keyed by this id, so follow-ups like
// "what about tomorrow?" resolve correctly. (Limitation: history is lost if
// the server restarts, or if you open a new tab — see README.)
const sessionId =
  sessionStorage.getItem("session_id") ||
  (() => {
    const id = crypto.randomUUID();
    sessionStorage.setItem("session_id", id);
    return id;
  })();

// ---------------------------------------------------------------------------
// Composer: textarea auto-grow + enter-to-send (shift+enter = newline)
// ---------------------------------------------------------------------------

inputEl.addEventListener("input", () => {
  inputEl.style.height = "auto";
  inputEl.style.height = Math.min(inputEl.scrollHeight, 160) + "px";
});

inputEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    composerEl.requestSubmit();
  }
});

composerEl.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = inputEl.value.trim();
  if (!text) return;
  inputEl.value = "";
  inputEl.style.height = "auto";
  sendMessage(text);
});

// ---------------------------------------------------------------------------
// Rendering helpers
// ---------------------------------------------------------------------------

function scrollToBottom() {
  chatEl.scrollTop = chatEl.scrollHeight;
}

function addUserMessage(text) {
  const el = document.createElement("div");
  el.className = "msg msg--user";
  el.innerHTML = `<div class="msg__bubble"></div>`;
  el.querySelector(".msg__bubble").textContent = text;
  messagesEl.appendChild(el);
  scrollToBottom();
}

// Creates the (empty) assistant message shell this turn will stream into.
// Returns handles to the pieces we'll update as events arrive.
function startAssistantMessage() {
  const el = document.createElement("div");
  el.className = "msg msg--assistant";
  el.innerHTML = `
    <div class="tool-slot"></div>
    <div class="msg__bubble"><span class="thinking"><span></span><span></span><span></span></span></div>
    <div class="citations-slot"></div>
  `;
  messagesEl.appendChild(el);
  scrollToBottom();
  return {
    toolSlot: el.querySelector(".tool-slot"),
    bubble: el.querySelector(".msg__bubble"),
    citationsSlot: el.querySelector(".citations-slot"),
    textStarted: false,
  };
}

// A human-readable one-liner for a tool call, shown collapsed by default.
function describeToolCall(tool, args) {
  if (tool === "get_weather") {
    const when = args.days_ahead > 0 ? `in ${args.days_ahead} day(s)` : "right now";
    return `Checking weather in ${args.location} (${when})`;
  }
  if (tool === "web_search") {
    return `Searching the web for "${args.query}"`;
  }
  return `Calling ${tool}`;
}

function addToolActivity(toolSlot, tool, args) {
  const strip = document.createElement("div");
  strip.className = "tool";
  strip.dataset.tool = tool;
  strip.innerHTML = `
    <button type="button" class="tool__head">
      <span class="tool__dot tool__dot--spin"></span>
      <span class="tool__label">${escapeHtml(describeToolCall(tool, args))}</span>
      <span class="tool__chevron">&#8250;</span>
    </button>
    <div class="tool__body">${escapeHtml(JSON.stringify(args, null, 2))}</div>
  `;
  strip.querySelector(".tool__head").addEventListener("click", () => {
    strip.classList.toggle("tool--open");
  });
  toolSlot.appendChild(strip);
  scrollToBottom();
  return strip;
}

function finishToolActivity(strip, summary) {
  strip.querySelector(".tool__dot").classList.remove("tool__dot--spin");
  strip.querySelector(".tool__label").textContent = summary.label;
  const body = strip.querySelector(".tool__body");
  body.textContent = summary.detail;
}

function appendTextDelta(assistantMsg, delta) {
  if (!assistantMsg.textStarted) {
    assistantMsg.bubble.innerHTML = ""; // clear the "thinking" dots
    assistantMsg.textStarted = true;
  }
  assistantMsg.bubble.append(delta);
  scrollToBottom();
}

function addCitations(assistantMsg, sources) {
  if (!sources || sources.length === 0) return;
  const row = document.createElement("div");
  row.className = "citations";
  for (const src of sources) {
    const a = document.createElement("a");
    a.className = "citation";
    a.href = src.url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = src.title || src.url;
    row.appendChild(a);
  }
  assistantMsg.citationsSlot.appendChild(row);
  scrollToBottom();
}

function showError(message) {
  const el = document.createElement("div");
  el.className = "error";
  el.textContent = message;
  messagesEl.appendChild(el);
  scrollToBottom();
}

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str;
  return div.innerHTML;
}

function setComposerBusy(busy) {
  inputEl.disabled = busy;
  sendBtn.disabled = busy;
}

// ---------------------------------------------------------------------------
// Core: send a message, stream the response
// ---------------------------------------------------------------------------

async function sendMessage(text) {
  addUserMessage(text);
  const assistantMsg = startAssistantMessage();
  setComposerBusy(true);

  // Map of tool_name -> the DOM strip currently open for it, so a later
  // tool_end event knows which strip to update.
  const openToolStrips = {};

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, message: text }),
    });

    if (!response.ok || !response.body) {
      throw new Error(`Server returned ${response.status}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      // SSE events are separated by a blank line. Process every complete
      // event in the buffer, keep any trailing partial event for next read.
      const parts = buffer.split("\n\n");
      buffer = parts.pop();

      for (const part of parts) {
        const evt = parseSseEvent(part);
        if (evt) handleEvent(evt, assistantMsg, openToolStrips);
      }
    }
  } catch (err) {
    showError(
      "Something went wrong talking to the agent. Please try again. " +
        `(${err.message})`
    );
  } finally {
    setComposerBusy(false);
    inputEl.focus();
  }
}

// Parses one raw "event: x\ndata: {...}" block into { type, data }.
function parseSseEvent(rawBlock) {
  let type = "message";
  let dataLine = "";
  for (const line of rawBlock.split("\n")) {
    if (line.startsWith("event:")) type = line.slice(6).trim();
    if (line.startsWith("data:")) dataLine += line.slice(5).trim();
  }
  if (!dataLine) return null;
  try {
    return { type, data: JSON.parse(dataLine) };
  } catch {
    return null;
  }
}

function handleEvent(evt, assistantMsg, openToolStrips) {
  switch (evt.type) {
    case "tool_start": {
      const strip = addToolActivity(assistantMsg.toolSlot, evt.data.tool, evt.data.args);
      openToolStrips[evt.data.tool] = strip;
      break;
    }
    case "tool_end": {
      const strip = openToolStrips[evt.data.tool];
      if (strip) {
        finishToolActivity(strip, {
          label: evt.data.summary,
          detail: evt.data.summary,
        });
      }
      break;
    }
    case "text_delta":
      appendTextDelta(assistantMsg, evt.data.delta);
      break;
    case "citations":
      addCitations(assistantMsg, evt.data.sources);
      break;
    case "error":
      showError(evt.data.message);
      break;
    case "done":
      // nothing to do — stream is complete
      break;
  }
}
