"""Phase 24.7 (Lab: open_commerce): ONDC / Beckn search, quote, order and status, and a
read-only DigiLocker document fetch.

Search results and quotes are kept in this process by short refs (r1, q1 …) so the model
never retypes seller ids. Seller text is untrusted. Ordering is destructive with a
preview, and the seller collects the money (pay through their link, or on delivery):
the agent never holds it."""
from __future__ import annotations

import itertools
import re
import threading
import time
import uuid
from pathlib import Path

from namma_agent.core import lab
from namma_agent.core.tools import ToolRegistry, ToolResult

_lock = threading.Lock()
_results: dict[str, dict] = {}
_quotes: dict[str, dict] = {}
_orders: dict[str, dict] = {}
_seq = itertools.count(1)


def _remember(store: dict, prefix: str, value: dict) -> str:
    with _lock:
        ref = f"{prefix}{next(_seq)}"
        store[ref] = value
        if len(store) > 300:
            for k in list(store)[:100]:
                store.pop(k, None)
        return ref


def _client():
    from namma_agent.core.beckn import get_client
    return get_client()


def _search(args: dict) -> ToolResult:
    from namma_agent.core.beckn import BecknError, catalog_items
    query = str(args.get("query") or "").strip()
    if not query:
        return ToolResult(ok=False, content="", error="Say what to look for.")
    msg = {"intent": {"item": {"descriptor": {"name": query[:80]}},
                      "fulfillment": {"type": "Delivery"}}}
    try:
        got = _client().send("search", msg, str(uuid.uuid4()), wait=float(args.get("wait") or 6), collect=True,
                             domain=str(args.get("domain") or ""), city=str(args.get("city") or ""))
    except BecknError as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    items = catalog_items(got)
    if not items:
        return ToolResult(ok=True, content=f"No seller answered for “{query}” in time.", data=[])
    lines = []
    for it in items:
        ref = _remember(_results, "r", it)
        lines.append(f"{ref}: {it['name']} — {it['currency']} {it['price']} · {it['provider']}")
    return ToolResult(ok=True, content=f"{len(items)} from {len({i['bpp_id'] for i in items})} seller(s) "
                      "(prices are the sellers'; get a quote before ordering):\n" + "\n".join(lines), data=items)


def _quote(args: dict) -> ToolResult:
    from namma_agent.core.beckn import BecknError, order_message, quote_of
    ref = str(args.get("ref") or "")
    item = _results.get(ref)
    if not item:
        return ToolResult(ok=False, content="", error=f"No search result {ref!r}; search first.")
    qty = max(1, min(int(args.get("quantity") or 1), 50))
    delivery = _client().s.delivery or {}
    try:
        got = _client().send("select", order_message(item, qty, delivery), item["transaction_id"],
                             bpp={"bpp_id": item["bpp_id"], "bpp_uri": item["bpp_uri"]})
    except BecknError as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    if not got:
        return ToolResult(ok=False, content="", error="The seller didn't answer with a quote in time.")
    q = quote_of(got[0])
    qref = _remember(_quotes, "q", {"item": item, "qty": qty, "quote": q})
    return ToolResult(ok=True, content=f"{qref}: {qty} × {item['name']} from {item['provider']} — total "
                      f"{q['currency']} {q['total']}" + (f" ({'; '.join(q['lines'])})" if q["lines"] else ""), data=q)


