"""The server's fingerprint-signed approvals (Phase 23.1 / 23.2), between the
approval card and the executor.

For a step that must be signed (:func:`approval_signing.needs_signature`) the
server issues a challenge over the exact call (``{"tool", "args"}``), puts it on the
approval card, and waits. The paired phone shows the card wherever it is open
("approve on phone"), checks the hash against the call it displays, and signs
``namma-approval-v1|nonce|hash`` after a fingerprint. A desktop click can't answer
it: the answer must carry a valid signature from a registered phone key.

For a money tool a verified signature also mints the single-use capability token
(:func:`capabilities.payment_token`) that the executor demands — so a payment runs
only after a fingerprint on the owner's phone, and only for the merchant, amount
and currency that were approved.
"""
from __future__ import annotations

from typing import Callable, Optional

from namma_agent.core.logger import logger

#: ask(extra card fields) -> the client's answer dict ({approved, nonce, signature, …})
#: or None when nobody answered (timeout, Stop).
AskFn = Callable[[dict], Optional[dict]]


def preview_of(tool, args: dict) -> Optional[dict]:
    """What the card shows before the step runs (a form about to be submitted, the
    amount read from a checkout page), or None."""
    fn = getattr(tool, "preview", None)
    if not callable(fn):
        return None
    try:
        out = fn(args)
    except Exception as exc:  # noqa: BLE001 — the card still shows the call
        logger.info("[approval] preview failed: %s", exc)
        return None
    return out if isinstance(out, dict) and out else None


def signed_approval(tool_name: str, args: dict, tool, ask: AskFn, *, signer=None, gate=None,
                    notice: Callable[[str], None] = lambda _t: None) -> Optional[bool]:
    """Run the signed round trip when this step needs one.

    Returns None when it doesn't (the caller shows the ordinary card), else whether
    the step is approved. A money tool with no phone paired is refused: a tap can't
    stand in for the fingerprint."""
    from namma_agent.core import approval_signing as sig

    signer = signer or sig.get_signer()
    if not sig.needs_signature(tool_name, tool, signer.mode()):
        return None
    money = getattr(tool, "money", None) is not None
    if not signer.has_key():
        if money:
            notice("Payments need your fingerprint on your paired phone. Open the app on your "
                   "phone (linked to this agent) so it registers its approval key, then ask again.")
            return False
        return None              # sends fall back to a tap until a phone is paired
    action = {"tool": tool_name, "args": args or {}}
    ch = signer.challenge(action)
    answer = ask({"signed": True, "challenge": {"nonce": ch["nonce"], "hash": ch["hash"],
                                                "message": ch["message"], "expires": ch["expires"]}})
    if not answer or not answer.get("approved"):
        return False
    verdict = signer.verify(str(answer.get("nonce") or ""), action, str(answer.get("signature") or ""))
    if not verdict.ok:
        logger.warning("[approval] signed approval of %s refused: %s", tool_name, verdict.reason)
        notice(f"Not approved: {verdict.reason}")
        return False
    if money:
        from namma_agent.core import capabilities as caps
        req = tool.money(args or {})
        token = caps.payment_token(gate or caps.get_gate(), tool=tool_name, merchant=req.merchant,
                                   amount=float(req.amount or 0), currency=req.currency or "INR")
        caps.grant(tool_name, args or {}, token)
        logger.info("[approval] %s approved on phone %s; capability %s", tool_name,
                    verdict.device_id, token.fingerprint)
    return True
