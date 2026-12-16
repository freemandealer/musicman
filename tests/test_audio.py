"""Self-contained audio checks, no project material or downloads."""
import math
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/musicman/scripts"))
import audio
import stems
import voice


class Signals(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.rate = 24000
        self.a = self.folder / "a.wav"
        self.b = self.folder / "b.wav"
        self.ref = self.folder / "bus.wav"
        self.result = self.folder / "out.wav"
        self.csv = self.folder / "map.csv"
        self.x = np.sin(2 * np.pi * 220 * np.arange(self.rate * 2) / self.rate) * 0.12
        self.y = np.sin(2 * np.pi * 440 * np.arange(self.rate * 2) / self.rate) * 0.03
        self.write(self.a, self.x)
        self.write(self.b, self.y)

    def write(self, path, data):
        sf.write(path, data, self.rate, subtype="FLOAT")

    def test_first_stream_and_true_peak(self):
        result = audio.measure(self.a)
        self.assertEqual((result["seconds"], result["channels"], result["rate"]),
                         (2.0, 1, self.rate))
        self.assertAlmostEqual(result["dbtp"], 20 * math.log10(0.12), delta=0.15)

    def test_ab_match_and_preserve(self):
        for keep in (True, False):
            dst = self.folder / f"{keep}.wav"
            r = audio.compare(self.a, self.b, dst, 0.15, 0.4, 1.2, 0.2, keep)
            data, rate = sf.read(dst)
            self.assertEqual(len(data), round(2.6 * rate))
            self.assertAlmostEqual(r["switch"], 1.4)
            self.assertLess(abs(data[round(1.25*rate):round(1.35*rate)]).max(), 1e-5)
            a = np.std(data[int(0.2*rate):int(0.9*rate)])
            b = np.std(data[int(1.6*rate):int(2.3*rate)])
            self.assertAlmostEqual(a / b, 4 if keep else 1, delta=0.1)
            with self.assertRaises(ValueError):
                audio.compare(self.a, self.b, dst, 0, 0, 1, 0, keep)

    def test_ab_off_end_and_unmeasurable(self):
        with self.assertRaises(ValueError):
            audio.compare(self.a, self.b, self.result, 1.6, 0, 1, 0, False)
        self.write(self.b, self.y * 0)
        with self.assertRaises(ValueError):
            audio.compare(self.a, self.b, self.result, 0, 0, 1, 0, False)
        self.assertFalse(self.result.exists())

    def test_stem_sum_and_missing_stem(self):
        self.write(self.ref, self.x + self.y)
        self.assertTrue(stems.check(self.ref, [self.a, self.b])["passed"])
        self.assertFalse(stems.check(self.ref, [self.a])["passed"])
        with self.assertRaises(ValueError):
            stems.check(self.ref, [self.a, self.a])

    def test_stem_channel_and_frame_mismatch(self):
        for y in [self.y[1:], np.c_[self.y, self.y]]:
            self.write(self.ref, y)
            with self.assertRaises(ValueError):
                stems.check(self.ref, [self.a])

    def test_locate_late_error_across_block_boundary(self):
        data = np.zeros((69000, 2))
        self.write(self.a, data)
        data[67000, 1] = 0.2
        self.write(self.ref, data)
        result = stems.check(self.ref, [self.a])
        self.assertEqual((result["worst_frame"], result["worst_channel"]), (67000, 2))
        self.assertFalse(result["passed"])

    def test_melody_ignores_transient(self):
        noise = np.random.default_rng(9).normal(0, 0.3, 400)
        self.write(self.ref, np.r_[self.x[:18000], noise, np.zeros(8000), self.y[:18000]])
        result = voice.notes(self.ref, shift=[2])
        self.assertEqual((result["low"], result["high"]), ("A3", "A4"))
        self.assertEqual(result["transpositions"], [dict(semitones=2, low="B3", high="B4")])

    def test_reject_stereo_and_silence(self):
        self.write(self.ref, np.c_[self.x, self.y])
        with self.assertRaises(ValueError):
            voice.notes(self.ref)
        self.assertEqual(voice.notes(self.ref, channel=2)["high"], "A4")
        self.write(self.ref, 0*self.x)
        with self.assertRaises(ValueError):
            voice.notes(self.ref)

    def test_single_resynthesis_duration_and_pitch(self):
        self.csv.write_text("source_s,target_s,shift_st\n0,0,3\n1,0.93,3\n2,2.1,3\n")
        report = voice.align(self.a, self.csv, self.result)
        self.assertEqual(sf.info(self.result).frames, round(2.1 * self.rate))
        self.assertLess(report["max_curve_offset_ms"], 4)
        self.assertEqual(voice.notes(self.result)["low"], "C4")
        with self.assertRaises(ValueError):
            voice.align(self.a, self.csv, self.result)

    def test_invalid_time_maps(self):
        for body in ["0,0\n1,1", "0,0\n1,1\n2,0.9", "0,0\n0,1\n2,2",
                     "0.1,0\n2,2", "0,0\n2,nan"]:
            self.csv.write_text("source_s,target_s\n" + body + "\n")
            with self.assertRaises(ValueError):
                voice.align(self.a, self.csv, self.result)
        self.assertFalse(self.result.exists())
