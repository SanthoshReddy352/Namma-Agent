"""Phase 22.1: train the "Hey <assistant name>" wake word.

    python scripts/train_wakeword.py                 # phrase from assistant.name
    python scripts/train_wakeword.py --phrase "Hey Namma Agent" --work .wakeword

Steps (each cached under --work, so a rerun skips what's done):
  1. voices: the phrase spoken by edge-tts neural voices (English accents + Indian
     languages' voices reading it) and the local Windows voices; near-miss phrases and
     ordinary sentences as negatives. Voices are split by speaker: ~15 % are held out to
     measure false rejects on voices the model never heard.
  2. features: every clip padded with noise, sped up/slowed, gain-shifted, noise mixed at
     5-30 dB SNR and sometimes reverberated, then run through openWakeWord's frozen
     melspectrogram + embedding models (namma_agent/core/wakeword.py).
  3. train: a 1536→64→64→1 network in numpy (Adam, weighted cross-entropy) against the
     positives, the near-miss clips and a slice of openWakeWord's ACAV100M negative
     features; one round of hard-negative mining.
  4. measure: false accepts on openWakeWord's 10.7-hour validation features (never used
     for training) and false rejects on held-out voices; the threshold is the lowest that
     keeps false accepts under the target per 10 hours.
  5. export: namma_agent/assets/wakeword/<phrase>.json (+ the Android app's assets).

Needs: numpy, onnxruntime, edge-tts, ffmpeg on PATH; Windows for the local voices.
Downloads (once, into --work/data): validation_set_features.npy and a slice of
openwakeword_features_ACAV100M_2000_hrs_16bit.npy from huggingface.co/datasets/davidscripka/openwakeword_features.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from namma_agent.core.wakeword import (  # noqa: E402
    EMB_WINDOW,
    SAMPLE_RATE,
    FeatureModels,
    WakeHead,
    false_accepts,
    phrase_for,
    slug,
    windows_of,
)

NEAR_MISSES = [
    "Hey Namma", "Namma Agent", "Hey Nanna", "Hey Amma", "Hey mama", "Hey agent", "Hey, the agent",
    "Hey Alexa", "Hey Google", "OK Google", "Hey Siri", "Namaste", "Hey Nana, wait", "Hey manager",
    "Hey, name a gent", "Hey Anna", "Hey Nemo", "Hey Norma", "Hey Emma", "Hey Gemma", "Hey Mona agent",
    "Hey Namma Agency", "Hey there", "Hey man", "Namma ooru", "Hey, a new agent", "Hey Nimmi",
    "Hey, nam agent", "Namma metro", "Hey Ramma", "Hey Panama", "Hey Pamela", "Hey Mamta",
]
SENTENCES = [
    "Can you send the report by tomorrow morning?", "The agent will call you back in ten minutes.",
    "I think we should order dinner now.", "Namma Bengaluru is getting very crowded these days.",
    "Turn left at the next signal and then go straight.", "Let me know when the meeting starts.",
    "What time does the train leave from Mysuru?", "My mother called me this afternoon.",
    "Please hand me that blue notebook on the table.", "The weather is pleasant in the evening.",
    "Have you seen my phone anywhere?", "We need to pay the electricity bill this week.",
    "He said the travel agent booked the wrong hotel.", "Okay, I will check and tell you.",
    "Hey, how was your day at work?", "Hey, did you watch the match last night?",
    "This song reminds me of college.", "Let's go to the market on Sunday.",
    "The children are playing in the park.", "Remind me to water the plants.",
]
TEXT_VARIANTS = ["{p}", "{p}.", "{p}!", "{p}?", "{p}, ", "{low}"]


# ── audio helpers ────────────────────────────────────────────────────────────

def decode(data: bytes) -> np.ndarray:
    """Any audio bytes → 16 kHz mono int16, through ffmpeg."""
    out = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1",
                          "-ar", str(SAMPLE_RATE), "pipe:1"], input=data, capture_output=True, check=True)
    return np.frombuffer(out.stdout, dtype=np.int16)


def read_wav(p: Path) -> np.ndarray:
    with wave.open(str(p)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def write_wav(p: Path, a: np.ndarray) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(np.asarray(a, dtype=np.int16).tobytes())


def trim(a: np.ndarray, thresh: int = 300) -> np.ndarray:
    idx = np.flatnonzero(np.abs(a.astype(np.int32)) > thresh)
    return a[max(0, idx[0] - 800): idx[-1] + 800] if len(idx) else a


# ── 1. voices ────────────────────────────────────────────────────────────────

async def _edge_one(text: str, voice: str, rate: str, pitch: str, out: Path, sem: asyncio.Semaphore) -> bool:
    import edge_tts
    if out.exists():
        return True
    async with sem:
        for attempt in range(3):
            try:
                buf = bytearray()
                async for chunk in edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).stream():
                    if chunk["type"] == "audio":
                        buf.extend(chunk["data"])
                if not buf:
                    return False
                write_wav(out, trim(decode(bytes(buf))))
                return True
            except Exception:  # noqa: BLE001 — network hiccup; retry
                await asyncio.sleep(1 + attempt)
        return False


async def edge_voices() -> list[str]:
    import edge_tts
    vs = await edge_tts.list_voices()
    keep = [v["ShortName"] for v in vs if v["Locale"].startswith("en-") or v["Locale"].endswith("-IN")]
    return sorted(keep)


def sapi_voices(texts: list[tuple[str, Path, str, int]]) -> None:
    """Windows' own voices (System.Speech). texts: (text, out, voice, rate)."""
    todo = [t for t in texts if not t[1].exists()]
    if not todo or os.name != "nt":
        return
    lines = "\n".join(f"{v}\t{r}\t{o}\t{t}" for t, o, v, r in todo)
    script = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
