"""OpenAI-compatible provider.

This is the reference implementation of the OpenAI *chat.completions* wire
format. It powers:

  * the generic compat adapter — opencode, LM Studio (``http://localhost:1234/v1``),
    Ollama (``http://localhost:11434/v1``), Together, Groq, OpenRouter, or any
    endpoint that speaks ``/v1/chat/completions``; and
  * the native OpenAI adapter (:mod:`.openai_provider`), which subclasses this
    with OpenAI defaults.

Tool calling and streaming are both implemented here so every OpenAI-style
endpoint gets them for free.
"""
from __future__ import annotations

import json
import re
import time
from typing import Callable, Optional

from namma_agent.core.logger import logger

from .base import LLMResponse, Provider, ProviderError, ThinkingCallback, TokenCallback, ToolCall

# Many models served over OpenAI-compatible endpoints (qwen, DeepSeek-R1 on some
# hosts, Nemotron, …) don't use the separate `reasoning_content` field — they emit
# their chain-of-thought INLINE as <think>…</think> in the content stream. That
# reasoning must go to the thinking channel (the UI's Thinking section), never
# into the visible answer.
_THINK_OPEN = "<think>"
_THINK_CLOSE = "</think>"
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


def _strip_think(text: str) -> str:
    """The answer without inline reasoning. Qwen-style chat templates put the
    opening <think> in the PROMPT, so the reply holds only the closing tag:
    everything before an unopened </think> is reasoning too."""
    close = text.find(_THINK_CLOSE)
    if close >= 0 and _THINK_OPEN not in text[:close]:
        text = text[close + len(_THINK_CLOSE):]
    return _THINK_BLOCK_RE.sub("", text).strip()


def _partial_tag_tail(buf: str, tag: str) -> int:
    """Length of the longest strict prefix of ``tag`` that ``buf`` ends with —
    i.e. how many trailing chars might still grow into the tag."""
    for k in range(min(len(tag) - 1, len(buf)), 0, -1):
        if buf.endswith(tag[:k]):
            return k
    return 0


class _ThinkTagSplitter:
    """Routes inline ``<think>…</think>`` reasoning onto the thinking channel and
    everything else onto the text channel. Tags can arrive split across stream
    chunks, so a possibly-partial tag tail is held back until it resolves."""

    def __init__(self, emit_text: Callable[[str], None], emit_think: Callable[[str], None],
                 retract: Optional[Callable[[], None]] = None):
        self._text = emit_text
        self._think = emit_think
        # Called when an unopened </think> shows the text so far was reasoning
        # (the template opened the tag in the prompt): the caller moves it over.
        self._retract = retract
        self._buf = ""
        self._in_think = False
        self._seen_tag = False

    def feed(self, chunk: str) -> None:
        self._buf += chunk
        while self._buf:
            if not self._in_think and not self._seen_tag:
                close, open_ = self._buf.find(_THINK_CLOSE), self._buf.find(_THINK_OPEN)
                if close >= 0 and (open_ < 0 or close < open_):
                    if close:
                        self._text(self._buf[:close])
                    self._buf = self._buf[close + len(_THINK_CLOSE):].lstrip()
                    self._seen_tag = True
                    if self._retract:
                        self._retract()
                    continue
                if open_ >= 0:
                    self._seen_tag = True
            tag = _THINK_CLOSE if self._in_think else _THINK_OPEN
            emit = self._think if self._in_think else self._text
            i = self._buf.find(tag)
            if i >= 0:
                if i:
                    emit(self._buf[:i])
                self._buf = self._buf[i + len(tag):]
                self._in_think = not self._in_think
                continue
            keep = _partial_tag_tail(self._buf, tag)
            if not self._in_think and not self._seen_tag:
                keep = max(keep, _partial_tag_tail(self._buf, _THINK_CLOSE))
            if len(self._buf) > keep:
                emit(self._buf[: len(self._buf) - keep])
                self._buf = self._buf[len(self._buf) - keep:]
            return

    def flush(self) -> None:
        """Emit whatever is still held (stream ended mid-possible-tag)."""
        if self._buf:
            (self._think if self._in_think else self._text)(self._buf)
            self._buf = ""


