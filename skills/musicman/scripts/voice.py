"""Find candidate notes or time-map a dry monophonic recording with Praat."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import tempfile

import numpy as np
import parselmouth as pm
from parselmouth.praat import call
import soundfile as sf


def read_voice(source, floor, ceiling, channel=None):
    data, rate = sf.read(source, always_2d=True)
    if not 0 < floor < ceiling < rate / 2:
        raise ValueError("Need 0 < pitch floor < pitch ceiling < Nyquist")
    if channel is not None:
        if not 1 <= channel <= data.shape[1]:
            raise ValueError("Invalid channel, numbering begins at 1")
        data = data[:, channel - 1]
    else:
        if not np.allclose(data, data[:, :1], atol=2e-6, rtol=0):
            raise ValueError("Supply mono, dual mono, or choose one isolated --channel")
        data = data[:, 0]
    if len(data) / rate < 4 / floor or not np.all(np.isfinite(data)):
        raise ValueError("Recording too short or contains non-finite samples")
    return pm.Sound(data, rate), rate


def name(n):
    pitches = "C C# D D# E F F# G G# A A# B".split()
    return pitches[n % 12] + str(n // 12 - 1)


def notes(source, floor=70, ceiling=900, minimum=0.1, shift=(), channel=None):
    """Report stable stretches, not an inferred score or guaranteed range."""
    sound, _ = read_voice(source, floor, ceiling, channel)
    if not math.isfinite(minimum) or minimum < 0.005:
        raise ValueError("Minimum duration must be at least one pitch frame (0.005)")
    dt = 0.005
    pitch = sound.to_pitch_ac(time_step=dt, pitch_floor=floor, pitch_ceiling=ceiling,
                              silence_threshold=0.03, voicing_threshold=0.5)
    hz = pitch.selected_array["frequency"]
    midi = 69 + 12 * np.log2(np.maximum(0.01, hz) / 440)
    # A 35 ms median rejects isolated octave flips. Leave unvoiced frames out.
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(midi, 3, mode="edge"), 7)
    centers = np.rint(np.median(windows, axis=1)).astype(int)
    centers[hz == 0] = -999
    edges = np.r_[0, 1 + np.flatnonzero(np.diff(centers)), len(centers)]
    times = pitch.xs()
    runs = []
    for a, b in zip(edges, edges[1:]):
        n = int(centers[a])
        if n == -999 or (b - a) * dt + 1e-9 < minimum:
            continue
        runs.append(dict(note=name(n), midi=n, start=round(times[a] - dt / 2, 4),
                         end=round(times[b - 1] + dt / 2, 4),
                         median_cents=round(100 * (np.median(midi[a:b]) - n), 1)))
    if not runs:
        raise ValueError("No stable pitched stretches. Check isolation, register and duration.")
    low, high = min(r["midi"] for r in runs), max(r["midi"] for r in runs)
    ranges = [dict(semitones=s, low=name(low+s), high=name(high+s)) for s in shift]
    return dict(low=name(low), high=name(high), transpositions=ranges, candidates=runs)


def read_map(path, duration, rate):
    with open(path, encoding="utf-8-sig", newline="") as f:
        table = csv.DictReader(f)
        if table.fieldnames not in (["source_s", "target_s"], ["source_s", "target_s", "shift_st"]):
            raise ValueError("CSV header must be source_s,target_s or source_s,target_s,shift_st")
        rows = []
        for row in table:
            if None in row or None in row.values():
                raise ValueError("Wrong number of columns in the anchor CSV")
            rows.append([float(row[key]) for key in table.fieldnames] +
                        ([0.0] if len(row) == 2 else []))
    if len(rows) < 2 or not np.isfinite(rows).all():
        raise ValueError("Need at least two finite anchors")
    source, target, shift = np.array(rows).T
    if source[0] != 0 or target[0] != 0 or abs(source[-1] - duration) > 1 / rate:
        raise ValueError(f"Map from 0,0 to the source end ({duration:.9f} s, within one sample)")
    source[-1] = duration
    if np.any(np.diff(source) <= 0) or np.any(np.diff(target) <= 0):
        raise ValueError("Both time axes must increase strictly")
    return source, target, shift


def align(source, anchors, output, floor=70, ceiling=900, channel=None):
    dst = Path(output)
    if dst.exists() or dst.suffix.lower() != ".wav":
        raise ValueError("Choose a new .wav output")
    sound, rate = read_voice(source, floor, ceiling, channel)
    duration = sound.duration
    t, dest, shift = read_map(anchors, duration, rate)
    ratios = np.diff(dest) / np.diff(t)
    if ratios.min() < 0.25 or ratios.max() > 4 or np.max(np.abs(shift)) > 24:
        raise ValueError("This PSOLA helper supports 0.25x to 4x duration and +/-24 semitones")
    m = call(sound, "To Manipulation", 0.005, floor, ceiling)
    if np.any(shift):
        pt = call(m, "Extract pitch tier")
        changed = call("Create PitchTier", "tuned", 0.0, duration)
        count = call(pt, "Get number of points")
        if not count:
            raise ValueError("No tracked pitch to shift")
        for k in range(1, count + 1):
            at = call(pt, "Get time from index", k)
            hz = call(pt, "Get value at index", k)
            call(changed, "Add point", at, hz * 2 ** (np.interp(at, t, shift) / 12))
        call([changed, m], "Replace pitch tier")
    curve = call("Create DurationTier", "timing", 0.0, duration)
    call(curve, "Add point", 0.0, ratios[0])
    # A symmetric ramp preserves integrated duration over the transition.
    errors = [0.0]
    for j in range(1, len(t) - 1):
        w = min(0.045, 0.42 * (t[j] - t[j-1]), 0.42 * (t[j+1] - t[j]))
        call(curve, "Add point", t[j] - w, ratios[j-1])
        call(curve, "Add point", t[j] + w, ratios[j])
        errors.append(abs(ratios[j] - ratios[j-1]) * w / 4)
    call(curve, "Add point", duration, ratios[-1])
    call([curve, m], "Replace duration tier")
    y = call(m, "Get resynthesis (overlap-add)").values[0]
    length = round(dest[-1] * rate)
    if abs(len(y) - length) > max(2, 0.005 * rate) or not np.isfinite(y).all():
        raise ValueError("Unexpected resynthesis length or non-finite audio")
    y = np.pad(y[:length], (0, max(0, length - len(y))))
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dst.parent) as temp:
        result = Path(temp) / "aligned.wav"
        sf.write(result, y, rate, subtype="FLOAT")
        os.link(result, dst)
    return dict(frames=length, rate=rate, peak=float(np.max(abs(y))),
                duration_factors=[float(min(ratios)), float(max(ratios))],
                max_curve_offset_ms=round(1000 * max(errors), 3))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="action", required=True)
    for mode in ("range", "align"):
        sub = subs.add_parser(mode)
        sub.add_argument("source")
        sub.add_argument("--floor", type=float, default=70, help="Pitch floor in Hz")
        sub.add_argument("--ceiling", type=float, default=900, help="Pitch ceiling in Hz")
        sub.add_argument("--channel", type=int, help="One-based channel number for isolated mono")
        if mode == "range":
            sub.add_argument("--minimum", type=float, default=0.1, help="Min. stable seconds")
            sub.add_argument("--shift", type=int, nargs="+", default=[], help="Trial semitone offsets")
        else:
            sub.add_argument("anchors", help="CSV source_s,target_s[,shift_st] incl. endpoints")
            sub.add_argument("output")
    args = vars(p.parse_args())
    try:
        fn = notes if args.pop("action") == "range" else align
        print(json.dumps(fn(**args), indent=2, allow_nan=False))
    except (OSError, RuntimeError, ValueError, csv.Error) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
