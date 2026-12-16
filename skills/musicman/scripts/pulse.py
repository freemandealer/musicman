"""Predict/check a run of onsets in seconds across quarter-note tempo changes."""
import argparse
import json
import math
from fractions import Fraction


def grid(bpm, origin, start, denominator, count, changes=(), observed=None, step=None):
    """Beat zero is the first grid point. Use a fractional quarter-note step for tuplets."""
    changes = [(0, float(bpm)), *[(float(b), float(t)) for b, t in changes]]
    if any(not math.isfinite(b) or not math.isfinite(t) or t <= 0 for b, t in changes):
        raise ValueError("All tempo points need finite times and positive BPM")
    if any(l[0] >= r[0] for l, r in zip(changes, changes[1:])):
        raise ValueError("Changes must be strictly increasing after beat 0")
    if not (math.isfinite(origin) and math.isfinite(start)) or start < 0:
        raise ValueError("Use a finite origin and a non-negative start in quarter notes")
    if denominator <= 0 or count < 1:
        raise ValueError("Denominator and count must be positive")
    delta = Fraction(step) if step else Fraction(4, denominator)
    if delta <= 0:
        raise ValueError("Step must be positive")
    if observed is not None:
        if len(observed) != count or not all(math.isfinite(t) for t in observed):
            raise ValueError("Give one finite observed time per expected onset")
        if any(a >= b for a, b in zip(observed, observed[1:])):
            raise ValueError("Observed onsets must be strictly increasing")

    def seconds(q):
        t = origin
        for i, (point, rate) in enumerate(changes):
            if q <= point:
                break
            limit = min(q, changes[i+1][0]) if i+1 < len(changes) else q
            t += (limit-point) * 60 / rate
        return t

    result = []
    for i in range(count):
        beat = start + float(delta * i)
        t, end = seconds(beat), seconds(beat + float(delta))
        row = dict(quarter=round(beat, 7), seconds=round(t, 7), step_s=round(end - t, 7))
        if observed is not None:
            row["late_ms"] = round((observed[i]-t)*1000, 3)
        result.append(row)
    return dict(events=result, following_seconds=round(end, 7))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bpm", type=float, required=True, help="Quarter notes per minute")
    p.add_argument("--origin", type=float, default=0, help="Initial grid point in seconds")
    p.add_argument("--start", type=float, default=0, help="Quarter notes since origin, zero-based")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--denominator", type=int, default=8, help="8 = eighth notes")
    group.add_argument("--step", help="Spacing in quarter notes, e.g. 1/3 for eighth-note triplets")
    p.add_argument("--count", type=int, required=True)
    p.add_argument("--change", nargs=2, type=float, metavar=("QUARTER", "BPM"),
                   default=[], action="append", dest="changes")
    p.add_argument("--observed", nargs="+", type=float, help="Measured seconds, positive late_ms means late")
    try:
        print(json.dumps(grid(**vars(p.parse_args())), indent=2, allow_nan=False))
    except (ValueError, ZeroDivisionError, OverflowError) as e:
        p.error(str(e))
