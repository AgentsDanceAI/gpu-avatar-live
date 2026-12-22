import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
import worker


class TestMusic(unittest.TestCase):
    def test_duck_song_tail_and_loop(self):
        with tempfile.TemporaryDirectory() as root:
            music = worker.MusicBed(Path(root))
            with wave.open(str(Path(root) / "cafe.wav"), "wb") as f:
                f.setparams((1, 2, 24000, 0, "NONE", ""))
                f.writeframes(np.full(2250, 4000, dtype="<i2").tobytes())
            self.assertEqual(music.mix(worker.SILENT, False), worker.SILENT)
            music.select("cafe", 50)
            for _ in range(50):
                x = music.mix(worker.SILENT, False)
            self.assertEqual(len(x), worker.FRAME_PCM_BYTES)
            self.assertGreater(np.frombuffer(x, "<i2").min(), 1900)
            speech = np.full(4000, 1000, dtype="<i2").tobytes()
            self.assertLess(np.frombuffer(music.mix(speech, True), "<i2")[-1], 1500)
            music.hold = True
            self.assertEqual(music.mix(speech, True), speech)
            music.hold, music.drain = False, True
            self.assertEqual(music.mix(speech, True), speech)
            self.assertNotEqual(music.mix(worker.SILENT, False), worker.SILENT)
            music.select("off", 0)
            self.assertEqual(music.mix(speech, True), speech)
            for args in [("cafe", 101), ("../test", 30), ("cafe", -1), ("cafe", False)]:
                with self.assertRaises(ValueError):
                    music.select(*args)
