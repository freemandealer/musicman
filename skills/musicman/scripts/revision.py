"""Verify selected passages in an exported lossless file against a trusted render."""
import argparse
from contextlib import ExitStack
import json
import math
from pathlib import Path

import numpy as np
import soundfile as sf


def bounds(start, seconds, rate, frames):
    if not (math.isfinite(start) and math.isfinite(seconds) and start >= 0 and seconds > 0):
        raise ValueError("Each window needs a non-negative start and positive duration in seconds")
    if start + seconds > (frames + 0.5) / rate:
        raise ValueError("Window goes past the end of the export")
    first = round(start * rate)
    end = round((start + seconds) * rate)
    if not first < end <= frames:
        raise ValueError("Window must include at least one complete sample frame")
    return first, end


def inspect(files, first, end, tolerance, control):
    rate = files[0].samplerate
    for f in files:
        f.seek(first)
    peak = level = energy = error = 0.0
    vs_previous = export_vs_previous = 0.0
    worst = channel = None
    for i in range(first, end, 65536):
        n = min(end - i, 65536)
        data = [f.read(n, always_2d=True) for f in files]
        if any(len(x) != n or not np.isfinite(x).all() for x in data):
            raise ValueError(f"Short read or non-finite samples near frame {i}")
        expected, actual = data[:2]
        delta = abs(actual - expected)
        pos = np.unravel_index(delta.argmax(), delta.shape)
        if delta[pos] > peak:
            peak, worst, channel = float(delta[pos]), int(i + pos[0]), int(pos[1] + 1)
        level = max(level, float(abs(expected).max()))
        energy += float((expected ** 2).sum())
        error += float((delta ** 2).sum())
        if len(files) == 3:
            vs_previous = max(vs_previous, float(abs(expected - data[2]).max()))
            export_vs_previous = max(export_vs_previous, float(abs(actual - data[2]).max()))
    status = "match"
    if peak > tolerance:
        status = "stale" if len(files) == 3 and export_vs_previous <= tolerance else "mismatch"
    elif control and max(vs_previous, export_vs_previous) > tolerance:
        status = "control_changed"
    elif not control and len(files) == 3 and min(vs_previous, export_vs_previous) <= tolerance:
        status = "edit_unproven"
    elif level <= tolerance and (len(files) == 2 or vs_previous <= tolerance):
        status = "quiet_unproven"
    row = dict(start_frame=first, end_frame_exclusive=end, role="control" if control else "check",
               status=status, peak_error=peak, worst_channel=channel, worst_frame=worst,
               worst_seconds=None if worst is None else round(worst / rate, 8),
               relative_rms_db=round(10 * math.log10(error / energy), 3) if error and energy else None)
    if len(files) == 3:
        row.update(reference_vs_previous=vs_previous, export_vs_previous=export_vs_previous)
    return row


def check(reference, delivery, windows, previous=None, controls=(), tolerance=2e-6):
    if not windows or not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Choose at least one window and a finite non-negative peak tolerance")
    if controls and previous is None:
        raise ValueError("Unchanged controls require --previous")
    paths = [Path(reference), Path(delivery)]
    if previous is not None:
        paths.append(Path(previous))
    if any(p.samefile(q) for i, p in enumerate(paths) for q in paths[:i]):
        raise ValueError("Choose independent reference, delivery and previous files")
    with ExitStack() as stack:
        files = [stack.enter_context(sf.SoundFile(p)) for p in paths]
        rate, frames = files[0].samplerate, len(files[0])
        if any((len(f), f.samplerate, f.channels) != (frames, rate, files[0].channels)
               for f in files):
            raise ValueError("Need identical frame count, sample rate and channel count")
        if any(f.subtype not in {"PCM_U8", "PCM_S8", "PCM_16", "PCM_24", "PCM_32",
                                 "FLOAT", "DOUBLE"} for f in files):
            raise ValueError("Use aligned lossless PCM or float files, no perceptual coding")
        rows, seen = [], set()
        for control, group in [(False, windows), (True, controls)]:
            for start, seconds in group:
                span = bounds(start, seconds, rate, frames)
                if span in seen:
                    raise ValueError("Duplicate window. Check the location of each occurrence")
                seen.add(span)
                rows.append(inspect(files, *span, tolerance, control))
        return dict(passed=all(r["status"] == "match" for r in rows), rate=rate,
                    frames=frames, tolerance=tolerance, windows=rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("reference", help="Trusted current lossless render")
    p.add_argument("delivery", help="Reopened exported file from the delivery directory")
    p.add_argument("--previous", help="Prior aligned version. Require each checked edit to be distinct")
    for name in ("window", "control"):
        p.add_argument("--" + name, type=float, nargs=2, action="append", dest=name + "s",
                       required=name == "window", default=[], metavar=("START_S", "LENGTH_S"),
                       help="Repeat for each passage. Controls should remain unchanged")
    p.add_argument("--tolerance", type=float, default=2e-6,
                   help="Absolute sample error allowed, full scale = 1. Choose for the export format")
    try:
        report = check(**vars(p.parse_args()))
        print(json.dumps(report, indent=2, allow_nan=False))
    except (ValueError, OSError, RuntimeError) as exc:
        p.error(str(exc))
    raise SystemExit(0 if report["passed"] else 1)
