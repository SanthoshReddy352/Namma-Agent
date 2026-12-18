"""Phase 22.4: full-duplex realtime voice (OpenAI Realtime, Gemini Live).

When the chat's model comes from a provider that has a realtime speech API, the voice orb
talks to it directly: microphone audio streams up, the model's voice streams back, and you
can interrupt it mid-sentence. Otherwise the orb uses the usual path (dictation → the agent →
read-aloud), which stays the fallback for every provider.

The realtime model is only the voice. It has one tool, ``ask_agent``: anything that needs
the assistant's tools, memory or approvals is handed to the normal agent turn (the browser
sends it over /ws like any message, so approval cards and the audit trail work as always)
and the answer is spoken back.

``/ws/realtime`` (server/api.py) bridges the browser and an adapter here:
  browser → server: binary PCM16 mono 16 kHz; JSON {"type": "tool_result", call_id, name, text}
                    and {"type": "stop"}
  server → browser: binary PCM16 mono 24 kHz (the model's voice); JSON events
                    ready | user_text | assistant_text | handoff {call_id, name, request, doom} |
                    doom_step {name, ok} | turn_done | interrupted | error {message}

Phase 26.8 (Doom's live path, ``/ws/realtime?doom=1``): the adapter also sends screen frames
(about one a second, only when the picture changed; Gemini Live's realtime video input, an
``input_image`` item for OpenAI Realtime) and the live model gets ``doom_look`` and ``doom_do``
beside ``ask_agent``; the server runs those itself (a risky step is refused there and goes to
``ask_agent`` with ``doom: true``, where the panel asks). The user talking over the model
(barge-in) stops its voice and pauses Doom's actions. ``ask_agent``'s ``doom`` flag sends a
computer task to Doom's panel instead of a chat (the voice orb's wake word).
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
from dataclasses import dataclass
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

import numpy as np

from namma_agent.core.logger import logger

IN_RATE = 16000       # what the browser sends
OUT_RATE = 24000      # what both APIs send back

DEFAULT_MODELS = {"google": "gemini-live-2.5-flash-preview", "openai": "gpt-realtime"}

HANDOFF_TOOL = {
    "name": "ask_agent",
    "description": ("Hand a request to the full assistant, which can use tools (files, web, email, "
                    "calendar, the phone, reminders), memory and the owner's approvals. Use it for "
                    "anything beyond small talk or a fact you are sure of. Returns the assistant's answer."),
    "parameters": {"type": "object", "properties": {
        "request": {"type": "string", "description": "What the owner asked, in full, in their words."},
        "doom": {"type": "boolean", "description": "True when the request is something to do on the "
                 "owner's computer screen (click, type, scroll, open or use an app's window): Doom, "
                 "the screen agent, does it in front of them."}},
        "required": ["request"]},
}
FRAME_EVERY_S = 1.0


def instructions(name: str) -> str:
    return (f"You are {name}, the owner's personal assistant, speaking with them by voice. Keep replies short "
            "and natural, the way people talk. The owner may mix English with an Indian language; answer in "
            "the language they used. For anything that needs an action, a lookup, their files, messages, "
            "calendar, reminders or memory, call ask_agent with their request and then say its answer briefly. "
            "Never claim you did something unless ask_agent said it was done.")


@dataclass
class RealtimeSpec:
    provider: str          # google | openai
    model: str
    api_key: str
    base_url: str = ""


def resolve(config: dict, provider_type: str, api_key_env: str = "", base_url: str = "") -> tuple[Optional[RealtimeSpec], str]:
    """Which realtime API the current chat model allows: (spec, "") or (None, why not)."""
    rc = ((config.get("voice") or {}).get("realtime")) or {}
    mode = str(rc.get("mode", "auto")).lower()
    if mode == "off":
        return None, "Realtime voice is turned off (voice.realtime.mode)."
    ptype = (provider_type or "").lower()
    if ptype in ("google", "gemini"):
        key = os.environ.get(api_key_env or "GOOGLE_API_KEY", "") or os.environ.get("GEMINI_API_KEY", "")
        if not key:
            return None, f"Gemini Live needs {api_key_env or 'GOOGLE_API_KEY'} in .env."
        return RealtimeSpec("google", rc.get("google_model") or DEFAULT_MODELS["google"], key), ""
    if ptype == "openai" and not (base_url or "").strip().rstrip("/").replace("https://api.openai.com/v1", ""):
        key = os.environ.get(api_key_env or "OPENAI_API_KEY", "")
        if not key:
            return None, f"OpenAI Realtime needs {api_key_env or 'OPENAI_API_KEY'} in .env."
        return RealtimeSpec("openai", rc.get("openai_model") or DEFAULT_MODELS["openai"], key), ""
    return None, "The chat's model has no realtime voice API, so voice uses dictation, the agent and read-aloud."


def resample(pcm16: bytes, src: int, dst: int) -> bytes:
    if src == dst or not pcm16:
        return pcm16
    a = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32)
    n = int(len(a) * dst / src)
    out = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
    return np.clip(out, -32768, 32767).astype(np.int16).tobytes()


# ── adapters: each turns one provider's session into the events above ──────────

class Adapter:
    """connect() → then send_audio / send_frame / send_tool_result / events() / close()."""
    extra_tools: list = []
    async def connect(self) -> None: ...
    async def send_audio(self, pcm16_16k: bytes) -> None: ...
    async def send_frame(self, jpeg: bytes) -> None: ...
    async def send_tool_result(self, call_id: str, name: str, text: str) -> None: ...
    def events(self) -> AsyncIterator[dict]: ...
    async def close(self) -> None: ...


class GeminiLive(Adapter):
    def __init__(self, spec: RealtimeSpec, name: str, client: Any = None, extra_tools: Optional[list] = None):
        self.spec, self.name = spec, name
        self.extra_tools = list(extra_tools or [])
        self._client = client
        self._cm = None
        self.session = None

    async def connect(self) -> None:
        from google.genai import types
        if self._client is None:
            from google import genai
            self._client = genai.Client(api_key=self.spec.api_key)
        config = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=instructions(self.name),
            tools=[{"function_declarations": [HANDOFF_TOOL, *self.extra_tools]}],
            input_audio_transcription={}, output_audio_transcription={},
        )
        self._cm = self._client.aio.live.connect(model=self.spec.model, config=config)
        self.session = await self._cm.__aenter__()

    async def send_audio(self, pcm16_16k: bytes) -> None:
        from google.genai import types
        await self.session.send_realtime_input(audio=types.Blob(data=pcm16_16k, mime_type=f"audio/pcm;rate={IN_RATE}"))

    async def send_frame(self, jpeg: bytes) -> None:
        from google.genai import types
        await self.session.send_realtime_input(video=types.Blob(data=jpeg, mime_type="image/jpeg"))

    async def send_tool_result(self, call_id: str, name: str, text: str) -> None:
        from google.genai import types
        await self.session.send_tool_response(function_responses=[
            types.FunctionResponse(id=call_id, name=name, response={"result": text})])

    async def events(self) -> AsyncIterator[dict]:
        while True:                       # receive() ends after each turn; a session has many
            got = False
            async for msg in self.session.receive():
                got = True
                for ev in gemini_events(msg):
                    yield ev
            if not got:
                return

    async def close(self) -> None:
        if self._cm is not None:
            try:
                await self._cm.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
            self._cm = None


def gemini_events(msg) -> list[dict]:
    out: list[dict] = []
    sc = getattr(msg, "server_content", None)
    if sc is not None:
        if getattr(sc, "interrupted", False):
            out.append({"type": "interrupted"})
        mt = getattr(sc, "model_turn", None)
        for part in (getattr(mt, "parts", None) or []):
            blob = getattr(part, "inline_data", None)
            if blob is not None and getattr(blob, "data", None):
                out.append({"type": "audio", "pcm": blob.data})
        it = getattr(sc, "input_transcription", None)
        if it is not None and getattr(it, "text", None):
            out.append({"type": "user_text", "text": it.text})
        ot = getattr(sc, "output_transcription", None)
        if ot is not None and getattr(ot, "text", None):
            out.append({"type": "assistant_text", "text": ot.text})
        if getattr(sc, "turn_complete", False):
            out.append({"type": "turn_done"})
    tc = getattr(msg, "tool_call", None)
    for fc in (getattr(tc, "function_calls", None) or []):
        out.append(_call(getattr(fc, "id", "") or "", getattr(fc, "name", ""), dict(getattr(fc, "args", None) or {})))
    return out


def _call(call_id: str, name: str, args: dict) -> dict:
    """A tool call from the live model: ask_agent is a hand-off to the browser; any other (Doom's
    tools) runs on the server."""
    if name == "ask_agent" or not name:
        return {"type": "handoff", "call_id": call_id, "name": name or "ask_agent",
                "request": str(args.get("request", "")), "doom": bool(args.get("doom"))}
    return {"type": "tool", "call_id": call_id, "name": name, "args": args}


class OpenAIRealtime(Adapter):
    def __init__(self, spec: RealtimeSpec, name: str, client: Any = None, extra_tools: Optional[list] = None):
        self.spec, self.name = spec, name
        self.extra_tools = list(extra_tools or [])
        self._client = client
        self._cm = None
        self.conn = None

    async def connect(self) -> None:
        if self._client is None:
            from openai import AsyncOpenAI
            self._client = AsyncOpenAI(api_key=self.spec.api_key)
        self._cm = self._client.realtime.connect(model=self.spec.model)
        self.conn = await self._cm.__aenter__()
        await self.conn.session.update(session={
            "type": "realtime", "instructions": instructions(self.name),
            "audio": {"input": {"format": {"type": "audio/pcm", "rate": OUT_RATE},
                                "transcription": {"model": "whisper-1"},
                                "turn_detection": {"type": "server_vad"}},
                      "output": {"format": {"type": "audio/pcm", "rate": OUT_RATE}}},
            "tools": [{"type": "function", **t} for t in (HANDOFF_TOOL, *self.extra_tools)],
        })

    async def send_audio(self, pcm16_16k: bytes) -> None:
        pcm = resample(pcm16_16k, IN_RATE, OUT_RATE)
        await self.conn.input_audio_buffer.append(audio=base64.b64encode(pcm).decode())

    async def send_frame(self, jpeg: bytes) -> None:
        # An image in the conversation; no response is asked for (the next speech turn sees it).
        await self.conn.conversation.item.create(item={"type": "message", "role": "user", "content": [
            {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}]})

    async def send_tool_result(self, call_id: str, name: str, text: str) -> None:
        await self.conn.conversation.item.create(item={"type": "function_call_output", "call_id": call_id, "output": text})
        await self.conn.response.create()

    async def events(self) -> AsyncIterator[dict]:
        async for ev in self.conn:
            for out in openai_events(ev):
                yield out

    async def close(self) -> None:
        if self._cm is not None:
            try:
                await self._cm.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
            self._cm = None


def openai_events(ev) -> list[dict]:
    t = getattr(ev, "type", "")
    if t in ("response.output_audio.delta", "response.audio.delta"):
        return [{"type": "audio", "pcm": base64.b64decode(ev.delta)}]
    if t in ("response.output_audio_transcript.delta", "response.audio_transcript.delta"):
        return [{"type": "assistant_text", "text": ev.delta}]
    if t == "conversation.item.input_audio_transcription.completed":
        return [{"type": "user_text", "text": ev.transcript}]
    if t == "input_audio_buffer.speech_started":
        return [{"type": "interrupted"}]
    if t == "response.function_call_arguments.done":
        try:
            args = json.loads(ev.arguments or "{}")
        except ValueError:
            args = {}
        return [_call(ev.call_id, ev.name, args if isinstance(args, dict) else {})]
    if t == "response.done":
        return [{"type": "turn_done"}]
    if t == "error":
        err = getattr(ev, "error", None)
        return [{"type": "error", "message": getattr(err, "message", "") or "The realtime service reported an error."}]
    return []


def make_adapter(spec: RealtimeSpec, name: str, extra_tools: Optional[list] = None) -> Adapter:
    cls = GeminiLive if spec.provider == "google" else OpenAIRealtime
    return cls(spec, name, extra_tools=extra_tools)


# ── the bridge: one browser socket ⇄ one adapter ───────────────────────────────

async def bridge(adapter: Adapter, recv: Callable[[], Awaitable[dict]],
                 send_json: Callable[[dict], Awaitable[None]], send_bytes: Callable[[bytes], Awaitable[None]],
                 run_tool: Optional[Callable[[str, dict], Awaitable[tuple[bool, str]]]] = None,
                 next_frame: Optional[Callable[[], Optional[bytes]]] = None,
                 on_interrupt: Optional[Callable[[], None]] = None,
                 frame_every: float = FRAME_EVERY_S) -> None:
    """Run until the browser stops or either side closes. ``recv`` returns the next browser
    message as {"bytes": b} or {"text": s} (Starlette's websocket.receive shape) or
    {"type": "websocket.disconnect"}.

    26.8 (Doom's live path): ``run_tool(name, args) → (ok, text)`` runs the live model's own tool
    calls; ``next_frame()`` gives a new screen picture (JPEG) or None when nothing changed;
    ``on_interrupt()`` is called when the user talks over the model."""
    try:
        await adapter.connect()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[realtime] connect failed: %s", exc)
        await send_json({"type": "error", "message": "The realtime voice service couldn't be reached."})
        return
    await send_json({"type": "ready"})

    async def upstream():
        while True:
            msg = await recv()
            if msg.get("type") == "websocket.disconnect":
                return
            if msg.get("bytes"):
                await adapter.send_audio(msg["bytes"])
            elif msg.get("text"):
                try:
                    data = json.loads(msg["text"])
                except ValueError:
                    continue
                if data.get("type") == "stop":
                    return
                if data.get("type") == "tool_result":
                    await adapter.send_tool_result(str(data.get("call_id", "")), str(data.get("name", "ask_agent")),
                                                   str(data.get("text", ""))[:8000])

    async def downstream():
        async for ev in adapter.events():
            if ev["type"] == "audio":
                await send_bytes(ev["pcm"])
            elif ev["type"] == "tool":
                if run_tool is None:
                    ok, text = False, f"{ev['name']} isn't available here; use ask_agent."
                else:
                    try:
                        ok, text = await run_tool(ev["name"], ev.get("args") or {})
                    except Exception as exc:  # noqa: BLE001 — the model hears the error
                        ok, text = False, str(exc)
                await adapter.send_tool_result(ev["call_id"], ev["name"], str(text)[:8000])
                await send_json({"type": "doom_step", "name": ev["name"], "ok": bool(ok)})
            else:
                if ev["type"] == "interrupted" and on_interrupt is not None:
                    try:
                        on_interrupt()
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("[realtime] barge-in hook failed: %s", exc)
                await send_json(ev)

    async def frames():
        while True:
            jpeg = next_frame() if next_frame is not None else None
            if jpeg:
                await adapter.send_frame(jpeg)
            await asyncio.sleep(frame_every)

    up = asyncio.create_task(upstream())
    down = asyncio.create_task(downstream())
    tasks = {up, down}
    pics = asyncio.create_task(frames()) if next_frame is not None else None
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if pics is not None:
            pics.cancel()
        for t in pending:
            t.cancel()
        for t in done:
            exc = t.exception()
            if exc:
                logger.warning("[realtime] session ended: %s", exc)
                try:
                    await send_json({"type": "error", "message": "The realtime voice session ended unexpectedly."})
                except Exception:  # noqa: BLE001
                    pass
    finally:
        await adapter.close()
