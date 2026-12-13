"""Hard-blocked actions (Phase 17.3, plan A2): the gate always refuses these and
hands them to the user, whatever the rules, Auto mode or a quote say.

* ``trade``            — buying or selling stocks, crypto or other investments
* ``money_transfer``   — moving money between accounts
* ``other_account``    — acting inside someone else's account
* ``account_security`` — changing passwords, two-factor, recovery details
* ``accept_terms``     — accepting terms, agreements or consent

Detection is deliberately narrow so writing *about* these things still works: it
reads the tool's name and the argument fields that say what to click or do
(``text``, ``label``, ``button``, ``selector``, ``action`` …) — never message bodies,
file contents or search queries. ``policy.hard_block_tools`` maps extra tool
names to a category for tools whose names don't say it.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:  # pragma: no cover
    from namma_agent.core.policy import ActionFacts

CATEGORIES: dict[str, str] = {
    "trade": "buying or selling investments",
    "money_transfer": "moving money between accounts",
    "other_account": "acting in someone else's account",
    "account_security": "changing an account's security settings",
    "accept_terms": "accepting terms or agreements",
}

_HAND_OFF: dict[str, str] = {
    "trade": "I never buy or sell stocks, crypto or other investments. Please place the "
             "trade yourself in your broker's app.",
    "money_transfer": "I never move money between accounts. Please make the transfer "
                      "yourself in your bank or payment app.",
    "other_account": "I never act inside someone else's account. Ask them to do it, or "
                     "do it from your own account.",
    "account_security": "I never change account security settings (passwords, two-factor, "
                        "recovery email or phone). Please change it yourself on the "
                        "account's security page.",
    "accept_terms": "I never accept terms, agreements or consent for you. Please read "
                    "them and accept yourself if you agree.",
}

#: Argument keys that name what to click / do — the only free text we read.
ACTION_KEYS = {"text", "label", "button", "selector", "action", "element", "target_text",
               "aria_label", "intent", "operation", "side", "order_type", "transaction_type",
               "link_text", "option", "choice"}

_TRADE_CONTEXT = re.compile(
    r"\b(stocks?|shares?|equit(y|ies)|crypto|bitcoin|btc|eth(ereum)?|options?|futures|f&o|"
    r"nifty|sensex|mutual funds?|ipo|demat|etf|securities|portfolio)\b", re.I)
_BROKERS = ("zerodha", "kite.", "groww", "upstox", "angelone", "angelbroking", "icicidirect",
            "hdfcsec", "5paisa", "dhan.co", "robinhood", "etrade", "schwab", "fidelity",
            "interactivebrokers", "webull", "binance", "coinbase", "kraken", "wazirx",
            "coindcx", "coinswitch", "trading212", "vanguard")
_BANK_CONTEXT = re.compile(r"\b(bank|beneficiary|account number|ifsc|iban|swift|upi|wallet)\b",
                           re.I)

_NAME_RULES: list[tuple[str, re.Pattern]] = [
    ("trade", re.compile(r"(place|create|submit|modify|cancel)_?(an_?)?(order|trade)s?$|"
                         r"(^|_)(buy|sell)_?(stock|share|crypto|coin|security|etf|option)s?|"
                         r"(^|_)trade$|square_?off", re.I)),
    ("money_transfer", re.compile(r"transfer_?(funds|money)|fund_?transfer|send_?money|"
                                  r"wire_?(transfer|money)|withdraw|payout|remit|"
                                  r"(^|_)(neft|imps|rtgs)(_|$)|bank_?transfer|move_?funds|"
                                  r"upi_?(send|transfer|pay)|(pay|send)_?(via_?)?upi|"
                                  r"add_?beneficiary", re.I)),
    ("other_account", re.compile(r"impersonate|act_?as_?user|login_?as|sign_?in_?as|"
                                 r"switch_?user|sudo_?as", re.I)),
    ("account_security", re.compile(r"(change|reset|update|set)_?(password|passcode|pin)|"
                                    r"(enable|disable|setup|set_?up|turn_?off|remove)_?"
                                    r"(2fa|mfa|two_?factor|totp|2_?step)|"
                                    r"recovery_?(email|phone)|security_?settings|"
                                    r"app_?password|passkey", re.I)),
    ("accept_terms", re.compile(r"(accept|agree)_?(to_?)?(the_?)?(terms|tos|agreement|eula|"
                                r"conditions|policy|consent)", re.I)),
]

_TEXT_RULES: list[tuple[str, re.Pattern]] = [
    ("money_transfer", re.compile(r"\b(transfer (funds|money)|fund transfer|send money|"
                                  r"wire (transfer|money)|withdraw( funds| money)?|"
                                  r"neft|imps|rtgs|add (a )?beneficiary|move money)\b", re.I)),
    ("account_security", re.compile(r"\b((change|reset|update|set|new) (your |the )?"
                                    r"(password|passcode|pin)|two[- ]factor|2fa|mfa|"
                                    r"2-step|two-step|recovery (email|phone)|"
                                    r"security settings|passkeys?|app passwords?)\b", re.I)),
    ("accept_terms", re.compile(r"\b(i agree|agree (and|&) continue|i accept|"
                                r"accept (the |all )?(terms|agreement|conditions|eula|"
                                r"policy|privacy policy|cookies)|accept all)\b", re.I)),
    ("other_account", re.compile(r"\b(log ?in as|sign ?in as|on behalf of|"
                                 r"impersonat\w+|someone else'?s account)\b", re.I)),
]
_TRADE_VERB = re.compile(r"\b(buy|sell|place (an? )?order|square off|short sell|"
                         r"invest now|confirm order)\b", re.I)
_TRANSFER_VERB = re.compile(r"\b(transfer|send|pay|withdraw)\b", re.I)


def _action_text(f: "ActionFacts") -> str:
    parts: list[str] = []

    def walk(v, key=""):
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, str(k).lower())
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x, key)
        elif isinstance(v, str) and key in ACTION_KEYS:
            parts.append(v)
    walk(f.args)
    return " | ".join(parts)


def classify(f: "ActionFacts", extra: Optional[dict] = None) -> str:
    """The hard-block category of a call, or "" when it isn't one."""
    mapped = (extra or {}).get(f.tool)
    if mapped in CATEGORIES:
        return mapped
    name = f.tool.split("_", 2)[-1] if f.tool.startswith("mcp_") else f.tool
    for cat, rx in _NAME_RULES:
        if rx.search(name):
            return cat
    text = _action_text(f)
    if not text:
        return ""
    domains = " ".join(f.domains + f.context_domains).lower()
    if _TRADE_VERB.search(text) and (_TRADE_CONTEXT.search(text)
                                     or any(b in domains for b in _BROKERS)):
        return "trade"
    for cat, rx in _TEXT_RULES:
        if rx.search(text):
            return cat
    if _TRANSFER_VERB.search(text) and _BANK_CONTEXT.search(text):
        return "money_transfer"
    return ""


def hand_off(category: str) -> str:
    return _HAND_OFF.get(category, "I can't do this one; please do it yourself.")
