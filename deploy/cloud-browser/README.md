# Cloud browser (Phase 24.4, Lab)

A Chromium on your own server that the agent drives instead of a browser on your computer.
You watch it live from the web app or the phone and can **take over** at any time — to sign
in, solve a captcha, or type a code — then **hand it back**. Self-hosted only (decision D-6):
no third-party browser service ever sees your sessions.

## Run it

On the server where the agent runs (`deploy/install.sh` sets up the agent):

```bash
cd deploy/cloud-browser
docker compose up -d
curl -s http://127.0.0.1:9222/json/version   # prints the browser's version
```

Then in the agent: **Settings → Lab** → turn on **Lab** and **Cloud browser**, type
`http://127.0.0.1:9222` under *Cloud browser* and Save. The agent's next browser step uses it.

Small server (the compose file asks for 1.5 GB) or no Docker? The server installer sets up
Playwright's headless Chromium as its own service instead, about 100 MB idle, its port on
127.0.0.1 only (`run-headless.sh` + `namma-cloud-browser.service`):

```bash
sudo bash /opt/namma-agent/deploy/install.sh --cloud-browser
curl -s http://127.0.0.1:9222/json/version
```

Any other Chromium works too:

```bash
chromium --headless=new --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222 \
  --user-data-dir=$HOME/.namma-cloud-browser --no-first-run
```

## Safety

- The debugging port gives full control of the browser. It is bound to `127.0.0.1`; never
  expose it, open it in a firewall, or proxy it.
- The agent never types passwords, card numbers or codes, and never solves captchas. It asks
  you to take over (`browser_hand_over`) and waits until you hand the browser back.
- While you have control, the agent's browser steps are refused.
- Your taps and keys reach the page only from signed-in clients of your own agent, and only
  while you have control.

## Watching

- Web: Settings → Lab → *Open live view*, or it opens by itself when the agent asks for you.
- Phone (linked to this server): Settings → Lab → *Open the agent's browser, live*.
