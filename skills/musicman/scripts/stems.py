"""Check whether sample-aligned stems sum to a reference bus before mastering."""
import argparse
from contextlib import ExitStack
import json
import math
from pathlib import Path

import numpy as np
import soundfile as sf


def db(value):
    return round(20 * math.log10(value), 3) if value else None


def check(bus, stems, tolerance=2e-6):
    if not stems or not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Need at least one stem and a finite non-negative absolute tolerance")
    paths = [Path(p) for p in (bus, *stems)]
    if any(path.samefile(other) for i, path in enumerate(paths) for other in paths[:i]):
        raise ValueError("Select each file once, and use an independent bus")
    with ExitStack() as stack:
        files = [stack.enter_context(sf.SoundFile(path)) for path in paths]
        ref = files[0]
        for i, f in enumerate(files[1:], 1):
            if (len(f), f.samplerate, f.channels) != (len(ref), ref.samplerate, ref.channels):
                raise ValueError(f"Stem {i} has a different frame count, sample rate or channel count")
        if not len(ref):
            raise ValueError("Empty reference")
        peak, energy, worst, channel = 0.0, 0.0, 0, 0
        size = 65536
        for first in range(0, len(ref), size):
            n = min(size, len(ref) - first)
            residual = np.zeros((n, ref.channels), dtype=np.float64)
            for i, f in enumerate(files):
                x = f.read(n, always_2d=True)
                if len(x) != n or not np.isfinite(x).all():
                    raise ValueError(f"Short or non-finite input {i} at block {first}")
                if i == 0:
                    residual -= x
                else:
                    residual += x
            energy += float(np.square(residual).sum())
            pos = np.unravel_index(np.argmax(abs(residual)), residual.shape)
            if abs(residual[pos]) > peak:
                peak = float(abs(residual[pos]))
                worst, channel = int(first + pos[0]), int(pos[1])
        rms = math.sqrt(energy / (len(ref) * ref.channels))
        return dict(passed=peak <= tolerance, stem_count=len(stems), rate=ref.samplerate,
                    frames=len(ref), channels=ref.channels, max_abs=peak, rms=rms,
                    peak_dbfs=db(peak), rms_dbfs=db(rms), tolerance=tolerance,
                    worst_frame=worst if peak else None,
                    worst_channel=channel+1 if peak else None,
                    worst_seconds=round(worst/ref.samplerate, 7) if peak else None)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("bus", help="Linear reference, before non-linear master processing")
    p.add_argument("stems", nargs="+")
    p.add_argument("--tolerance", type=float, default=2e-6,
                   help="Absolute peak error, full scale = 1. Adapt to bit depth and stem count")
    try:
        report = check(**vars(p.parse_args()))
        print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, RuntimeError, ValueError) as exc:
        p.error(str(exc))
    raise SystemExit(0 if report["passed"] else 1)