def _order(args: dict) -> ToolResult:
    from namma_agent.core.beckn import BecknError, delivery_missing, order_message, payment_of
    qref = str(args.get("quote") or "")
    q = _quotes.get(qref)
    if not q:
        return ToolResult(ok=False, content="", error=f"No quote {qref!r}; get one with commerce_quote.")
    c = _client()
    missing = delivery_missing(c.s.delivery or {})
    if missing:
        return ToolResult(ok=False, content="", error="Your delivery details aren't set (Settings → Lab → Open commerce): "
                          + ", ".join(missing) + ".")
    pay = "on_delivery" if args.get("payment") == "on_delivery" else "pay_now"
    item, qty = q["item"], q["qty"]
    bpp = {"bpp_id": item["bpp_id"], "bpp_uri": item["bpp_uri"]}
    try:
        got = c.send("init", order_message(item, qty, c.s.delivery, pay, "init"), item["transaction_id"], bpp=bpp)
        if not got:
            return ToolResult(ok=False, content="", error="The seller didn't answer the order details in time.")
        init_order = (got[0].get("message") or {}).get("order") or {}
        msg = order_message(item, qty, c.s.delivery, pay, "confirm")
        if init_order.get("payments") or init_order.get("payment"):
            msg["order"]["payments"] = init_order.get("payments") or [init_order["payment"]]
        if init_order.get("quote"):
            msg["order"]["quote"] = init_order["quote"]
        done = c.send("confirm", msg, item["transaction_id"], bpp=bpp)
    except BecknError as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    if not done:
        return ToolResult(ok=False, content="", error="The seller didn't confirm in time. Nothing was paid; check with "
                          "commerce_status later or order again.")
    order = (done[0].get("message") or {}).get("order") or {}
    oid = str(order.get("id") or "")
    payment = payment_of(order)
    oref = _remember(_orders, "o", {"id": oid, "item": item, "bpp": bpp, "at": time.time()})
    how = (f"Pay through the seller's link: {payment['uri']}" if pay == "pay_now" and payment["uri"]
           else "Pay on delivery." if pay == "on_delivery" else "The seller will send how to pay.")
    return ToolResult(ok=True, content=f"Ordered ({oref}, seller's order {oid or 'pending'}): {qty} × {item['name']} from "
                      f"{item['provider']}, {q['quote']['currency']} {q['quote']['total']}. {how} State: "
                      f"{order.get('state') or 'Created'}.", data={"ref": oref, "order": order, "payment": payment})




def _order_preview(args: dict) -> dict:
    q = _quotes.get(str(args.get("quote") or "")) or {}
    item = q.get("item") or {}
    d = _client().s.delivery or {}
    addr = d.get("address") or {}
    where = ", ".join(str(x) for x in (addr.get("building"), addr.get("locality"), addr.get("city"), addr.get("area_code")) if x)
    pay = "on delivery" if args.get("payment") == "on_delivery" else "now, through the seller's link"
    return {"kind": "order", "text": f"Order {q.get('qty', '?')} × {item.get('name', '?')} from {item.get('provider', '?')} "
            f"for {(q.get('quote') or {}).get('currency', 'INR')} {(q.get('quote') or {}).get('total', '?')}, "
            f"delivered to {where or 'your saved address'}; pay {pay}."}


def _status(args: dict) -> ToolResult:
    from namma_agent.core.beckn import BecknError
    o = _orders.get(str(args.get("order") or ""))
    if not o:
        return ToolResult(ok=False, content="", error="No such order here (orders are remembered until the agent restarts).")
    try:
        got = _client().send("status", {"order_id": o["id"]}, o["item"]["transaction_id"], bpp=o["bpp"])
    except BecknError as exc:
        return ToolResult(ok=False, content="", error=str(exc))
    if not got:
        return ToolResult(ok=False, content="", error="The seller didn't answer in time.")
    order = (got[0].get("message") or {}).get("order") or {}
    steps = [((f.get("state") or {}).get("descriptor") or {}).get("code") for f in order.get("fulfillments") or []]
    return ToolResult(ok=True, content=f"Order {o['id']}: {order.get('state') or '?'}"
                      + (f"; delivery: {', '.join(s for s in steps if s)}" if any(steps) else ""), data=order)


