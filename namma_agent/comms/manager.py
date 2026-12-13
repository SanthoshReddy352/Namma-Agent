"""CommsManager — owns the messaging channels and the inbound bridge.

Built once by :class:`NammaAgentService`. Outbound: :meth:`broadcast` / :meth:`send`
fan out to every configured channel (Telegram, Discord, Slack, WhatsApp, Signal).
Inbound: :meth:`start_inbound` launches the Telegram poller, routing each message
through the supplied ``on_message(text) -> reply`` callback (the service's turn).
Non-Telegram channels are outbound-only for now (per-platform inbound is a larger,
separate effort).
"""
from __future__ import annotations

import os
from typing import Callable, Optional

from namma_agent.comms.discord import DiscordChannel, DiscordInbound
from namma_agent.comms.inbound import InboundBridge
from namma_agent.comms.signal import SignalChannel, SignalInbound
from namma_agent.comms.slack import SlackChannel, SlackInbound, SlackSocketInbound
from namma_agent.comms.telegram import TelegramChannel, TelegramInbound
from namma_agent.comms.whatsapp import WhatsAppChannel, WhatsAppInbound
from namma_agent.comms.whatsapp_qr import (
    WhatsAppQRChannel,
    WhatsAppQRInbound,
    shared_channel,
    whatsapp_mode,
)
from namma_agent.core.logger import logger


def _make_whatsapp():
    """The WhatsApp channel for the selected backend: the QR-linked personal
    session (``NAMMA_WHATSAPP_MODE=qr``; one shared session per process, so a
    rebuild never orphans a live link) or the official Cloud API (default)."""
    return shared_channel() if whatsapp_mode() == "qr" else WhatsAppChannel()


