import asyncio
import json
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from studio import studio


class SingingTest(unittest.IsolatedAsyncioTestCase):
    async def test_long_song_voice_timeout(self):
        first, second = AsyncMock(), AsyncMock()
        first.__aiter__.side_effect = ConnectionError("300 seconds")
        hold = asyncio.Event()

        async def receive():
            yield json.dumps({"type": "response.created"})
            await hold.wait()

        second.__aiter__.side_effect = receive
        room = studio.Room({"s": SimpleNamespace(songs={}, worker=None)}, image=b"", name="测试",
                           who="", voice="Serena", rtmp=[], max_s=60, prompt="")
        room.singing, room.resp_audio, room.txt = "后来", False, ""
        room.send = AsyncMock()
        brain = studio.Brain("Serena", "test", AsyncMock(), None, room._done)
        with patch("websockets.connect", AsyncMock(side_effect=[first, second])) as connect:
            await brain.connect()
            try:
                await brain.set_mic(True)
                await asyncio.sleep(0)
                self.assertFalse(brain.connected.is_set())
                await asyncio.wait_for(brain.connected.wait(), 3)
                self.assertEqual(connect.await_count, 2)
                self.assertTrue(brain.mic)
                self.assertIsNotNone(json.loads(second.send.await_args.args[0])["session"]["turn_detection"])
                room.send.assert_not_awaited()
                room.singing = ""
                brain.created.set()
                asyncio.get_running_loop().call_soon(brain.created.set)
                await brain.ask("继续聊天")
                self.assertEqual(json.loads(second.send.await_args.args[0])["type"], "response.create")
            finally:
                await brain.close()
            self.assertTrue(brain.task.done())
            self.assertFalse(brain.connected.is_set())

    def test_preset_songs_and_override(self):
        with tempfile.TemporaryDirectory() as root:
            songs = Path(root) / "songs"
            songs.mkdir()
            pcm = bytes(48000)
            with wave.open(str(songs / "雪绒花.wav"), "wb") as f:
                f.setparams((1, 2, 24000, 0, "NONE", ""))
                f.writeframes(pcm)
            with patch.dict("os.environ", PRESETS_DIR=root, SONGS_DIR=""):
                self.assertEqual(studio.song_files(), {"雪绒花": songs / "雪绒花.wav"})
                self.assertEqual(studio.decode_song(studio.song_files()["雪绒花"]), pcm)
                with patch.dict("os.environ", SONGS_DIR=root):
                    self.assertEqual(studio.song_files(), {})

    async def play(self, renderer, cancel_at=None):
        pcm = bytes(range(256)) * 1801
        sent = []
        clock = SimpleNamespace(now=0.0)
        clock.monotonic = lambda: clock.now
        room = object.__new__(studio.Room)
        room.app = {"s": SimpleNamespace(songs={"雪绒花": pcm})}
        room.renderer, room.closed, room.lag, room.log = renderer, False, 0, []
        room.queue = asyncio.Queue()

        async def send(data):
            sent.append((clock.now, data))

        async def sleep(delay):
            clock.now += delay
            if cancel_at and room.singing and clock.now >= cancel_at:
                room.push({"kind": "comment", "text": "切歌"})

        room.send = send
        _, song = room.plan([{"kind": "comment", "text": "点歌 雪绒花"}])
        with patch.object(studio, "time", clock), patch.object(studio, "asyncio", SimpleNamespace(sleep=sleep)):
            clock.time = clock.monotonic
            await room.sing(song)
        self.assertEqual(room.singing, "")
        if not cancel_at:
            self.assertEqual(b"".join(data for _, data in sent[:-1]), pcm)
            self.assertEqual(sent[-1][1], {"type": "flush"})
            self.assertAlmostEqual(clock.now, len(pcm) / studio.IN_BPS + 1)
        return sent

    async def test_gpu_prefetch(self):
        sent = await self.play("gpu")
        self.assertEqual(len(sent[0][1]), 8 * studio.IN_BPS)

    async def test_skip_during_buffered_tail(self):
        sent = await self.play("gpu", cancel_at=4)
        self.assertEqual(sent[-1][1], {"type": "interrupt"})

    async def test_cloud_remains_realtime(self):
        sent = await self.play("vidu")
        self.assertEqual(len(sent[0][1]), studio.IN_BPS // 10)
