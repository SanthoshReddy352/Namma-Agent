# Agent mailbox (Phase 24.5, Lab)

An email address you forward receipts and tickets to. The agent reads what each one
says (amount, order number, merchant; PNR, train or flight, date, route) without a
model, keeps it in a private list, and watchers can act on new mail.

## What you need

- A domain on Cloudflare (Email Routing is free) and your agent reachable over HTTPS
  (for example the hosted agent on your server behind its TLS proxy).

## Set it up

1. In the agent: **Settings → Lab** → turn on **Lab** and **Mailbox**. Under *Mailbox*,
   add your own addresses (the ones you'll forward from) and press **New secret**. Copy it:
   it's shown once.
2. Deploy the worker: in this folder set `NAMMA_URL` in `wrangler.toml`, then
   ```bash
   npx wrangler deploy
   npx wrangler secret put NAMMA_MAILBOX_SECRET   # paste the secret
   ```
3. Cloudflare dashboard → your domain → **Email → Email Routing** → enable it, then
   **Routes** → *Custom address* (e.g. `inbox@your-domain`) → action **Send to a Worker** →
   `namma-mailbox`.
4. Forward a receipt to that address. It shows in Settings → Lab → Mailbox, and the agent
   can read it (`mailbox_list`, `mailbox_read`).

Tip: in Gmail, a filter can auto-forward mail from your shops and airlines to it.

## Safety

- Only mail from the addresses you listed is kept; everything else is rejected and never
  stored. (Sender addresses can be forged, so the next two points always hold.)
- Mail is untrusted text: it's screened for prompt injection, and the agent's mailbox tools
  only read. Nothing in an email can make the agent act on its own.
- Attachments are listed by name and size, never opened.
- The secret is stored only as a hash. A new one replaces the old: update the worker.
