"""Phase 22: the "Hey <assistant name>" wake word — features, classifier, streaming detector.

The audio features are openWakeWord's (Apache-2.0, `THIRD_PARTY_NOTICES.md`): a
melspectrogram model and a speech-embedding model, both frozen, shipped as ONNX in
``namma_agent/assets/wakeword/`` (TFLite on Android). 16 kHz mono int16 audio →
32-band mel frames every 10 ms → one 96-number embedding every 80 ms (8 mel frames)
from the last 76 mel frames. The wake-word classifier looks at the last 16 embeddings
(1.28 s).

The classifier is ours: a small dense network trained by ``scripts/train_wakeword.py``
for the phrase that follows ``assistant.name``, saved as JSON (weights + threshold), so
the desktop runs it in numpy and the Android app in plain Kotlin — no ML runtime for it.

Privacy: audio lives only in fixed-size numpy buffers in RAM (about 2 s of samples, the
mel and embedding windows). Nothing here writes audio or features to disk.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

SAMPLE_RATE = 16000
CHUNK = 1280                 # 80 ms: one embedding per chunk
MEL_WINDOW = 76              # mel frames per embedding
MEL_STEP = 8                 # mel frames per chunk
EMB_WINDOW = 16              # embeddings the classifier sees (1.28 s)
EMB_DIM = 96

ASSETS = Path(__file__).resolve().parent.parent / "assets" / "wakeword"


def phrase_for(name: str) -> str:
    """The wake phrase for an assistant name: "Hey Namma Agent"."""
    clean = re.sub(r"\s+", " ", re.sub(r"[^\w\s'-]", " ", name or "")).strip()
    return f"Hey {clean}" if clean else "Hey Namma"


def slug(phrase: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", phrase.lower()).strip("_") or "wake"


class FeatureModels:
    """The two frozen ONNX models. Raises a clear error when onnxruntime is missing."""

    def __init__(self, models_dir: Path = ASSETS):
        try:
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover - depends on the install
            raise RuntimeError("The wake word needs onnxruntime: pip install onnxruntime") from exc
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        prov = ["CPUExecutionProvider"]
        self.mel = ort.InferenceSession(str(Path(models_dir) / "melspectrogram.onnx"), opts, providers=prov)
        self.emb = ort.InferenceSession(str(Path(models_dir) / "embedding_model.onnx"), opts, providers=prov)

    def melspec(self, audio: np.ndarray) -> np.ndarray:
        """int16 samples → (frames, 32) mel frames, scaled the way openWakeWord scales them."""
        x = np.asarray(audio, dtype=np.float32)[None, :]
        out = self.mel.run(None, {"input": x})[0]
        return np.squeeze(out).reshape(-1, 32) / 10.0 + 2.0

    def embed(self, windows: np.ndarray) -> np.ndarray:
        """(n, 76, 32) mel windows → (n, 96) embeddings."""
        if len(windows) == 0:
            return np.zeros((0, EMB_DIM), dtype=np.float32)
        out = self.emb.run(None, {"input_1": windows[..., None].astype(np.float32)})[0]
        return out.reshape(len(windows), EMB_DIM)

    def clip_embeddings(self, audio: np.ndarray) -> np.ndarray:
        """A whole clip → (n, 96): one embedding every 80 ms, as the stream would give."""
        mel = self.melspec(audio)
        # Start at mel frame 1: the stream's windows end on frame 8k-4 for 1280-sample chunk k
        # (the mel model gives (n-640)/160+1 frames), so this lines training up with it exactly.
        starts = range(1, mel.shape[0] - MEL_WINDOW + 1, MEL_STEP)
        return self.embed(np.stack([mel[i:i + MEL_WINDOW] for i in starts]) if len(starts) else np.zeros((0, MEL_WINDOW, 32)))


@dataclass
class WakeHead:
    """Dense layers on the flattened 16×96 window: ReLU between, sigmoid at the end."""
    weights: list            # [(W (in, out), b (out,)), ...]
    threshold: float
    phrase: str
    meta: dict

    @staticmethod
    def load(path: Path) -> "WakeHead":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        layers = [(np.asarray(layer["W"], dtype=np.float32), np.asarray(layer["b"], dtype=np.float32))
                  for layer in d["layers"]]
        return WakeHead(layers, float(d["threshold"]), str(d.get("phrase", "")), dict(d.get("meta") or {}))

    def to_json(self) -> dict:
        return {"phrase": self.phrase, "threshold": self.threshold, "input": [EMB_WINDOW, EMB_DIM],
                "activation": "relu", "output": "sigmoid", "meta": self.meta,
                "layers": [{"W": np.round(W, 6).tolist(), "b": np.round(b, 6).tolist()} for W, b in self.weights]}

    def scores(self, windows: np.ndarray) -> np.ndarray:
        """(n, 16, 96) → (n,) probabilities."""
        h = np.asarray(windows, dtype=np.float32).reshape(len(windows), -1)
        for i, (W, b) in enumerate(self.weights):
            h = h @ W + b
            if i < len(self.weights) - 1:
                h = np.maximum(h, 0.0)
        return 1.0 / (1.0 + np.exp(-np.clip(h[:, 0], -40, 40)))


def windows_of(emb: np.ndarray) -> np.ndarray:
    """(n, 96) embeddings → (n-15, 16, 96) sliding windows (a view, no copy)."""
    if len(emb) < EMB_WINDOW:
        return np.zeros((0, EMB_WINDOW, EMB_DIM), dtype=np.float32)
    from numpy.lib.stride_tricks import sliding_window_view
    return np.moveaxis(sliding_window_view(emb, EMB_WINDOW, axis=0), -1, 1)


class StreamingDetector:
    """Feed 16 kHz int16 audio; get a score every 80 ms and a hit when it crosses the
    threshold. All state is fixed-size numpy arrays in RAM."""

    #: Raw samples kept: enough for the mel model's context on each new chunk.
    RAW_KEEP = CHUNK + 480

    def __init__(self, head: WakeHead, models: Optional[FeatureModels] = None, refractory_s: float = 2.0,
                 patience: int = 1):
        self.head = head
        self.models = models or FeatureModels()
        self.patience = max(1, patience)
        self.refractory = int(round(refractory_s * SAMPLE_RATE / CHUNK))
        self.reset()

    def reset(self) -> None:
        self._raw = np.zeros(self.RAW_KEEP, dtype=np.int16)
        self._pending = np.zeros(0, dtype=np.int16)
        self._mel = np.ones((MEL_WINDOW, 32), dtype=np.float32)
        self._emb = np.zeros((EMB_WINDOW, EMB_DIM), dtype=np.float32)
        self._filled = 0
        self._above = 0
        self._cool = 0
        self.last_score = 0.0

    def buffers(self) -> list:
        """Everything that holds audio or features (tests check none of it reaches disk)."""
        return [self._raw, self._pending, self._mel, self._emb]

    def feed(self, samples: np.ndarray) -> bool:
        """Returns True once per detection."""
        samples = np.asarray(samples, dtype=np.int16).reshape(-1)
        buf = np.concatenate([self._pending, samples])
        hit = False
        while len(buf) >= CHUNK:
            chunk, buf = buf[:CHUNK], buf[CHUNK:]
            hit = self._step(chunk) or hit
        self._pending = buf.copy()
        return hit

    def _step(self, chunk: np.ndarray) -> bool:
        self._raw = np.concatenate([self._raw[CHUNK:], chunk])
        mel = self.models.melspec(self._raw)[-MEL_STEP:]
        self._mel = np.concatenate([self._mel[MEL_STEP:], mel])
        emb = self.models.embed(self._mel[None])[0]
        self._emb = np.concatenate([self._emb[1:], emb[None]])
        self._filled = min(self._filled + 1, EMB_WINDOW)
        if self._cool:
            self._cool -= 1
            self.last_score = 0.0
            return False
        if self._filled < EMB_WINDOW:
            return False
        self.last_score = float(self.head.scores(self._emb[None])[0])
        self._above = self._above + 1 if self.last_score >= self.head.threshold else 0
        if self._above >= self.patience:
            self._above = 0
            self._cool = self.refractory
            return True
        return False


def false_accepts(scores: np.ndarray, threshold: float, refractory: int = 25) -> int:
    """Count separate triggers in a continuous score stream (one per refractory window)."""
    n, i = 0, 0
    above = np.flatnonzero(scores >= threshold)
    last = -10 ** 9
    for i in above:
        if i - last >= refractory:
            n += 1
            last = i
    return n


def model_path(phrase: str, root: Path = ASSETS) -> Path:
    return Path(root) / f"{slug(phrase)}.json"


def load_head(phrase: str, root: Path = ASSETS) -> Optional[WakeHead]:
    p = model_path(phrase, root)
    return WakeHead.load(p) if p.is_file() else None