def _estimate_usage(messages: list, tools, output: str) -> dict:
    """Rough usage (~4 characters per token) for an endpoint that reports none."""
    chars = len(json.dumps(messages, default=str)) + (len(json.dumps(tools, default=str))
                                                      if tools else 0)
    return {"input_tokens": max(1, chars // 4), "output_tokens": len(output) // 4,
            "cache_read_tokens": 0, "estimated": True}


class OpenAICompatProvider(Provider):
    name = "openai_compat"

    def __init__(self, model: str, **kwargs):
        super().__init__(model=model, **kwargs)
        # Endpoints reached over localhost (Ollama/LM Studio) usually need no key.
        self._key_optional = bool(self.base_url and "localhost" in self.base_url) or bool(
            self.base_url and "127.0.0.1" in self.base_url
        )

    def _requires_key(self) -> bool:
        return not self._key_optional

    def _client_importable(self) -> bool:
        try:
            import openai  # noqa: F401

            return True
        except ImportError:
            return False

    # -- client ------------------------------------------------------------

    def _client(self):
        from openai import OpenAI

        kwargs: dict = {"timeout": self.timeout_s}
        # Some local servers reject an empty key; send a placeholder.
        kwargs["api_key"] = self._api_key or "not-needed"
        if self.base_url:
            kwargs["base_url"] = self.base_url
        return OpenAI(**kwargs)

    # -- translation -------------------------------------------------------

    @staticmethod
    def _reasoning(m: dict) -> str:
        """Neutral ``reasoning_content`` field, or ``""`` when absent."""
        rc = m.get("reasoning_content")
        if not isinstance(rc, str):
            rc = m.get("reasoning")
        return rc if isinstance(rc, str) else ""

    @staticmethod
    def _to_wire_messages(messages: list[dict]) -> list[dict]:
        """Translate neutral messages into OpenAI chat format."""
        # Thinking-mode conversations (any assistant turn that ever carried
        # reasoning_content) must echo `reasoning_content` on EVERY assistant
        # message — empty where the model produced none. Reasoning endpoints
        # intermittently reject a conversation where a mid-stream turn dropped
        # the field, so a turn that came back reasoning-less must NOT leave a
        # bare hole in the next request's history.
        thinking_mode = any(
            m.get("role") == "assistant" and OpenAICompatProvider._reasoning(m)
            for m in messages
        )
        out: list[dict] = []
        # Tool messages carry text only here, so a screenshot a tool took goes in a
        # user message right after that step's tool results (never between them).
        tool_images: list[dict] = []

        def _flush_tool_images() -> None:
            if tool_images:
                out.append({"role": "user", "content": [
                    {"type": "text", "text": "[The screenshot(s) the tool just took]"}]
                    + [{"type": "image_url", "image_url": {
                        "url": f"data:{img['media_type']};base64,{img['data']}"}}
                       for img in tool_images]})
                tool_images.clear()

        for m in messages:
            role = m.get("role")
            if role != "tool":
                _flush_tool_images()
            if role == "tool":
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": m.get("tool_call_id", ""),
                        "content": m.get("content", ""),
                    }
                )
                tool_images.extend(m.get("images") or [])
            elif role == "assistant":
                # content is never null here — endpoints reject an assistant
                # message where neither content nor tool_calls is set.
                wire: dict = {"role": "assistant", "content": m.get("content") or ""}
                # Reasoning models require their previous chain-of-thought to be
                # resent verbatim — the endpoint 400s if it's dropped. In a
                # thinking-mode conversation even reasoning-less turns carry the
                # field (empty), so the history never has a hole.
                reasoning = OpenAICompatProvider._reasoning(m)
                if reasoning or thinking_mode:
                    wire["reasoning_content"] = reasoning
                if m.get("tool_calls"):
                    wire["tool_calls"] = [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": json.dumps(tc.args)},
                        }
                        for tc in m["tool_calls"]
                    ]
                out.append(wire)
            elif role == "user" and m.get("images"):
                # Attached pictures (core/images.py) as data-URL image parts.
                parts: list[dict] = [{"type": "text", "text": m.get("content") or ""}]
                parts += [{"type": "image_url", "image_url": {
                    "url": f"data:{img['media_type']};base64,{img['data']}"}}
                    for img in m["images"]]
                out.append({"role": "user", "content": parts})
            else:
                out.append({"role": role, "content": m.get("content", "")})
        _flush_tool_images()
        return out

    @staticmethod
    def _strip_reasoning_echo(wire_messages: list[dict]) -> bool:
        """Remove ``reasoning_content`` from wire assistant messages; True if any was set."""
        found = False
        for w in wire_messages:
            if w.get("role") == "assistant" and "reasoning_content" in w:
                w.pop("reasoning_content", None)
                found = True
        return found

    @staticmethod
    def _to_wire_tools(tools: Optional[list[dict]]) -> Optional[list[dict]]:
        if not tools:
            return None
        return [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                },
            }
            for t in tools
        ]

    # -- model capability hints --------------------------------------------

    def _is_reasoning_model(self) -> bool:
        """True for models that use internal chain-of-thought and reject sampling knobs
        like `temperature` on OpenAI."""
        m = (self.model or "").lower()
        return (
            m.startswith(("o1", "o3", "o4"))
            or "/o1" in m
            or "/o3" in m
            or "/o4" in m
        )

    def _is_temperature_restricted_model(self) -> bool:
        """True for models that reject custom temperature on OpenAI (only default 1 supported)."""
        m = (self.model or "").lower()
        return (
            self._is_reasoning_model()
            or m.startswith("gpt-5.6")
            or "5.6-" in m
        )

    def _prefers_max_completion_tokens(self) -> bool:
        """OpenAI's official API, reasoning models (o1/o3/o4), and next-gen models (gpt-5/gpt-6)
        require `max_completion_tokens` instead of the legacy `max_tokens`."""
        m = (self.model or "").lower()
        return (
            self._is_reasoning_model()
            or m.startswith(("gpt-5", "gpt-6"))
            or self.name == "openai"
            or not self.base_url
            or "api.openai.com" in (self.base_url or "")
        )

    def _requires_reasoning_effort_none_for_tools(self) -> bool:
        """Models like gpt-5.6 series default to server-side reasoning effort in chat completions,
        which rejects function tools unless reasoning_effort is explicitly set to 'none'."""
        m = (self.model or "").lower()
        return m.startswith("gpt-5.6") or "5.6-" in m

    def _prompt_cache_key(self) -> str:
        """A stable per-chat ``prompt_cache_key`` for native OpenAI. OpenAI routes
        requests sharing a key to the same cache shard, which raises the hit rate
        for the long, repeated prefix (tools + system prompt + history) of a chat.
        Only sent to api.openai.com — other OpenAI-compatible servers may reject
        unknown parameters. Empty when there is no current chat."""
        if self.name != "openai":
            return ""
        if self.base_url and "api.openai.com" not in self.base_url:
            return ""
        try:
            from namma_agent.core.interactive import get_current_session

            session = get_current_session() or ""
        except Exception:  # noqa: BLE001
            session = ""
        return f"namma-{session[:24]}" if session else ""

    # -- generate ----------------------------------------------------------

    def generate(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        stream: bool = False,
        on_token: Optional[TokenCallback] = None,
        on_thinking: Optional[ThinkingCallback] = None,
    ) -> LLMResponse:
        client = self._client()
        wire_messages = self._to_wire_messages(messages)
        if getattr(self, "_no_reasoning_echo", False):
            self._strip_reasoning_echo(wire_messages)
        wire_tools = self._to_wire_tools(tools)

        body: dict = {
            "model": self.model,
            "messages": wire_messages,
        }
        if self.max_tokens and self.max_tokens > 0:
            if self._prefers_max_completion_tokens():
                body["max_completion_tokens"] = self.max_tokens
            else:
                body["max_tokens"] = self.max_tokens

        # Reasoning models and gpt-5.6 series reject custom temperature values on OpenAI endpoints
        if not self._is_temperature_restricted_model() and self.temperature is not None:
            body["temperature"] = self.temperature

        if wire_tools:
            body["tools"] = wire_tools
            if self._requires_reasoning_effort_none_for_tools():
                body["reasoning_effort"] = "none"
        cache_key = self._prompt_cache_key()
        if cache_key:
            body["prompt_cache_key"] = cache_key

        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries):
            try:
                if stream:
                    return self._generate_stream(client, body, on_token, on_thinking)
                return self._generate_once(client, body)
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                err_str = str(exc).lower()

                # Adaptive parameter repair for endpoints/models with strict parameter rules
                adapted = False
                if "max_tokens" in err_str and (
                    "max_completion_tokens" in err_str
                    or "unsupported" in err_str
                    or "support" in err_str
                ):
                    if "max_tokens" in body:
                        body["max_completion_tokens"] = body.pop("max_tokens")
                        adapted = True
                elif "max_completion_tokens" in err_str and (
                    "unsupported" in err_str
                    or "support" in err_str
                ):
                    if "max_completion_tokens" in body:
                        body["max_tokens"] = body.pop("max_completion_tokens")
                        adapted = True
                if "temperature" in err_str and (
                    "unsupported" in err_str
                    or "support" in err_str
                    or "default" in err_str
                    or "invalid" in err_str
                ):
                    if "temperature" in body:
                        body.pop("temperature", None)
                        adapted = True
                if "reasoning_effort" in err_str and (
                    "none" in err_str
                    or "set reasoning_effort" in err_str
                    or "support" in err_str
                ):
                    body["reasoning_effort"] = "none"
                    adapted = True

                # Some reasoning hosts (Groq's gpt-oss) stream reasoning but reject it
                # echoed back on assistant history ("property 'reasoning_content' is
                # unsupported"). Drop it now and for the rest of this provider's life.
                if "reasoning_content" in err_str and (
                    "unsupported" in err_str or "support" in err_str
                    or "unknown" in err_str or "extra" in err_str
                ):
                    if self._strip_reasoning_echo(body["messages"]):
                        self._no_reasoning_echo = True
                        adapted = True

                if "prompt_cache_key" in err_str and "prompt_cache_key" in body:
                    body.pop("prompt_cache_key", None)
                    adapted = True

                if adapted:
                    logger.info("[%s] adapted request parameters after error: %s; retrying immediately", self.name, exc)
                    continue

                logger.warning("[%s] attempt %d failed: %s", self.name, attempt + 1, exc)
                if attempt < self.max_retries - 1:
                    time.sleep(2 ** attempt)

        raise ProviderError(f"{self.name} failed after {self.max_retries} attempts: {last_exc}")

    @staticmethod
    def _usage(usage) -> dict:
        """Normalize OpenAI usage. `prompt_tokens` already *includes* cached input,
        so split the cached portion out into its own bucket (it's billed cheaply and
        must not be counted as fresh input)."""
        if usage is None:
            return {}
        prompt = getattr(usage, "prompt_tokens", 0) or 0
        details = getattr(usage, "prompt_tokens_details", None)
        cached = (getattr(details, "cached_tokens", 0) or 0) if details else 0
        return {
            "input_tokens": max(prompt - cached, 0),
            "output_tokens": getattr(usage, "completion_tokens", 0) or 0,
            "cache_read_tokens": cached,
        }

    def _generate_once(self, client, body: dict) -> LLMResponse:
        resp = client.chat.completions.create(**body)
        choice = resp.choices[0]
        msg = choice.message
        tool_calls = []
        for tc in (msg.tool_calls or []):
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError as exc:
                args = {"_json_error": str(exc), "_raw_args": tc.function.arguments}
            tool_calls.append(ToolCall(id=tc.id, name=tc.function.name, args=args))
        usage = getattr(resp, "usage", None)
        # Inline <think>…</think> reasoning never belongs in the answer. The
        # non-streamed path has no thinking channel, so it's simply stripped.
        content = _strip_think(msg.content or "")
        # Separate-field reasoning (DeepSeek-R1 & friends) is kept so the agent
        # can echo it back on the next loop step — the API requires it.
        reasoning = getattr(msg, "reasoning_content", None)
        if not isinstance(reasoning, str):
            reasoning = getattr(msg, "reasoning", "") or ""
        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            reasoning_content=reasoning,
            usage=self._usage(usage),
            finish_reason=choice.finish_reason or "",
            provider=self.name,
            model=self.model,
            raw=resp,
        )

    def _generate_stream(self, client, body: dict, on_token: Optional[TokenCallback],
                         on_thinking: Optional[ThinkingCallback] = None) -> LLMResponse:
        body = {**body, "stream": True}
        # Request usage in the final stream chunk when the endpoint supports it.
        body.setdefault("stream_options", {"include_usage": True})
        content_parts: list[str] = []
        # Reasoning deltas stream separately from content; they're returned in
        # full so the next loop step can echo them back (endpoints 400 without).
        reasoning_parts: list[str] = []
        # Accumulate tool-call deltas keyed by their streaming index.
        tool_acc: dict[int, dict] = {}
        finish_reason = ""
        usage = {}

        # Content deltas run through the <think>-tag splitter: reasoning goes to
        # the thinking channel (or is dropped when no listener), the answer text
        # to the token stream + the final content. Models that use the separate
        # reasoning_content field never emit the tags, so this is a pass-through.
        def _emit_text(s: str) -> None:
            content_parts.append(s)
            if on_token:
                on_token(s)

        def _emit_think(s: str) -> None:
            if on_thinking:
                on_thinking(s)

        def _retract() -> None:
            moved = "".join(content_parts)
            content_parts.clear()
            if moved and on_thinking:
                on_thinking(moved)

        splitter = _ThinkTagSplitter(_emit_text, _emit_think, _retract)

        try:
            stream = client.chat.completions.create(**body)
        except TypeError:
            # Endpoint rejected stream_options; retry without it.
            body.pop("stream_options", None)
            stream = client.chat.completions.create(**body)

        for chunk in stream:
            if getattr(chunk, "usage", None):
                usage = self._usage(chunk.usage)
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            delta = choice.delta
            # Reasoning models (DeepSeek-R1, some OpenAI-compatible endpoints) stream
            # their chain-of-thought separately as `reasoning_content` / `reasoning`.
            # Surface it on the thinking channel; never mix it into the answer.
            think = getattr(delta, "reasoning_content", None)
            if not isinstance(think, str):
                think = getattr(delta, "reasoning", None)
            if isinstance(think, str) and think:
                reasoning_parts.append(think)
                if on_thinking:
                    on_thinking(think)
            if getattr(delta, "content", None):
                splitter.feed(delta.content)
            for tcd in (getattr(delta, "tool_calls", None) or []):
                slot = tool_acc.setdefault(tcd.index, {"id": "", "name": "", "args": ""})
                if tcd.id:
                    slot["id"] = tcd.id
                if tcd.function and tcd.function.name:
                    slot["name"] += tcd.function.name
                if tcd.function and tcd.function.arguments:
                    slot["args"] += tcd.function.arguments
            if choice.finish_reason:
                finish_reason = choice.finish_reason
        splitter.flush()

        tool_calls = []
        for _, slot in sorted(tool_acc.items()):
            if not slot["name"]:
                continue
            try:
                args = json.loads(slot["args"] or "{}")
            except json.JSONDecodeError as exc:
                args = {"_json_error": str(exc), "_raw_args": slot["args"]}
            tool_calls.append(ToolCall(id=slot["id"], name=slot["name"], args=args))

        if not usage:
            # The endpoint sent no usage (no stream_options support): estimate it
            # so the turn's footer isn't silently 0 — flagged as an estimate.
            usage = _estimate_usage(body.get("messages") or [], body.get("tools"),
                                    "".join(content_parts) + "".join(reasoning_parts)
                                    + "".join(sl["args"] for sl in tool_acc.values()))
        return LLMResponse(
            content="".join(content_parts),
            tool_calls=tool_calls,
            reasoning_content="".join(reasoning_parts),
            usage=usage,
            finish_reason=finish_reason,
            provider=self.name,
            model=self.model,
        )
