"""Show or set the stored input shape of a TFLite model (Phase 22.2).

openWakeWord's melspectrogram.tflite stores its input as [1, 1] with a free signature
[-1, -1]. Google Play services' TFLite (InterpreterApi.create) prepares the model at that
shape before the app can resize it, and the first CONV_2D can't run on one sample
("Node number 3 (CONV_2D) failed to prepare"). Storing the shape the wake word feeds it,
[1, 1760] (one 80 ms chunk + the mel model's context), fixes that; the signature stays free.

    python scripts/wakeword_tflite_shape.py mobile/android/app/src/main/assets/wakeword/melspectrogram.tflite
    python scripts/wakeword_tflite_shape.py <model> --set 1 1760      # rewrites the file in place
"""
from __future__ import annotations

import argparse
import struct
from pathlib import Path

import flatbuffers
from flatbuffers.table import Table


def _vec(t: Table, slot: int) -> tuple[int, int]:
    o = t.Offset(4 + 2 * slot)
    return (t.Vector(o), t.VectorLen(o)) if o else (0, 0)


def _child(t: Table, slot: int, i: int) -> Table:
    start, _ = _vec(t, slot)
    return Table(t.Bytes, t.Indirect(start + 4 * i))


def input_shapes(buf: bytes | bytearray) -> list[tuple[int, list[int], list[int] | None]]:
    """[(byte offset of the shape vector, shape, shape_signature)] for subgraph 0's inputs.
    Schema slots: Model.subgraphs=2; SubGraph.tensors=0, inputs=1; Tensor.shape=0, shape_signature=7."""
    model = Table(buf, flatbuffers.encode.Get(flatbuffers.packer.uoffset, buf, 0))
    sg = _child(model, 2, 0)
    start, n = _vec(sg, 1)
    out = []
    for k in range(n):
        tensor = _child(sg, 0, struct.unpack_from("<i", buf, start + 4 * k)[0])
        s, ns = _vec(tensor, 0)
        g, ng = _vec(tensor, 7)
        out.append((s, list(struct.unpack_from(f"<{ns}i", buf, s)),
                    list(struct.unpack_from(f"<{ng}i", buf, g)) if g else None))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--set", nargs="+", type=int, help="new shape (same rank as the stored one)")
    a = ap.parse_args()
    p = Path(a.model)
    buf = bytearray(p.read_bytes())
    off, shape, sig = input_shapes(buf)[0]
    print(f"input shape {shape}, signature {sig}")
    if a.set:
        if len(a.set) != len(shape):
            raise SystemExit(f"rank {len(shape)} stored; give {len(shape)} numbers")
        if sig and any(s != -1 and s != v for s, v in zip(sig, a.set)):
            raise SystemExit(f"{a.set} doesn't fit the signature {sig}")
        struct.pack_into(f"<{len(a.set)}i", buf, off, *a.set)
        p.write_bytes(bytes(buf))
        print(f"stored shape set to {a.set}")


if __name__ == "__main__":
    main()
