"""Inspect audio or build a reversible, level-controlled comparison using FFmpeg."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile


def run(args):
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode:
        raise ValueError(proc.stderr[-900:] or f"{args[0]} failed")
    return proc


def local(path):
    src = Path(path).resolve(strict=True)
    if not src.is_file():
        raise ValueError(f"Need a regular local file: {path}")
    return str(src)


def measure(path):
    """Measure the first audio stream only. Avoid copying tags into the report."""
    source = local(path)
    fields = "stream=sample_rate,codec_name,channels,duration,bit_rate:format=duration"
    probe = json.loads(run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                            "-show_entries", fields, "-of", "json", source]).stdout)
    if not probe.get("streams"):
        raise ValueError("No audio stream")
    stream = probe["streams"][0]
    duration = stream.get("duration") or probe.get("format", {}).get("duration")
    out = run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", source,
               "-map", "0:a:0", "-af", "ebur128=peak=true:framelog=verbose",
               "-f", "null", "-"]).stderr.rsplit("Summary:", 1)[-1]

    def value(label):
        found = re.search(r"\b" + label + r":\s*(-?\d+(?:\.\d+)?|-?inf)", out)
        if not found:
            raise ValueError("Missing EBU R128 summary. Check the FFmpeg build.")
        x = float(found[1])
        return x if math.isfinite(x) else None

    return dict(seconds=float(duration) if duration else None, codec=stream.get("codec_name"),
                rate=int(stream["sample_rate"]), channels=stream["channels"],
                stream_bps=int(stream["bit_rate"]) if stream.get("bit_rate") else None,
                lufs=value("I"), lra_lu=value("LRA"), dbtp=value("Peak"))


def clip(src, target, start, seconds, rate):
    count = round(seconds * rate)
    ramp = min(0.04, seconds * 0.08)
    filters = (f"aresample={rate},aformat=channel_layouts=stereo,atrim=end_sample={count},"
               f"asetpts=PTS-STARTPTS,afade=t=in:d={ramp},afade=t=out:st={seconds-ramp}:d={ramp}")
    run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-i", local(src),
         "-map", "0:a:0", "-af", filters, "-c:a", "pcm_f32le", str(target)])
    m = measure(target)
    if m["seconds"] is None or abs(m["seconds"] - seconds) > 2 / rate:
        raise ValueError("Excerpt would run off the end. Pick an earlier start or shorter length.")
    return m


def compare(a, b, output, start_a, start_b, seconds, gap, preserve):
    dst = Path(output)
    if dst.exists() or dst.suffix.lower() not in (".wav", ".mp3"):
        raise ValueError("Choose a new .wav or .mp3 output path")
    numbers = [start_a, start_b, gap, seconds]
    if not all(math.isfinite(x) and x >= 0 for x in numbers) or seconds < 0.5:
        raise ValueError("Need non-negative times and at least half a second of audio")
    rate = 48000
    gap_n = round(gap * rate)
    seconds = round(seconds * rate) / rate
    dst.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dst.parent) as folder:
        temp = Path(folder)
        paths = [temp / "a.wav", temp / "b.wav"]
        measures = [clip(s, p, at, seconds, rate)
                    for s, p, at in zip([a, b], paths, [start_a, start_b])]
        if not preserve and any(m["lufs"] is None or m["lufs"] <= -69 for m in measures):
            raise ValueError("No measurable program in one clip. Use --preserve-level for silence.")
        gains = [0.0, 0.0] if preserve else [-18.0 - m["lufs"] for m in measures]
        headroom = min([0.0] + [-2.0 - m["dbtp"] - g for m, g in zip(measures, gains)
                                if m["dbtp"] is not None])
        gains = [round(g + headroom, 3) for g in gains]
        chain = (f"[0:a]volume={gains[0]}dB,apad=pad_len={gap_n}[a];"
                 f"[1:a]volume={gains[1]}dB[b];[a][b]concat=n=2:v=0:a=1[out]")
        codec = ["-c:a", "pcm_s24le"] if dst.suffix.lower() == ".wav" else [
            "-c:a", "libmp3lame", "-b:a", "320k"]
        product = temp / ("listening" + dst.suffix.lower())
        run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(paths[0]), "-i", str(paths[1]),
             "-filter_complex", chain, "-map", "[out]", *codec, str(product)])
        final = measure(product)
        if abs(final["seconds"] - (seconds * 2 + gap_n / rate)) > 0.08:
            raise ValueError("Unexpected output duration")
        if final["dbtp"] is not None and final["dbtp"] >= 0:
            raise ValueError("Re-encoded preview overshot 0 dBTP")
        os.link(product, dst)
    return dict(a_from=start_a, b_from=start_b, switch=seconds + gap_n / rate,
                excerpt_seconds=seconds, gains_db=gains, preserve_level=preserve, rendered=final)


def inventory(path):
    fields = ("stream=codec_type,codec_name,channels,sample_rate:stream_tags:"
              "format_tags:chapter=start_time,end_time:chapter_tags")
    return json.loads(run(["ffprobe", "-v", "error", "-show_entries", fields, "-of", "json",
                           local(path)]).stdout)


def pcm_digest(path):
    """Stream a float64 decode to a digest instead of writing a second PCM file."""
    return run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", local(path),
                "-map", "0:a:0", "-c:a", "pcm_f64le", "-f", "hash", "-hash", "sha256", "-"]).stdout.strip()


def share_copy(source, output):
    """Drop inherited metadata in an independent listening copy. Never claim anonymity."""
    src, dst = Path(local(source)), Path(output)
    suffix = src.suffix.lower()
    if suffix not in {".wav", ".flac", ".mp3", ".m4a"} or dst.suffix.lower() != suffix:
        raise ValueError("Use the same supported format for both paths: WAV, FLAC, MP3 or M4A")
    if dst.exists() or dst.is_symlink():
        raise ValueError("Choose a new file for the listening copy")
    details = inventory(src)
    tracks = [s for s in details["streams"] if s["codec_type"] == "audio"]
    if len(tracks) != 1:
        raise ValueError("Select a file with a single audio stream first")
    stream = tracks[0]
    dst.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dst.parent) as folder:
        temp = Path(folder) / ("copy" + suffix)
        # Preserve sample-accurate edit list boundaries for AAC.
        opts = ["-movie_timescale", stream["sample_rate"]] if suffix == ".m4a" else []
        run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(src),
             "-map", "0:a:0", "-map_metadata", "-1", "-map_metadata:s", "-1",
             "-map_chapters", "-1", "-c:a", "copy", "-fflags", "+bitexact", *opts, str(temp)])
        out = inventory(temp)
        if len(out.get("streams", [])) != 1 or out.get("chapters"):
            raise ValueError("Unexpected stream or chapters after copying")
        copy = out["streams"][0]
        for key in ("codec_name", "codec_type", "sample_rate", "channels"):
            if copy.get(key) != stream.get(key):
                raise ValueError("Audio stream properties changed")
        allowed = {"major_brand", "minor_version", "compatible_brands"} if suffix == ".m4a" else set()
        defaults = {"language": "und", "handler_name": "SoundHandler"} if suffix == ".m4a" else {}
        if suffix == ".mp3":
            # Some Xing headers have the muxer's fixed bit-exact encoder identifier.
            defaults = {"encoder": "Lavf"}
        if (set(out.get("format", {}).get("tags", {})) - allowed or
                any(defaults.get(k) != v for k, v in copy.get("tags", {}).items())):
            raise ValueError("Unexpected tags remain. Review the output of the local muxer")
        original = pcm_digest(src)
        if (not re.fullmatch(r"SHA256=[0-9a-f]{64}", original)
                or original == "SHA256=" + hashlib.sha256(b"").hexdigest()
                or original != pcm_digest(temp)):
            raise ValueError("Decoded audio empty or changed, no listening copy written")
        os.link(temp, dst)
    return dict(codec=stream["codec_name"], channels=stream["channels"],
                rate=int(stream["sample_rate"]), pcm_equal=True, metadata_checked=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="mode", required=True)
    q = subs.add_parser("probe", help="Duration, format and EBU R128 measurements")
    q.add_argument("input")
    q = subs.add_parser("share", help="Write a same-format copy without inherited metadata or artwork")
    q.add_argument("input")
    q.add_argument("output")
    q = subs.add_parser("ab", help="Equal-duration, level-matched A then B")
    for key in ["a", "b", "output"]:
        q.add_argument(key)
    for name in ["start-a", "start-b", "gap", "seconds"]:
        q.add_argument("--" + name, type=float, default={"gap": 0.5, "seconds": 10}.get(name, 0))
    q.add_argument("--preserve-level", action="store_true", help="Retain relative level differences")
    args = vars(p.parse_args())
    try:
        mode = args.pop("mode")
        if mode == "probe":
            report = measure(args["input"])
        elif mode == "share":
            report = share_copy(args["input"], args["output"])
        else:
            args["preserve"] = args.pop("preserve_level")
            report = compare(**args)
    except (OSError, ValueError) as e:
        p.error(str(e))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
