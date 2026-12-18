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
                    ready | user_text | assistant_text | handoff {call_id, name, request} |
                    turn_done | interrupted | error {message}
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
        "request": {"type": "string", "description": "What the owner asked, in full, in their words."}},
        "required": ["request"]},
}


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
    """connect() → then send_audio / send_tool_result / events() / close()."""
    async def connect(self) -> None: ...
    async def send_audio(self, pcm16_16k: bytes) -> None: ...
    async def send_tool_result(self, call_id: str, name: str, text: str) -> None: ...
    def events(self) -> AsyncIterator[dict]: ...
    async def close(self) -> None: ...


class GeminiLive(Adapter):
    def __init__(self, spec: RealtimeSpec, name: str, client: Any = None):
        self.spec, self.name = spec, name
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
            tools=[{"function_declarations": [HANDOFF_TOOL]}],
            input_audio_transcription={}, output_audio_transcription={},
        )
        self._cm = self._client.aio.live.connect(model=self.spec.model, config=config)
        self.session = await self._cm.__aenter__()

    async def send_audio(self, pcm16_16k: bytes) -> None:
        from google.genai import types
        await self.session.send_realtime_input(audio=types.Blob(data=pcm16_16k, mime_type=f"audio/pcm;rate={IN_RATE}"))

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
        args = getattr(fc, "args", None) or {}
        out.append({"type": "handoff", "call_id": getattr(fc, "id", "") or "", "name": getattr(fc, "name", ""),
                    "request": str(args.get("request", ""))})
    return out


class OpenAIRealtime(Adapter):
    def __init__(self, spec: RealtimeSpec, name: str, client: Any = None):
        self.spec, self.name = spec, name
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
            "tools": [{"type": "function", **HANDOFF_TOOL}],
        })

    async def send_audio(self, pcm16_16k: bytes) -> None:
        pcm = resample(pcm16_16k, IN_RATE, OUT_RATE)
        await self.conn.input_audio_buffer.append(audio=base64.b64encode(pcm).decode())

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
        return [{"type": "handoff", "call_id": ev.call_id, "name": ev.name, "request": str(args.get("request", ""))}]
    if t == "response.done":
        return [{"type": "turn_done"}]
    if t == "error":
        err = getattr(ev, "error", None)
        return [{"type": "error", "message": getattr(err, "message", "") or "The realtime service reported an error."}]
    return []


def make_adapter(spec: RealtimeSpec, name: str) -> Adapter:
    return GeminiLive(spec, name) if spec.provider == "google" else OpenAIRealtime(spec, name)


# ── the bridge: one browser socket ⇄ one adapter ───────────────────────────────

async def bridge(adapter: Adapter, recv: Callable[[], Awaitable[dict]],
                 send_json: Callable[[dict], Awaitable[None]], send_bytes: Callable[[bytes], Awaitable[None]]) -> None:
    """Run until the browser stops or either side closes. ``recv`` returns the next browser
    message as {"bytes": b} or {"text": s} (Starlette's websocket.receive shape) or
    {"type": "websocket.disconnect"}."""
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
            else:
                await send_json(ev)

    up = asyncio.create_task(upstream())
    down = asyncio.create_task(downstream())
    try:
        done, pending = await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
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
