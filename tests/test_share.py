"""Only synthetic signals and fictitious tags, generated in a temporary directory."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/musicman/scripts"))
import audio


class ShareCopy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def generate(self, suffix, extra=()):
        source = self.root / ("tagged" + suffix)
        audio.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
                   "-i", "sine=frequency=347:duration=1.273:sample_rate=44100",
                   *extra, "-metadata", "comment=private-marker", "-metadata", "artist=Example",
                   "-metadata", "creation_time=2020-01-02T00:00:00Z",
                   "-metadata:s:a:0", "handler_name=test-device", str(source)])
        return source

    def test_identical_sound_different_tags(self):
        for suffix in (".wav", ".mp3", ".flac", ".m4a"):
            with self.subTest(suffix=suffix):
                source = self.generate(suffix)
                prior = source.read_bytes()
                self.assertIn(b"private-marker", prior)
                dst = self.root / ("copy" + suffix)
                report = audio.share_copy(source, dst)
                self.assertEqual(audio.measure(source), audio.measure(dst))
                self.assertEqual(audio.pcm_digest(source), audio.pcm_digest(dst))
                self.assertTrue(report["pcm_equal"])
                self.assertEqual(source.read_bytes(), prior)
                for marker in ("private-marker", "test-device", "2020-01-02", "Example"):
                    self.assertNotIn(marker.encode(), dst.read_bytes())
                    self.assertNotIn(marker, json.dumps(audio.inventory(dst)))
                    self.assertNotIn(marker, json.dumps(report))

    def test_stereo_mp3_keeps_gapless_timing(self):
        source = self.generate(".mp3", ["-ac", "2", "-b:a", "320k"])
        out = self.root / "copy.mp3"
        self.assertEqual(audio.share_copy(source, out)["channels"], 2)
        self.assertEqual(audio.pcm_digest(source), audio.pcm_digest(out))
        self.assertNotIn(b"private-marker", out.read_bytes())

    def test_refuse_overwrite_or_conversion(self):
        src = self.generate(".wav")
        for path in (src, self.root / "converted.mp3"):
            with self.assertRaises(ValueError):
                audio.share_copy(src, path)
        self.assertFalse((self.root / "converted.mp3").exists())

    def test_no_ambiguous_stream_selection(self):
        source = self.generate(".m4a", ["-map", "0:a", "-map", "0:a"])
        out = self.root / "copy.m4a"
        with self.assertRaisesRegex(ValueError, "single audio"):
            audio.share_copy(source, out)
        self.assertFalse(out.exists())

    def test_reject_unexpected_tags_and_changed_audio(self):
        source = self.generate(".flac")
        out = self.root / "copy.flac"
        info = audio.inventory(source)
        with patch.object(audio, "inventory", side_effect=[info, info]):
            with self.assertRaisesRegex(ValueError, "tags remain"):
                audio.share_copy(source, out)
        with patch.object(audio, "pcm_digest", side_effect=["SHA256=" + c * 64 for c in "ab"]):
            with self.assertRaisesRegex(ValueError, "audio empty or changed"):
                audio.share_copy(source, out)
        self.assertFalse(out.exists())