class CommsManager:
    def __init__(self, telegram: Optional[TelegramChannel] = None,
                 discord: Optional[DiscordChannel] = None,
                 slack: Optional[SlackChannel] = None,
                 whatsapp: Optional[WhatsAppChannel] = None,
                 signal: Optional[SignalChannel] = None):
        self.telegram = telegram or TelegramChannel()
        self.discord = discord or DiscordChannel()
        self.slack = slack or SlackChannel()
        self.whatsapp = whatsapp or _make_whatsapp()
        self.signal = signal or SignalChannel()
        # Phase 8: the linked-device inbox (phone app). The service swaps in a
        # live AppInboxChannel bound to its DeviceStore; until then it's inert.
        from namma_agent.core.devices import AppInboxChannel
        self.app = AppInboxChannel(None)
        # Started pollable inbound bridges (Telegram, Signal).
        self._inbound: list[InboundBridge] = []
        # Webhook-driven bridges (Slack, WhatsApp): the server routes requests to them.
        self._webhooks: dict[str, InboundBridge] = {}

    # Channel name → channel object, in a stable order. The single source of truth
    # for routing/listing so adding a channel above is the only edit needed.
    def _channels(self) -> dict:
        return {
            "telegram": self.telegram,
            "discord": self.discord,
            "slack": self.slack,
            "whatsapp": self.whatsapp,
            "signal": self.signal,
            "app": self.app,
        }

    @property
    def any_available(self) -> bool:
        if any(ch.available for ch in self._channels().values()):
            return True
        # Inbound-only credentials (no outbound webhook) still warrant the gateway:
        # a Discord bot token or a Slack app-level (Socket Mode) token is two-way.
        return bool(os.environ.get("NAMMA_DISCORD_BOT_TOKEN")
                    or os.environ.get("NAMMA_SLACK_APP_TOKEN"))

    @property
    def running(self) -> bool:
        """True while the inbound gateway is up (any pollable bridge or registered webhook)."""
        return bool(self._inbound or self._webhooks)

    def channels(self) -> list[str]:
        return [name for name, ch in self._channels().items() if ch.available]

    def status(self) -> dict:
        """Gateway snapshot for the UI: whether it's running and which channels
        are configured / actively polling / webhook-driven, plus the last
        Telegram delivery failure (None when deliveries succeed) so
        Settings → Messaging can show why messages go nowhere."""
        return {
            "running": self.running,
            "available": self.channels(),
            "polling": [b.channel_name for b in self._inbound],
            "webhooks": sorted(self._webhooks.keys()),
            "telegram_last_error": self.telegram.last_error,
        }

    def reload(self) -> None:
        """Rebuild the channels from the current environment. Called before a
        (re)start so credentials the user just saved in Settings take effect
        without a full app restart. No-op while the gateway is running."""
        if self.running:
            return
        self.telegram = TelegramChannel()
        self.discord = DiscordChannel()
        self.slack = SlackChannel()
        self.switch_whatsapp()
        self.signal = SignalChannel()

    def switch_whatsapp(self) -> None:
        """Re-pick the WhatsApp backend after NAMMA_WHATSAPP_MODE changed.
        Leaving QR mode closes the linked session (the link itself is kept and
        resumes if QR mode comes back)."""
        new = _make_whatsapp()
        old = self.whatsapp
        if old is new:
            return
        if isinstance(old, WhatsAppQRChannel):
            old.set_message_handler(None)
            old.stop()
        self.whatsapp = new

    def whatsapp_inbound_ready(self) -> bool:
        """True while WhatsApp messages are being answered (the gateway runs
        with a WhatsApp bridge attached)."""
        if isinstance(self.whatsapp, WhatsAppQRChannel):
            return any(b.channel_name == "whatsapp" for b in self._inbound)
        return "whatsapp" in self._webhooks

    def send_results(self, text: str, channel: str = "all") -> list[dict]:
        """Send to one named channel or 'all' and report each available channel:
        ``[{channel, ok, error}]`` (Phase 16 run history). ``ok`` means the channel
        accepted the message — some (Discord, Slack) post in the background. A
        configured-but-not-ready channel (WhatsApp before its QR is linked) is
        reported as not ok; a channel that raises is reported, not raised."""
        channel = (channel or "all").lower()
        out: list[dict] = []
        for name, ch in self._channels().items():
            if channel not in ("all", name) or not ch.available:
                continue
            try:
                ok = bool(ch.send(text))
                err = "" if ok else "not ready"
            except Exception as exc:  # noqa: BLE001
                ok, err = False, str(exc)[:300]
            out.append({"channel": name, "ok": ok, "error": err})
        return out

    def send_nudge(self, text: str, title: str, body: str, meta: dict) -> list[dict]:
        """Send a scored nudge (Phase 20) to every available channel, reported like
        :meth:`send_results`. Telegram gets "Useful / Not useful" buttons (the tap
        teaches the attention budget) and the phone inbox a structured copy; the
        rest get the plain text."""
        nid = str(meta.get("nudge_id") or "")
        out: list[dict] = []
        for name, ch in self._channels().items():
            if not ch.available:
                continue
            try:
                if name == "app" and hasattr(ch, "send_nudge"):
                    ok = bool(ch.send_nudge(title, body, meta))
                elif name == "telegram" and nid and hasattr(ch, "send_menu"):
                    ok = bool(ch.send_menu(text, nudge_keyboard(nid)))
                else:
                    ok = bool(ch.send(text))
                err = "" if ok else "not ready"
            except Exception as exc:  # noqa: BLE001
                ok, err = False, str(exc)[:300]
            out.append({"channel": name, "ok": ok, "error": err})
        return out

    def send_each(self, text: str, channel: str = "all") -> list[str]:
        """Send to one named channel or 'all'; return the names that actually
        dispatched. A configured-but-not-ready channel (e.g. WhatsApp QR before it's
        linked) is skipped — its ``send`` returns False — so it won't be listed."""
        return [r["channel"] for r in self.send_results(text, channel) if r["ok"]]

    def send(self, text: str, channel: str = "all") -> bool:
        """Send to one named channel or 'all'. True if any channel dispatched."""
        return bool(self.send_each(text, channel))

    def start_inbound(self, on_message: Callable[..., tuple],
                      name: Optional[str] = None,
                      get_models: Optional[Callable[[], list]] = None,
                      trust_for: Optional[Callable[[str], str]] = None,
                      actions=None) -> None:
        """The single gateway: start every available *pollable* inbound bridge
        (Telegram, Signal, Discord bot, Slack Socket Mode) in this one process, and
        register the *webhook-driven* bridges (Slack Events API, WhatsApp) so the
        server can route requests to them. Idempotent.

        ``trust_for(channel_name)`` resolves each bridge's trust level (core.trust);
        when omitted, the built-in per-channel defaults apply. ``actions`` (a
        comms.actions.ChannelActions) gives every bridge the Projects / Learning
        Room / persona / memory / pairing commands."""
        if self._inbound or self._webhooks:
            return  # already started
        if trust_for is None:
            from namma_agent.core.trust import channel_trust
            trust_for = channel_trust

        # Pollable / socket bridges run their own thread (dial out — no public URL).
        if self.telegram.available:
            self._inbound.append(TelegramInbound(self.telegram, on_message, get_models=get_models))
        if self.signal.available:
            self._inbound.append(SignalInbound(self.signal, on_message, get_models=get_models))
        # Discord is two-way only via a bot on the Gateway (the webhook is send-only).
        discord_in = DiscordInbound(self.discord, on_message, get_models=get_models)
        if discord_in.available:
            self._inbound.append(discord_in)
        # Slack: prefer Socket Mode (local, no public URL); fall back to the HTTP
        # Events API webhook only when an app-level token isn't configured.
        slack_socket = SlackSocketInbound(self.slack, on_message, get_models=get_models)
        if slack_socket.available:
            self._inbound.append(slack_socket)
        # WhatsApp QR: a dial-out multi-device session (no public URL), so it polls
        # like Telegram/Signal rather than waiting on a webhook.
        if isinstance(self.whatsapp, WhatsAppQRChannel) and self.whatsapp.available:
            self._inbound.append(WhatsAppQRInbound(self.whatsapp, on_message, get_models=get_models))
        for bridge in self._inbound:
            bridge.trust = trust_for(bridge.channel_name)
            bridge.actions = actions
            bridge.start()

        # Webhook-driven bridges are fed by the FastAPI server (no thread here).
        if not slack_socket.available and self.slack.available:
            self._webhooks["slack"] = SlackInbound(self.slack, on_message, get_models=get_models)
        # Cloud-API WhatsApp is webhook-driven; the QR backend (handled above) isn't.
        if not isinstance(self.whatsapp, WhatsAppQRChannel) and self.whatsapp.available:
            self._webhooks["whatsapp"] = WhatsAppInbound(self.whatsapp, on_message, get_models=get_models)
        for chan, bridge in self._webhooks.items():
            bridge.trust = trust_for(chan)
            bridge.actions = actions

        # Greet on the interactive (pollable/socket) channels only — webhook bridges
        # aren't greeted to avoid noise/loops.
        if self._inbound:
            if not name:
                from namma_agent.config import assistant_name
                name = assistant_name()
            for bridge in self._inbound:
                bridge._say(f"{name} is online and ready.")
        logger.info("[comms] active channels: %s", ", ".join(self.channels()) or "none")

    def apply_trust(self, trust_for: Callable[[str], str]) -> None:
        """Re-resolve every running bridge's trust level (a Settings change
        applies live — no gateway restart)."""
        for bridge in self._inbound:
            bridge.trust = trust_for(bridge.channel_name)
        for chan, bridge in self._webhooks.items():
            bridge.trust = trust_for(chan)

    def webhook_bridge(self, name: str) -> Optional[InboundBridge]:
        """The webhook-driven inbound bridge for a channel ('slack'/'whatsapp'), or None."""
        return self._webhooks.get((name or "").lower())

    def stop(self) -> None:
        """Stop the inbound gateway and clear its state so it can be started again
        (the start path builds fresh bridge instances)."""
        for bridge in self._inbound:
            bridge.stop()
        self._inbound = []
        self._webhooks = {}


def nudge_keyboard(nudge_id: str) -> dict:
    """Telegram inline buttons under a nudge: callback ``nf:<id>:<outcome>``."""
    return {"inline_keyboard": [[
        {"text": "👍 Useful", "callback_data": f"nf:{nudge_id}:acted"[:64]},
        {"text": "👎 Not useful", "callback_data": f"nf:{nudge_id}:not_useful"[:64]},
    ]]}
