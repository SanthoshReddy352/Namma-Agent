# Connectors: signing in, access keys and the owner's setup

Connectors (Settings → **Connectors**) let the agent use your accounts: Google
(Gmail, Calendar, Drive, Docs, Sheets, Tasks, Contacts), Microsoft, GitHub and any
other OAuth service. Tokens stay sealed in the agent's vault on the machine that
runs the agent. The model never sees them.

---

## 1. Access keys: which one, and where to find it

| How you run the agent | Access key | Where you see it |
|---|---|---|
| **Desktop app on its own** | None you ever type. The app makes a new private key at each launch, and only its own window uses it. | Settings → Devices explains this and shows no key. |
| **A server (VPS, Oracle)** | The server's `NAMMA_AUTH_TOKEN` (the *owner key*: full control). | Settings → Devices → **Access key** (Show / Copy), signed in as the owner. On the server: `grep NAMMA_AUTH_TOKEN /opt/namma-agent/.env`. |
| **A device linked to a server** (desktop app, phone, browser) | Its own device key (`nmd_…`), revocable on its own. | On that device: Settings → Devices → **Access key**. |

The standalone desktop key and a server's keys are always different. A linked
device never sees the owner key.

**You don't need to keep a key to sign in.** The sign-in screen also accepts a
one-time **sign-in code**:

- on any device already signed in: Settings → Devices → **Link a device**;
- or on the server: `sudo -u namma /opt/namma-agent/.venv/bin/python -m namma_agent devices pair`.

Type the 8-character code into the browser's "Sign in to this agent" box. The
browser becomes a linked device with its own key.

---

## 2. Signing in to a connector on a hosted agent

The sign-in itself runs on the **server**: it keeps the PKCE verifier and
receives the tokens. Your browser only shows the provider's consent page, and the
provider then sends the browser back to the server's callback address.

**Once per server, for Google:** the server needs the OAuth client too. Either:

- from a linked desktop or the web page: Settings → Connectors → Google → paste
  the **client ID**, then the **client secret** in the secure field; or
- on the server: add `GOOGLE_OAUTH_CLIENT_ID=…` and `GOOGLE_OAUTH_CLIENT_SECRET=…`
  to `/opt/namma-agent/.env`, then `sudo systemctl restart namma-agent`.

### 2a. From the desktop app linked to the server

1. Desktop app → Settings → **Connectors** → **Sign in** on Google.
2. Your system browser opens Google. Choose the account and approve.
3. Google sends the browser back to `http://127.0.0.1:<port>/api/oauth/google/callback`.
   With an SSH-linked desktop, that port is the app's own SSH tunnel to the
   server, so the code reaches the server. A Google **Desktop app** client accepts
   any loopback port.
4. The browser tab shows **Signed in — Connected as you@…**. Close it. The app
   updates by itself.

If the server has a public HTTPS address (`server.public_url`), Google returns to
that address instead. That address must be on the OAuth client's redirect list:
a **Web** client, or the relay (section 3, step 6).

### 2b. From a terminal (SSH)

On your PC, open the SSH session with a tunnel on port 8000:

```powershell
ssh -i "C:\Users\santh\Downloads\Namma Keys\ssh-key-2026-10-29.key" -L 8000:127.0.0.1:8000 ubuntu@129.225.118.78
```

On the server, in that session:

```bash
cd /opt/namma-agent
sudo -u namma .venv/bin/python -m namma_agent connectors list
sudo -u namma .venv/bin/python -m namma_agent connectors connect google --label Personal
```

1. It prints a link. Open it in the browser on your PC and approve.
2. Google returns to `http://127.0.0.1:8000/…` on your PC. The tunnel carries it
   to the server, and the terminal prints `Signed in to google as …`.
3. Without the tunnel (or if port 8000 on your PC is busy) the page won't load:
   copy its full address from the address bar, paste it into the terminal, and
   press Enter.

Other forms: `--device` signs in with a code where the service offers it
(Microsoft, GitHub). API-key connectors ask for the key with a hidden prompt.
`--url` and `--token` point the command at another agent.

### 2c. "Internal Server Error" after Google (fixed 2026-12-13)

This was the Windows Credential Manager refusing Google's token bundle, which is
over its ~1,280-character limit. Long secrets are now split into numbered parts.
After the sign-in, a token-protected server now shows a result page instead of
opening the app, which used to show the access-key screen.

---

## 3. Owner setup for Google (Phase 18, the steps only you can do)

Use the dedicated Google account and Cloud project you created for Namma Agent.

1. **Enable the APIs.** Console → *APIs & Services* → *Library*. Enable each:
   Gmail API, Google Calendar API, Google Drive API, Google Docs API, Google Sheets
   API, Google Tasks API, People API.
2. **Finish the consent screen.** *Google Auth Platform* → *Branding*: app name,
   logo, support email. Add the homepage (your `landing/` site), plus a privacy
   policy and terms page, all on a domain you own. Verify that domain in
   Google Search Console (*Branding* links to it).
3. **Scopes.** *Data Access* → add:
   - non-restricted: `openid`, `email`, `profile`, `.../auth/calendar`,
     `.../auth/drive.file`, `.../auth/tasks`, `.../auth/contacts.readonly`;
   - restricted (Gmail): `.../auth/gmail.readonly`, `.../auth/gmail.send`.

   While the app is in **Testing**, add yourself and up to 100 people under
   *Audience → Test users*. They can sign in now with every scope.
4. **Verification, in two submissions.**
   1. Without the Gmail scopes: submit for verification. This is quick (days).
   2. Then add the Gmail scopes and submit again. Restricted scopes need Google's
      yearly security assessment (CASA) by an approved assessor. This takes weeks
      and has a cost. Until it passes, Gmail works for test users, for people with
      their own client, or through `gws`.

   Record each submission date and result in PROGRESS.md's decision log.
5. **Android client.** *Clients* → *Create client* → **Android**:
   - Package name: `com.namma.agent`
   - SHA-1 (release key `namma-android-release.jks`, alias `namma`):
     `11:5C:91:B4:9C:B9:37:FE:6C:9A:74:52:6D:C9:54:E3:4F:4E:39:CB`

   For the debug build add a second Android client: package
   `com.namma.agent.debug`, with the SHA-1 from `keytool -list -v -keystore
   %USERPROFILE%\.android\debug.keystore -storepass android`.
6. **Relay for servers with a public address.**
   1. Publish `landing/public/oauth/relay.html` and `relay.js` on your domain, for
      example `https://<your-domain>/oauth/relay.html`.
   2. *Clients* → *Create client* → **Web application** → Authorized redirect URI =
      that relay address.
   3. On each such server, set `connectors.relay_url: https://<your-domain>/oauth/relay.html`.

   SSH-linked servers (section 2a) don't need this.
7. **Agent-access policy (before 2027-02-01).** Read Google's current API Services
   User Data Policy and any AI/agent terms. Note in the decision log what applies
   to an agent acting on a user's Gmail and Calendar.
8. **Two services with no preset (Strava, Calendly)**, for the custom-connector
   live check:
   - Strava: strava.com/settings/api → create an app. Set the *Authorization
     Callback Domain* to `127.0.0.1`.
   - Calendly: developer.calendly.com → create an OAuth app. Set the redirect URI
     to the one Namma shows in Settings → Connectors → *Add any other service*.

   Then in Setup mode, ask "connect my Strava" and "connect my Calendly", paste
   each client ID and secret when the card asks, and approve.

When 1–5 are done, tell the agent's developer (or Claude) to run the live checks:
refresh after expiry, a write with write access on, disconnect and revoke, a
second account, and the Setup-agent path.
