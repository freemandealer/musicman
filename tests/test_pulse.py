from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/musicman/scripts"))
from pulse import grid


class Pulse(unittest.TestCase):
    def test_eighth_note_entry(self):
        g = grid(96, 1.25, 2, 8, 4, observed=[2.5, 2.818, 3.125, 3.437])
        self.assertEqual([e["seconds"] for e in g["events"]], [2.5, 2.8125, 3.125, 3.4375])
        self.assertEqual([e["late_ms"] for e in g["events"]], [0, 5.5, 0, -0.5])
        self.assertEqual(g["following_seconds"], 3.75)

    def test_triplet_vs_three_eighth_notes(self):
        self.assertEqual(grid(120, 0, 0, 8, 3, step="1/3")["following_seconds"], 0.5)
        self.assertEqual(grid(120, 0, 0, 8, 3)["following_seconds"], 0.75)

    def test_change_inside_event(self):
        g = grid(120, 0, 0.25, 8, 2, [(0.5, 60)])
        self.assertEqual(g["events"][0]["step_s"], 0.375)
        self.assertEqual(g["following_seconds"], 1.0)

    def test_invalid_assumptions(self):
        for kw in [dict(changes=[(4, 100), (3, 120)]), dict(observed=[1]),
                   dict(observed=[1, 1]), dict(step="-1/2"), dict(changes=[(1, 0)])]:
            with self.assertRaises(ValueError):
                grid(120, 0, 0, 4, 2, **kw)