foreach ($line in [IO.File]::ReadAllLines($env:NAMMA_SAPI_LIST)) {
  $p = $line.Split("`t", 4)
  $s.SelectVoice($p[0]); $s.Rate = [int]$p[1]
  [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($p[2])) | Out-Null
  $s.SetOutputToWaveFile($p[2], $fmt); $s.Speak($p[3]); $s.SetOutputToNull()
}
$s.Dispose()
"""
    lst = Path(todo[0][1]).parent.parent / "_sapi_list.txt"
    lst.write_text(lines, encoding="utf-8")
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True,
                   env={**os.environ, "NAMMA_SAPI_LIST": str(lst)})
    for _, o, _, _ in todo:          # trim in place
        if o.exists():
            write_wav(o, trim(read_wav(o)))


def list_sapi() -> list[str]:
    if os.name != "nt":
        return []
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer)"
                          ".GetInstalledVoices() | % { $_.VoiceInfo.Name }"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    return [x.strip() for x in out.stdout.splitlines() if x.strip()]


def make_voices(phrase: str, work: Path, rng: random.Random) -> dict:
    clips = work / "clips"
    voices = asyncio.run(edge_voices())
    sapi = list_sapi()
    speakers = [f"edge:{v}" for v in voices] + [f"sapi:{v}" for v in sapi]
    held = set(rng.sample(speakers, max(3, len(speakers) * 15 // 100)))
    rates = ["-20%", "-10%", "+0%", "+10%", "+20%"]
    pitches = ["-10Hz", "+0Hz", "+10Hz"]
    jobs = []      # (text, voice, rate, pitch, path)
    for v in voices:
        for r in rates:
            for pt in rng.sample(pitches, 2):
                t = rng.choice(TEXT_VARIANTS).format(p=phrase, low=phrase.lower())
                h = hashlib.md5(f"{t}|{v}|{r}|{pt}".encode()).hexdigest()[:10]
                jobs.append((t, v, r, pt, clips / "pos" / f"{v}_{h}.wav"))
        for t in rng.sample(NEAR_MISSES, 10):
            r = rng.choice(rates)
            h = hashlib.md5(f"{t}|{v}|{r}".encode()).hexdigest()[:10]
            jobs.append((t, v, r, "+0Hz", clips / "near" / f"{v}_{h}.wav"))
        for t in rng.sample(SENTENCES, 4):
            h = hashlib.md5(f"{t}|{v}".encode()).hexdigest()[:10]
            jobs.append((t, v, "+0%", "+0Hz", clips / "speech" / f"{v}_{h}.wav"))

    async def run_all():
        sem = asyncio.Semaphore(8)
        return await asyncio.gather(*[_edge_one(t, v, r, p, o, sem) for t, v, r, p, o in jobs])
    t0 = time.time()
    ok = asyncio.run(run_all())
    print(f"edge-tts: {sum(ok)}/{len(jobs)} clips ({time.time() - t0:.0f} s)")

    sjobs = []
    for v in sapi:
        tag = v.replace(" ", "")
        for r in range(-4, 5):
            t = rng.choice(TEXT_VARIANTS).format(p=phrase, low=phrase.lower())
            sjobs.append((t, clips / "pos" / f"SAPI{tag}_r{r}.wav", v, r))
        for i, t in enumerate(rng.sample(NEAR_MISSES, 12)):
            sjobs.append((t, clips / "near" / f"SAPI{tag}_{i}.wav", v, rng.randint(-3, 3)))
        for i, t in enumerate(rng.sample(SENTENCES, 6)):
            sjobs.append((t, clips / "speech" / f"SAPI{tag}_{i}.wav", v, 0))
    sapi_voices(sjobs)
    return {"speakers": speakers, "held_out": sorted(held)}


def speaker_of(p: Path) -> str:
    n = p.stem
    if n.startswith("SAPI"):
        return "sapi:" + n[4:].rsplit("_", 1)[0]
    return "edge:" + n.rsplit("_", 1)[0]


# ── 2. features ──────────────────────────────────────────────────────────────

def rir(rng: np.random.Generator) -> np.ndarray:
    rt60 = rng.uniform(0.15, 0.6)
    n = int(rt60 * SAMPLE_RATE)
    t = np.arange(n) / SAMPLE_RATE
    h = rng.normal(0, 1, n) * np.exp(-6.9 * t / rt60)
    h[0] = 1.0 / max(0.3, rng.uniform(0.3, 1.0))
    return h / np.sqrt(np.sum(h ** 2))


def pink(n: int, rng: np.random.Generator) -> np.ndarray:
    w = np.fft.rfft(rng.normal(0, 1, n))
    f = np.maximum(np.fft.rfftfreq(n), 1.0 / n)
    return np.fft.irfft(w / np.sqrt(f), n)


def augment(a: np.ndarray, rng: np.random.Generator, babble: list[np.ndarray], total_s: float,
            end_at: float) -> tuple[np.ndarray, int]:
    """Returns (clip, sample index where the speech ends)."""
    x = a.astype(np.float32)
    sp = rng.uniform(0.88, 1.12)
    if abs(sp - 1) > 0.01:
        idx = np.arange(0, len(x) - 1, sp)
        x = np.interp(idx, np.arange(len(x)), x).astype(np.float32)
    if rng.random() < 0.45:
        x = np.convolve(x, rir(rng))[: len(x) + SAMPLE_RATE // 4]
    peak = np.max(np.abs(x)) + 1e-6
    x = x / peak * 32767 * 10 ** (rng.uniform(-18, -1) / 20)
    total = int(total_s * SAMPLE_RATE)
    end = int(min(total - 1, end_at * SAMPLE_RATE))
    start = max(0, end - len(x))
    out = np.zeros(total, dtype=np.float32)
    seg = x[-(end - start):] if end - start < len(x) else x
    out[start:start + len(seg)] = seg
    # noise: white/pink at an SNR, and sometimes quiet speech babble
    sig_pow = np.mean(seg ** 2) + 1e-6
    snr = rng.uniform(5, 30)
    nz = pink(total, rng) if rng.random() < 0.6 else rng.normal(0, 1, total)
    nz = nz / (np.sqrt(np.mean(nz ** 2)) + 1e-9) * np.sqrt(sig_pow / 10 ** (snr / 10))
    out += nz
    if babble and rng.random() < 0.3:
        b = babble[rng.integers(len(babble))].astype(np.float32)
        b = np.resize(b, total) * 10 ** (rng.uniform(-30, -15) / 20)
        out += b
    out += rng.normal(0, 20, total)           # the mic's own noise floor (see wakeword.py)
    return np.clip(out, -32768, 32767).astype(np.int16), start + len(seg)


def features(work: Path, models: FeatureModels, meta: dict, copies: int, seed: int) -> dict:
    cache = work / "features.npz"
    if cache.exists():
        d = np.load(cache)
        return {k: d[k] for k in d.files}
    rng = np.random.default_rng(seed)
    clips = work / "clips"
    babble = [read_wav(p) for p in sorted((clips / "speech").glob("*.wav"))[:200]]
    held = set(meta["held_out"])
    pos_tr, pos_te, neg_tts, te_ids = [], [], [], []
    total_s = 2.4
    t0 = time.time()
    for p in sorted((clips / "pos").glob("*.wav")):
        a = read_wav(p)
        test = speaker_of(p) in held
        for _ in range(1 if test else copies):
            end_at = rng.uniform(1.6, 2.2)
            clip, end = augment(a, rng, babble, total_s, end_at)
            emb = models.clip_embeddings(clip)
            # window k ends at sample 1280*(k+10) - 640 (see clip_embeddings): keep the ones ending
            # from just before the speech ends to 0.32 s after.
            ends = 1280 * (np.arange(len(emb)) + 10) - 640
            w = windows_of(emb)
            wend = ends[EMB_WINDOW - 1:]
            sel = np.flatnonzero((wend >= end - 1280) & (wend <= end + 4 * 1280))
            if test:
                pos_te.append(w[sel])
                te_ids.append(np.full(len(sel), len(te_ids), dtype=np.int32))
            else:
                pos_tr.append(w[sel])
    for sub in ("near", "speech"):
        for p in sorted((clips / sub).glob("*.wav")):
            a = read_wav(p)
            for _ in range(2):
                clip, _ = augment(a, rng, babble, max(2.4, len(a) / SAMPLE_RATE + 1.0), rng.uniform(1.6, 2.3))
                neg_tts.append(windows_of(models.clip_embeddings(clip)))
    print(f"features: {time.time() - t0:.0f} s")
    out = {"pos_train": np.concatenate(pos_tr).astype(np.float16),
           "pos_test": np.concatenate(pos_te).astype(np.float16),
           "pos_test_clip": np.concatenate(te_ids),
           "neg_tts": np.concatenate(neg_tts).astype(np.float16)}
    np.savez(cache, **out)
    return out


# ── 3. train ─────────────────────────────────────────────────────────────────

class MLP:
    def __init__(self, sizes: list[int], rng: np.random.Generator):
        self.W = [rng.normal(0, np.sqrt(2.0 / a), (a, b)).astype(np.float32) for a, b in zip(sizes[:-1], sizes[1:])]
        self.b = [np.zeros(b, dtype=np.float32) for b in sizes[1:]]
        self.m = [np.zeros_like(p) for p in self.W + self.b]
        self.v = [np.zeros_like(p) for p in self.W + self.b]
        self.t = 0

    def forward(self, x):
        hs = [x]
        for i, (W, b) in enumerate(zip(self.W, self.b)):
            h = hs[-1] @ W + b
            hs.append(np.maximum(h, 0) if i < len(self.W) - 1 else h)
        return hs

    def logits(self, x, bs: int = 65536):
        return np.concatenate([self.forward(x[i:i + bs])[-1][:, 0] for i in range(0, len(x), bs)]) if len(x) else np.zeros(0)

    def step(self, x, y, wts, lr=1e-3, l2=1e-4, dropout=0.1, rng=None):
        hs = [x]
        masks = []
        for i, (W, b) in enumerate(zip(self.W, self.b)):
            h = hs[-1] @ W + b
            if i < len(self.W) - 1:
                h = np.maximum(h, 0)
                m = (rng.random(h.shape) > dropout).astype(np.float32) / (1 - dropout)
                h = h * m
                masks.append(m)
            hs.append(h)
        z = hs[-1][:, 0]
        p = 1 / (1 + np.exp(-np.clip(z, -40, 40)))
        g = ((p - y) * wts / wts.sum())[:, None].astype(np.float32)
        gW, gb = [None] * len(self.W), [None] * len(self.b)
        for i in reversed(range(len(self.W))):
            gW[i] = hs[i].T @ g + l2 * self.W[i]
            gb[i] = g.sum(0)
            if i:
                g = (g @ self.W[i].T) * (hs[i] > 0) * masks[i - 1]
        self.t += 1
        for j, (p_, gr) in enumerate(zip(self.W + self.b, gW + gb)):
            self.m[j] = 0.9 * self.m[j] + 0.1 * gr
            self.v[j] = 0.999 * self.v[j] + 0.001 * gr * gr
            mh = self.m[j] / (1 - 0.9 ** self.t)
            vh = self.v[j] / (1 - 0.999 ** self.t)
            p_ -= (lr * mh / (np.sqrt(vh) + 1e-8)).astype(np.float32)


SCALE = 20.0   # embeddings are roughly ±60; folded into the first layer at export


VAL_BLOCKS = 20   # the validation stream in 20 blocks: even ones may be mined, odd ones only measured


def val_split(n: int, blocks: int = VAL_BLOCKS) -> tuple[list, list]:
    """Interleaved blocks, so both halves hold the same mix of recordings. A window never
    crosses a block edge, so nothing measured was seen in training."""
    edges = np.linspace(0, n, blocks + 1).astype(int)
    spans = [(int(a), int(b)) for a, b in zip(edges[:-1], edges[1:])]
    return spans[0::2], spans[1::2]


def train(feats: dict, acav: np.ndarray, seed: int, epochs: int, hidden: int, steps: int = 1500,
          net: MLP | None = None, val: np.ndarray | None = None, mine_spans: tuple = ()) -> MLP:
    """Minibatches mixed from each source (positives, near-miss speech, random ACAV100M
    windows, mined hard negatives), so the 699k negatives are all seen without holding
    them in memory; after each epoch every ACAV window is scored and the ones the model
    likes best join the hard negatives.

    With ``net`` it fine-tunes that model (lower learning rate, mining first). With ``val``
    and ``mine_spans`` it also mines the validation blocks it may train on: ACAV100M alone
    left 24 false accepts per 10 h on the validation audio even after the ACAV windows
    stopped scoring over 0.5, so the model needs negatives from that kind of audio too."""
    rng = np.random.default_rng(seed)
    pos = feats["pos_train"].reshape(len(feats["pos_train"]), -1).astype(np.float32) / SCALE
    near = feats["neg_tts"].reshape(len(feats["neg_tts"]), -1).astype(np.float32) / SCALE
    n_acav = len(acav)
    flat = acav.reshape(n_acav, -1)
    tuning = net is not None
    net = net or MLP([pos.shape[1], hidden, hidden, 1], rng)
    hard = np.zeros((0, pos.shape[1]), dtype=np.float32)
    hard_idx = np.zeros(0, dtype=np.int64)
    vhard = np.zeros((0, pos.shape[1]), dtype=np.float32)
    vhard_idx = np.zeros(0, dtype=np.int64)
    mix = {"pos": 256, "near": 128, "acav": 512, "hard": 128, "vhard": 128}

    def mine() -> np.ndarray:
        nonlocal hard, hard_idx, vhard, vhard_idx
        # score every ACAV window and add the worst offenders to the hard set. The set
        # accumulates (newest kept, at most 40k): replacing it each epoch let the model forget
        # last epoch's offenders, and the count over 0.5 swung 8 → 245 → 21 → 273.
        zs = np.concatenate([net.logits(np.asarray(flat[i:i + 20_000], dtype=np.float32) / SCALE)
                             for i in range(0, n_acav, 20_000)])
        top = np.argsort(zs)[-20_000:]
        top = top[zs[top] > -3.0]
        hard_idx = np.concatenate([hard_idx[~np.isin(hard_idx, top)], top])[-40_000:]
        hard = np.asarray(flat[np.sort(hard_idx)], dtype=np.float32) / SCALE if len(hard_idx) else hard
        if val is not None and mine_spans:
            starts, vz = [], []
            for a, b in mine_spans:
                z = np.log(np.clip(score_stream(net, val[a:b]), 1e-12, 1 - 1e-7))
                starts.append(np.arange(a, a + len(z))); vz.append(z)
            starts, vz = np.concatenate(starts), np.concatenate(vz)
            o = np.argsort(vz)[-20_000:]
            top = starts[o[vz[o] > np.log(0.05)]]
            vhard_idx = np.concatenate([vhard_idx[~np.isin(vhard_idx, top)], top])[-40_000:]
            if len(vhard_idx):
                idx = np.sort(vhard_idx)
                vhard = (np.asarray(val[idx[:, None] + np.arange(EMB_WINDOW)], dtype=np.float32)
                         .reshape(len(idx), -1) / SCALE)
        return zs

    if tuning:
        mine()
    for ep in range(epochs):
        if tuning:
            lr = 3e-4 if ep < epochs * 0.5 else 1e-4
        else:
            lr = 1e-3 if ep < epochs * 0.6 else (3e-4 if ep < epochs * 0.85 else 1e-4)
        for _ in range(steps):
            parts, ys, ws = [], [], []
            parts.append(pos[rng.integers(len(pos), size=mix["pos"])]); ys.append(1); ws.append(1.0)
            parts.append(near[rng.integers(len(near), size=mix["near"])]); ys.append(0); ws.append(2.0)
            ai = np.sort(rng.integers(n_acav, size=mix["acav"]))
            parts.append(np.asarray(flat[ai], dtype=np.float32) / SCALE); ys.append(0); ws.append(1.0)
            if len(hard):
                parts.append(hard[rng.integers(len(hard), size=mix["hard"])]); ys.append(0); ws.append(2.0)
            if len(vhard):
                parts.append(vhard[rng.integers(len(vhard), size=mix["vhard"])]); ys.append(0); ws.append(2.0)
            X = np.concatenate(parts)
            y = np.concatenate([np.full(len(p_), v, np.float32) for p_, v in zip(parts, ys)])
            w = np.concatenate([np.full(len(p_), v, np.float32) for p_, v in zip(parts, ws)])
            net.step(X, y, w, lr=lr, rng=rng)
        zs = mine()
        tp = (net.logits(pos) > 0).mean()
        tn = (net.logits(near) < 0).mean()
        print(f"epoch {ep + 1}/{epochs}: positives found {tp:.3f}, near-misses rejected {tn:.3f}, "
              f"ACAV windows over 0.5: {(zs > 0).sum()}, hard negatives {len(hard)} + {len(vhard)} validation",
              flush=True)
    return net


# ── 4. measure + 5. export ───────────────────────────────────────────────────

def score_stream(net: MLP, emb: np.ndarray, block: int = 50_000) -> np.ndarray:
    """Probabilities for every 16-frame window of a continuous embedding stream, in blocks
    (the 10.7-hour validation set as one array of windows would need ~3 GB)."""
    out = []
    for i in range(0, len(emb) - EMB_WINDOW + 1, block):
        seg = np.asarray(emb[i: i + block + EMB_WINDOW - 1], dtype=np.float32)
        w = windows_of(seg).reshape(-1, EMB_WINDOW * 96) / SCALE
        out.append(1 / (1 + np.exp(-np.clip(net.logits(w), -40, 40))))
    return np.concatenate(out)


def to_head(net: MLP, threshold: float, phrase: str, meta: dict) -> WakeHead:
    layers = [(W.copy(), b.copy()) for W, b in zip(net.W, net.b)]
    layers[0] = (layers[0][0] / SCALE, layers[0][1])
    return WakeHead(layers, threshold, phrase, meta)


def write_golden(head: WakeHead, feats: dict, out: Path) -> None:
    """A few real feature windows and the Python scores, for the Android head's test."""
    pick = [0, len(feats["pos_test"]) // 2, len(feats["pos_test"]) - 1]
    wins = np.stack([feats["pos_test"][i] for i in pick] + [feats["neg_tts"][0]]).astype(np.float32).round(4)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"phrase": head.phrase, "windows": [w.reshape(-1).tolist() for w in wins],
                               "scores": [float(x) for x in head.scores(wins)]}), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phrase", default="")
    ap.add_argument("--work", default=str(ROOT / ".wakeword"))
    ap.add_argument("--copies", type=int, default=4, help="augmented copies per training clip")
    ap.add_argument("--epochs", type=int, default=16)
    ap.add_argument("--hidden", type=int, default=96)
    ap.add_argument("--target-fa", type=float, default=0.5, help="false accepts per 10 hours to aim for")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--golden-only", action="store_true", help="just rewrite the Android test's golden scores")
    ap.add_argument("--finetune", type=int, default=0, metavar="EPOCHS",
                    help="fine-tune the shipped model, also mining the even validation blocks; "
                         "false accepts are then measured on the odd blocks only")
    args = ap.parse_args()
    if not args.phrase:
        from namma_agent.config import assistant_name
        args.phrase = phrase_for(assistant_name())
    work = Path(args.work) / slug(args.phrase)
    data = Path(args.work) / "data"
    work.mkdir(parents=True, exist_ok=True)
    print(f'Phrase: "{args.phrase}" → {work}')

    meta_p = work / "speakers.json"
    if not meta_p.exists():
        meta = make_voices(args.phrase, work, random.Random(args.seed))
        meta_p.write_text(json.dumps(meta, indent=1), encoding="utf-8")
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    models = FeatureModels()
    feats = features(work, models, meta, args.copies, args.seed)
    print({k: v.shape for k, v in feats.items()})
    golden = ROOT / "mobile" / "android" / "app" / "src" / "test" / "resources" / "wake_golden.json"
    if args.golden_only:
        write_golden(WakeHead.load(ROOT / "namma_agent" / "assets" / "wakeword" / f"{slug(args.phrase)}.json"), feats, golden)
        print("wrote", golden.relative_to(ROOT))
        return

    acav_p = data / "acav_slice.npy"
    with open(acav_p, "rb") as f:
        np.lib.format.read_magic(f)
        np.lib.format.read_array_header_1_0(f)
        off = f.tell()
    rows = (acav_p.stat().st_size - off) // (16 * 96 * 2)
    acav = np.memmap(acav_p, dtype=np.float16, mode="r", offset=off, shape=(rows, 16, 96))
    print(f"negatives: {rows} ACAV100M windows ({rows * 1.28 / 3600:.0f} h of windows, overlapping)")

    val = np.load(data / "validation_set_features.npy", mmap_mode="r")
    if args.finetune:
        mine_spans, eval_spans = val_split(len(val))
        shipped = WakeHead.load(ROOT / "namma_agent" / "assets" / "wakeword" / f"{slug(args.phrase)}.json")
        net = MLP([EMB_WINDOW * 96, args.hidden, args.hidden, 1], np.random.default_rng(args.seed))
        net.W = [W.copy() for W, _ in shipped.weights]
        net.W[0] = net.W[0] * SCALE
        net.b = [b.copy() for _, b in shipped.weights]
        before = sum(false_accepts(score_stream(net, val[a:b]), shipped.threshold) for a, b in eval_spans)
        hours = sum(b - a for a, b in eval_spans) * 0.08 / 3600
        print(f"before: {before / hours * 10:.2f} false accepts / 10 h at {shipped.threshold} "
              f"on the {hours:.1f} h of measuring blocks")
        net = train(feats, acav, args.seed, args.finetune, args.hidden, net=net, val=val, mine_spans=mine_spans)
    else:
        eval_spans = [(0, len(val))]
        net = train(feats, acav, args.seed, args.epochs, args.hidden)
    hours = sum(b - a for a, b in eval_spans) * 0.08 / 3600
    # scored per block: a window never spans two blocks, and false_accepts runs per block
    vzs = [score_stream(net, val[a:b]) for a, b in eval_spans]
    pos_te = feats["pos_test"].reshape(len(feats["pos_test"]), -1).astype(np.float32) / SCALE
    tz = 1 / (1 + np.exp(-np.clip(net.logits(pos_te), -40, 40)))
    # per held-out clip: found if any of its windows crosses the threshold
    ids = feats["pos_test_clip"]
    clip_max = np.full(ids.max() + 1, -1.0)
    np.maximum.at(clip_max, ids, tz)
    clip_max = clip_max[np.unique(ids)]          # clips that produced no window aren't counted
    rows_out = []
    chosen = None
    for th in [0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.93, 0.95, 0.97, 0.98, 0.99, 0.995, 0.998, 0.999]:
        fa = sum(false_accepts(z, th) for z in vzs) / hours * 10
        fr = float((clip_max < th).mean())
        rows_out.append((th, fa, fr))
        print(f"threshold {th:.3f}: {fa:.2f} false accepts / 10 h, {fr * 100:.1f} % false rejects (held-out voices, noisy)")
        if chosen is None and fa <= args.target_fa:
            chosen = (th, fa, fr)
    if chosen is None:
        chosen = rows_out[-1]
    th, fa, fr = chosen
    meta_out = {"trained": time.strftime("%Y-%m-%d"), "false_accepts_per_10h": round(fa, 2),
                "false_reject_rate": round(fr, 3), "validation_hours": round(hours, 1),
                "validation_blocks": "odd half (even half mined)" if args.finetune else "all",
                "held_out_clips": int(len(clip_max)), "train_windows": int(len(feats["pos_train"])),
                "negative_windows": int(rows), "features": "openWakeWord v0.5.1 melspectrogram + embedding_model"}
    head = to_head(net, th, args.phrase, meta_out)
    for out in [ROOT / "namma_agent" / "assets" / "wakeword" / f"{slug(args.phrase)}.json",
                ROOT / "mobile" / "android" / "app" / "src" / "main" / "assets" / "wakeword" / f"{slug(args.phrase)}.json"]:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(head.to_json(), separators=(",", ":")), encoding="utf-8")
        print("wrote", out.relative_to(ROOT))
    write_golden(head, feats, golden)
    (work / "report.json").write_text(json.dumps({"chosen": chosen, "table": rows_out, **meta_out}, indent=1))
    print(f"chosen threshold {th}: {fa:.2f} false accepts per 10 h, {fr * 100:.1f} % false rejects")


if __name__ == "__main__":
    main()
