// Phase 24.5 (Lab: mailbox): a Cloudflare Email Worker that hands forwarded mail to your agent.
//
// Cloudflare Email Routing → this worker → POST https://<your agent>/api/mailbox/inbound
// with the mailbox secret. The agent keeps a message only if it came from one of your own
// addresses (Settings → Lab → Mailbox), so mail from anyone else is rejected.
//
// Settings (wrangler.toml / dashboard):
//   NAMMA_URL             vars:   https://agent.example.com   (your agent, over HTTPS)
//   NAMMA_MAILBOX_SECRET  secret: wrangler secret put NAMMA_MAILBOX_SECRET
const MAX_BYTES = 5 * 1024 * 1024;

export default {
  async email(message, env) {
    if (message.rawSize > MAX_BYTES) {
      message.setReject("Message too large");
      return;
    }
    const raw = await new Response(message.raw).arrayBuffer();
    let res;
    try {
      res = await fetch(new URL("/api/mailbox/inbound", env.NAMMA_URL), {
        method: "POST",
        headers: {
          "content-type": "message/rfc822",
          "x-namma-mailbox": env.NAMMA_MAILBOX_SECRET,
          "x-envelope-from": message.from,
          "x-envelope-to": message.to,
        },
        body: raw,
      });
    } catch (e) {
      // The agent is unreachable: let the sending server retry later.
      throw new Error("Agent unreachable");
    }
    if (res.status === 403 || res.status === 404) message.setReject("Not accepted");
    else if (!res.ok) throw new Error(`Agent answered ${res.status}`);
  },
};
