# Free AI models for testing

Every provider below has a free plan with no card on file. All of them are already
in Namma Agent's provider list. Free limits change often, so check each
provider's own page before relying on a number here.

## Update 2026-12-15: NVIDIA retired Mistral Large 4

NVIDIA retired `mistralai/mistral-large-4-1t-a52b` on 2026-12-15 09:00 UTC (HTTP 410
"reached its end of life"). The replacement free default is **NVIDIA
`minimaxai/minimax-m3.1-flash`**: tool calls work (3 s for a short call), and it ran full
agent turns on the phone that day (routes, the Learning Room, a payment card). At the
same time `moonshotai/kimi-k3.1-pro` returned 503 (overloaded), and `z-ai/glm-5.3-flash`
and `qwen/qwen4-35b-a3b` timed out after 90 s. On the phone, Settings → Model → the
refresh button switches a saved model to another one from the same provider and keeps
the key.

## Tested on 2026-12-13 with the owner's keys (rechecked with fresh keys the same day)

| Provider (key in `.env`) | Model | Full agent turn | Images | Notes |
|---|---|---|---|---|
| NVIDIA NIM (`NVIDIA_API_KEY`) | `mistralai/mistral-large-4-1t-a52b` | ✅ tools work | ✅ | Was the best free default; **retired 2026-12-15** (see above). |
| NVIDIA NIM | `moonshotai/kimi-k3.1-pro` | – | – | Returned 503 (overloaded) at test time |
| **Groq** (`GROQ_API_KEY`) | `openai/gpt-oss-120b`, `qwen/qwen3.8-27b` | ⚠️ short chat only | ❌ (text only) | Free tier caps 7,000–8,000 tokens per minute. One full agent request is ~10,000. Works with a trimmed toolset; a web search still goes over. Very fast. |
| **OpenCode Zen** (`OPENCODE_ZEN_API_KEY`) | `big-pickle` and 10 `*-free` models | ❌ | – | Key accepted, but every call returns 429 "Free usage limit reached. Free models work in OpenCode": the free models now run only inside the OpenCode app. Over the API you need OpenCode Go or Zen credit |
| **Mistral** (`MISTRAL_API_KEY`) | `mistral-small-latest`, `mistral-medium-latest` | ❌ until activated | – | Key accepted (51 models listed), but chats return 402 "You need a subscription". Turn on the free **Experiment** plan in admin.mistral.ai (phone check), then it works |
| **Google Gemini** (`GOOGLE_API_KEY`) | `gemini-2.5-flash` | – | – | The key in `.env` got **403 "permission denied"**: make a new key at aistudio.google.com/apikey (it enables the API for you) |
| **OpenRouter** (`OPENROUTER_API_KEY`) | any `…:free` model (11 listed today) | not tested | some | Free key; 50 requests a day, or 1,000 a day after a one-time $10 top-up |
| **Cerebras** (`CEREBRAS_API_KEY`) | Llama / Qwen | not tested | – | Free tier per its console |

## What's configured in the app

In `data/user_config.yaml` (your real config), with **OpenAI left as the primary**:

- providers **Groq** and **NVIDIA NIM** (keys read from `.env`);
- models **Mistral Large 4 (NVIDIA, free)**, **GPT-OSS 120B (Groq, free)** and
  **Qwen3.8 27B (Groq, free)**. The Groq ones have a trimmed toolset
  (`tools_allow: general, file_ops, web, memory`) and `max_tokens: 1024`, so they fit
  the free per-minute cap.

`NVIDIA_API_KEY` was added to `.env` with the value of your `NVDIA_API_KEY` line
(misspelled; the provider reads `NVIDIA_API_KEY`). The old line is kept.

**To use one:** pick it from the composer's model chip. To make it the default:
Settings → **Model** → *Default model* → choose it. With the OpenAI key out of
credit, choose Mistral Large 4 there.

## Adding another free provider

1. Get the key from the provider's page (in the table above).
2. Settings → **Model** → **Add a model**: pick the provider, paste the key, choose
   the model id from the table, and test it before it's saved.
3. Or put `<PROVIDER>_API_KEY=…` in `.env`, then do step 2 (the key is found).

## Changing a key

Run this and type the key at the hidden prompt (Enter keeps the current one). It
writes the names the app reads (`GROQ_API_KEY`, `NVIDIA_API_KEY`, `MISTRAL_API_KEY`,
`OPENCODE_ZEN_API_KEY`) to `D:\AGI\.env`:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "D:\AGI\.live-test\set-keys.ps1"
```

`D:\AGI\.live-test\probe-keys.py` then checks each key (a reply, a tool call, an image)
without printing it. Restart the app after changing `.env`.

## Notes

- Free tiers may keep your prompts for training (Google's free tier says so). Don't
  test with private mail or files on them.
- A model that can't take images still works: the agent tells you it can't see
  the picture and suggests a model that can.
