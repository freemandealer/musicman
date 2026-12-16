"""Regression cases use only generated tones, silent frames and one-sample edits."""
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/musicman/scripts"))
import audio
import revision


class Revision(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.ref = folder / "expected.wav"
        self.file = folder / "delivered.wav"
        self.previous = folder / "previous.wav"
        self.rate = 24000
        t = np.arange(self.rate * 4) / self.rate
        self.x = np.c_[0.15 * np.sin(2 * np.pi * 320 * t), 0.12 * np.sin(2 * np.pi * 410 * t)]
        self.windows = [(0.5, 0.5), (2.5, 0.5)]
        self.old = self.x.copy()
        for start, length in self.windows:
            a, b = round(start * self.rate), round((start + length) * self.rate)
            self.old[a:b] = self.x[a:b, ::-1]
        self.write(self.ref, self.x)
        self.write(self.file, self.x)
        self.write(self.previous, self.old)

    def write(self, where, data, subtype="PCM_24"):
        sf.write(where, data, self.rate, subtype=subtype)

    def check(self, **kw):
        return revision.check(self.ref, self.file, self.windows, previous=self.previous, **kw)

    def test_same_summary_second_occurrence_stale(self):
        edited = self.x.copy()
        edited[60000:72000] = self.old[60000:72000]
        self.write(self.file, edited)
        self.assertEqual(audio.measure(self.ref), audio.measure(self.file))
        r = self.check()
        self.assertFalse(r["passed"])
        self.assertEqual([w["status"] for w in r["windows"]], ["match", "stale"])
        self.assertTrue(60000 <= r["windows"][1]["worst_frame"] < 72000)

    def test_both_current_with_unchanged_control(self):
        r = self.check(controls=[(1.1, 0.5)])
        self.assertTrue(r["passed"])
        self.assertEqual(r["windows"][2]["role"], "control")
        self.assertIsNone(r["windows"][0]["worst_frame"])

    def test_control_affected_and_edit_unproven(self):
        r = self.check(controls=[(0.6, 0.2)])
        self.assertEqual(r["windows"][-1]["status"], "control_changed")
        self.write(self.previous, self.x)
        self.assertEqual(self.check()["windows"][0]["status"], "edit_unproven")

    def test_silence_is_inconclusive_except_deliberate_removal(self):
        self.write(self.ref, self.x * 0)
        self.write(self.file, self.x * 0)
        plain = revision.check(self.ref, self.file, self.windows)
        self.assertEqual(plain["windows"][0]["status"], "quiet_unproven")
        self.assertFalse(plain["passed"])
        self.assertTrue(self.check()["passed"])

    def test_floating_point_reference_and_quantized_delivery(self):
        self.write(self.ref, self.x, "FLOAT")
        self.assertTrue(self.check()["passed"])
        self.assertFalse(self.check(tolerance=0)["passed"])

    def test_detect_a_single_bad_frame_after_first_block(self):
        x = self.x.copy()
        x[66000, 1] += 0.01
        self.write(self.file, x)
        w = revision.check(self.ref, self.file, [(0, 4)])["windows"][0]
        self.assertEqual((w["status"], w["worst_channel"], w["worst_frame"]),
                         ("mismatch", 2, 66000))
        self.assertAlmostEqual(w["worst_seconds"], 2.75)

    def test_invalid_bounds_circular_reference_and_format(self):
        for windows in [[], [(0, 0)], [(0, 1e-9)], [(-1, 0.1)], [(3.9, 0.2)],
                        [(0, 1), (0, 1)], [(0, float("nan"))]]:
            with self.assertRaises(ValueError):
                revision.check(self.ref, self.file, windows)
        with self.assertRaises(ValueError):
            revision.check(self.ref, self.ref, self.windows)
        with self.assertRaises(ValueError):
            revision.check(self.ref, self.file, self.windows, controls=[(0, 0.2)])
        self.write(self.file, self.x[:-1])
        with self.assertRaises(ValueError):
            self.check()

    def test_nonfinite_samples_are_never_a_match(self):
        x = self.x.copy()
        x[13000, 0] = np.nan
        self.write(self.file, x, "FLOAT")
        with self.assertRaises(ValueError):
            self.check()
