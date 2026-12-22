import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from studio import studio


class VoiceSongTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.songs = {t: bytes(48000 * 2) for t in ("后来", "夜曲", "枫", "晴天", "我不愿让你一个人", "甜蜜蜜")}
        self.room = studio.Room({"s": SimpleNamespace(songs=self.songs, worker=None)}, image=b"",
                                name="测试", who="", voice="Serena", rtmp=[], max_s=60, prompt="")
        self.room.send = AsyncMock()

    def test_phrases(self):
        for phrase, title in [
            ("唱一首后来吧。", "后来"), ("能不能给我唱一首刘若英的《后来》？", "后来"),
            ("点歌 夜曲", "夜曲"), ("想听周杰伦的晴天。", "晴天"),
            ("麻烦你帮我放一下甜蜜蜜，谢谢。", "甜蜜蜜"), ("唱一首我不愿让你一个人", "我不愿让你一个人"),
            ("来首枫", "枫"), ("换成夜曲", "夜曲"), ("我想听你唱一首后来", "后来")]:
            with self.subTest(phrase=phrase):
                self.assertEqual(studio.voice_song(phrase, self.songs), ("play", title))
        for phrase in ("切歌", "帮我切歌吧", "下一首", "别唱了", "停止播放"):
            self.assertEqual(studio.voice_song(phrase, self.songs), ("skip", ""))
        for phrase in ("后来", "后来呢", "我不要听后来", "你唱过后来吗", "我喜欢听夜曲", "别切歌", "我喜欢唱后来",
                       "我想听下一站晴天", "唱一首不是后来", "你唱的是夜曲吗",
                       "我想听后来发生了什么", "点歌不存在", "你刚才唱的是夜曲吗", "我想听夜曲还是晴天"):
            with self.subTest(phrase=phrase):
                self.assertEqual(studio.voice_song(phrase, self.songs), ("", ""))

    async def test_mic_to_audio_and_skip(self):
        room = self.room
        room.speak = AsyncMock()
        room.music_ok = True
        await room._mic_event("speech_stopped", "")
        await room._mic_event("heard", "唱一首后来吧。")
        await room._mic_event("heard", "唱一首后来吧。")
        self.assertEqual(room.queue.qsize(), 1)
        loop = asyncio.create_task(room._loop())
        try:
            await asyncio.sleep(.03)
            self.assertFalse(room.singing)
            await room._done()
            await asyncio.sleep(.04)
            self.assertEqual(room.singing, "后来")
            self.assertEqual(room.speak.await_count, 1)  # 只发开场白，不再应答点歌
            room.send.assert_any_await(self.songs["后来"])
            room.send.reset_mock()
            await room._mic_event("speech_started", "")
            await room._audio(b"reply")
            await room._done()
            room.send.assert_not_awaited()
            await room._mic_event("heard", "切歌。")
            await asyncio.sleep(.14)
            self.assertFalse(room.singing)
            room.send.assert_any_await({"type": "interrupt"})
            room.send.assert_any_await({"type": "music_hold", "session": room.sid, "on": False})
        finally:
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)

    async def test_cancel_before_start_and_late_transcript(self):
        room = self.room
        await room._mic_event("speech_stopped", "")
        await room._mic_event("heard", "唱一首后来吧。")
        await room._mic_event("heard", "别唱了。")
        await room._done()
        await room._play_voice_request()
        self.assertFalse(room.singing)
        await room._mic_event("heard", "我想听夜曲。")
        self.assertEqual(room.voice_request, "夜曲")
        self.assertTrue(room.voice_reply_done.is_set())

    def test_stop_phrases(self):
        for phrase in ("停止", "停", "先停一下", "停停停！", "小雨，停止。", "切割。", "切个", "切哥",
                       "请你给我把这首歌切掉", "切一下歌", "给我把歌停了", "不要再唱了", "关掉音乐",
                       "别放了", "把音乐关了", "停止播放音乐", "切歌切歌", "停止一下", "停下来"):
            with self.subTest(phrase=phrase):
                self.assertEqual(studio.voice_song(phrase, self.songs, active=True, name="小雨"), ("skip", ""))
        for phrase in ("切割技术", "听听", "不要切歌", "不要停止播放", "停止直播", "停播", "切歌是什么意思", "别停止"):
            self.assertEqual(studio.voice_song(phrase, self.songs, active=True), ("", ""))
        self.assertEqual(studio.voice_song("切割", self.songs), ("", ""))
        self.assertEqual(studio.voice_song("切到夜曲", self.songs), ("play", "夜曲"))

    async def test_no_denial_or_stop_reply(self):
        room = self.room
        await room._mic_event("speech_stopped", "")
        await room._audio(b"early")
        await room._mic_event("heard", "你给我唱一首后来。")
        room._text("《后来》这首歌我唱不了，不过我可以为你播放。")
        await room._audio(b"denial")
        await room._done()
        self.assertEqual(room.voice_request, "后来")
        room.send.assert_not_awaited()
        await room._mic_event("heard", "停止")
        self.assertFalse(room.voice_request)
        for phrase in ("停止", "切割。", "切歌"):
            room.singing = "后来"
            await room._mic_event("speech_started", "")
            await room._mic_event("speech_stopped", "")
            await room._mic_event("heard", phrase)
            room._text("我无法停止")
            await room._audio(b"late")
            await room._done()
            self.assertFalse(room.singing or room.closed)
            room.send.assert_not_awaited()

    async def test_missing_transcript(self):
        room = self.room
        await room._mic_event("speech_stopped", "")
        room._text("好，这就为你播放《后来》。")
        await room._done()
        await room._mic_event("heard", "给我唱后来")
        self.assertEqual(room.voice_request, "后来")
        self.assertEqual(room.queue.qsize(), 1)
        room.voice_request, room.singing = "", "后来"
        for heard in ("不要切歌", ""):
            await room._mic_event("speech_started", "")
            await room._mic_event("speech_stopped", "")
            await room._mic_event("heard", heard)
            room._text("好，已停止播放。")
            await room._done()
            self.assertEqual(bool(room.singing), bool(heard))

    async def test_no_false_song(self):
        room = self.room
        for reply in ("好，这就为你播放《不存在》。", "我可以为你播放《后来》。", "我不会唱《后来》。"):
            await room._mic_event("speech_stopped", "")
            room._text(reply)
            await room._done()
        room._text("好，这就为你播放《后来》。")
        await room._done()
        self.assertTrue(room.queue.empty())

    async def test_action_still_works(self):
        self.room.act = AsyncMock()
        await self.room._mic_event("heard", "挥挥手")
        self.room.act.assert_awaited_once()
        self.assertTrue(self.room.queue.empty())