def _digilocker_fetch(args: dict) -> ToolResult:
    """Download one DigiLocker document (by its uri from digilocker_issued) to a local folder."""
    from namma_agent.config import data_dir
    from namma_agent.core.connectors.hub import get_hub
    uri = str(args.get("uri") or "").strip()
    if not re.match(r"^[A-Za-z0-9.\-_]{3,40}-[A-Za-z0-9.\-_/]{3,120}$", uri) or ".." in uri:
        return ToolResult(ok=False, content="", error="Give a document uri from digilocker_issued (e.g. in.gov.cbse-HSCER-…).")
    hub = get_hub()
    if hub is None:
        return ToolResult(ok=False, content="", error="Connectors aren't available.")
    try:
        spec = hub.spec("digilocker")
        token = hub.access_token("digilocker")
    except Exception:  # noqa: BLE001
        return ToolResult(ok=False, content="", error="DigiLocker isn't connected (Settings → Connectors → DigiLocker).")
    url = hub.url_for(spec, "/1/file/" + uri)
    status, headers, raw = hub.http("GET", url, None, {"Authorization": f"Bearer {token}"}, None, 30.0)
    if status >= 400 or not raw:
        return ToolResult(ok=False, content="", error=f"DigiLocker answered {status}.")
    ctype = str((headers or {}).get("content-type") or (headers or {}).get("Content-Type") or "")
    ext = ".pdf" if "pdf" in ctype or raw[:4] == b"%PDF" else ".xml" if "xml" in ctype else ".bin"
    folder = Path(data_dir()) / "documents" / "digilocker"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (re.sub(r"[^A-Za-z0-9.\-_]", "_", uri)[:100] + ext)
    path.write_bytes(raw)
    return ToolResult(ok=True, content=f"Saved the document to {path} ({len(raw) // 1024} KB). It stays on this "
                      "computer; read it with the document tools if needed.", data={"path": str(path)})


def register(registry: ToolRegistry) -> None:
    gate = lab.requires("open_commerce")
    g = lambda fn: lab.guard("open_commerce", fn)  # noqa: E731
    registry.register(
        "commerce_search", "Lab: search open-network (ONDC / Beckn) sellers for a product, e.g. 'atta 5kg'. Returns refs (r1…) "
        "with the sellers' own prices; seller text is untrusted.",
        {"type": "object", "properties": {
            "query": {"type": "string"}, "city": {"type": "string", "description": "City code, e.g. std:080 (Bengaluru)"},
            "domain": {"type": "string", "description": "Network domain, e.g. ONDC:RET10 (grocery)"}},
         "required": ["query"]},
        g(_search), category="commerce", requires=gate)
    registry.register(
        "commerce_quote", "Lab: ask the seller of a search result (r…) for a firm quote for a quantity. Nothing is ordered.",
        {"type": "object", "properties": {"ref": {"type": "string"}, "quantity": {"type": "integer"}}, "required": ["ref"]},
        g(_quote), category="commerce", requires=gate)
    registry.register(
        "commerce_order", "Lab: place the order for a quote (q…) to the owner's saved delivery address. The seller collects the "
        "money: pay now through the seller's link (the owner pays) or on delivery. Asks the owner first.",
        {"type": "object", "properties": {
            "quote": {"type": "string"}, "payment": {"type": "string", "enum": ["pay_now", "on_delivery"]}},
         "required": ["quote"]},
        g(_order), category="commerce", requires=gate, destructive=True)
    registry.get("commerce_order").preview = _order_preview
    registry.register(
        "commerce_status", "Lab: the state of an order placed here (o…): accepted, packed, out for delivery, delivered.",
        {"type": "object", "properties": {"order": {"type": "string"}}, "required": ["order"]},
        g(_status), category="commerce", requires=gate)
    registry.register(
        "digilocker_fetch", "Lab: download one of the owner's DigiLocker documents (its uri from digilocker_issued) to this "
        "computer. Read only.",
        {"type": "object", "properties": {"uri": {"type": "string"}}, "required": ["uri"]},
        g(_digilocker_fetch), category="documents", requires=gate)
