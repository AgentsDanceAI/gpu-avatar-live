"""No credentials, external sockets, media services or GPU required."""
import asyncio
import base64
import json
import os
import unittest
from unittest.mock import patch, AsyncMock

from studio import realita, studio


class FakeServer:
    def __init__(self):
        self.sent = []
        self.events = asyncio.Queue()
        self.closed = False
        self.events.put_nowait({"type": "session.ready", "session_id": "id", "payload": {
            "webrtc": {"appid": "preview", "channel_id": "channel",
                       "client": {"token": "viewer", "user_id": "111"},
                       "avatar": {"token": "PRIVATE", "user_id": "222"}}}})

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.recv()

    async def recv(self):
        return json.dumps(await self.events.get())

    async def send(self, packet):
        self.sent.append(json.loads(packet))

    async def close(self):
        self.closed = True

    def packets(self, name):
        return [p["payload"] for p in self.sent if p["type"] == name]

    async def wait(self, name):
        async def poll():
            while not self.packets(name):
                await asyncio.sleep(.001)
        await asyncio.wait_for(poll(), 2)


class RealitaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ws = FakeServer()
        for ctx in [patch.dict(os.environ, REALITA_AK="sample", REALITA_SK="sample"),
                    patch.object(realita.websockets, "connect", AsyncMock(return_value=self.ws))]:
            self.connect = ctx.start()
            self.addCleanup(ctx.stop)
        self.client = realita.Realita()
        self.addAsyncCleanup(self.client.close)

    async def test_preview(self):
        await self.client.connect(b"\xff\xd8\xff", "", [])
        setup = self.ws.packets("session.configure")[0]
        self.assertEqual(setup["managed_webrtc"], {"provider": "agora"})
        self.assertNotIn("rtmps_urls", setup)
        self.assertEqual(self.client.viewer["token"], "viewer")
        self.assertNotIn("PRIVATE", str(self.client.viewer))
        await self.client.action("wave")
        self.assertTrue(self.ws.packets("avatar.set_motion"))
        await self.client.feed(bytes(73))
        await self.client.feed(bytes(10001))
        await self.client.flush()
        await self.ws.wait("input.audio.end")
        packets = self.ws.packets("input.audio.append")
        self.assertEqual([len(base64.b64decode(p["data"])) for p in packets], [4800, 4800, 474])
        self.assertEqual([p["sequence"] for p in packets], [0, 1, 2])
        await self.client.close()
        await self.client.close()
        self.assertTrue(self.ws.closed)
        self.assertEqual(len(self.ws.packets("session.close")), 1)

    async def test_direct(self):
        urls = ["rtmp://example.org/live/test"]
        await self.client.connect(b"\x89PNG", "portrait", urls)
        setup = self.ws.packets("session.configure")[0]
        self.assertEqual(setup["rtmps_urls"], urls)
        self.assertNotIn("managed_webrtc", setup)
        self.assertEqual(setup["avatar"]["image"]["mime_type"], "image/png")
        self.assertFalse(self.client.viewer)

    async def test_interrupt(self):
        await self.client.connect(b"jpg", "", [])
        await self.client.feed(bytes(96000))
        await self.ws.wait("input.audio.append")
        await self.client.interrupt()
        await self.client.feed(b"ok")
        await self.client.flush()
        await self.ws.wait("input.audio.end")
        names = [m["type"] for m in self.ws.sent]
        self.assertEqual(names[names.index("response.cancel")+1:],
                         ["input.audio.start", "input.audio.append", "input.audio.end"])
        self.assertEqual(base64.b64decode(self.ws.packets("input.audio.append")[-1]["data"]), b"ok")

    async def test_missing_key(self):
        with patch.dict(os.environ, REALITA_SK=""):
            with self.assertRaises(RuntimeError):
                await self.client.connect(b"jpg", "", [])
        self.connect.assert_not_called()

    async def test_room(self):
        env = {"s": studio.State()}
        r = studio.Room(env, image=b"jpg", name="demo", who="", voice="demo", rtmp=[],
                        max_s=60, prompt="", renderer="realita")
        with patch.object(studio.Brain, "connect", AsyncMock()), patch.object(studio.Room, "_loop", AsyncMock()):
            await r.start()
            try:
                self.assertTrue(r.state()["motion"])
                self.assertTrue(await r.act(text="挥手"))
                await r.send(bytes(4800))
                await r.send({"type": "flush"})
                await self.ws.wait("input.audio.end")
                await self.ws.events.put({"type": "session.closed"})
                async def stopped():
                    while not self.ws.closed:
                        await asyncio.sleep(.01)
                await asyncio.wait_for(stopped(), 3)
                self.assertTrue(r.closed)
                self.assertFalse(r.state()["viewer"])
            finally:
                await r.stop("test")

    async def test_close_during_send(self):
        await self.client.connect(b"jpg", "", [])
        original = self.ws.send
        started = asyncio.Event()

        async def send(packet):
            await original(packet)
            if self.ws.packets("input.audio.end"):
                started.set()

        self.ws.send = send
        await self.client.feed(bytes(4800))
        await self.client.flush()
        await asyncio.wait_for(started.wait(), 1)
        await asyncio.wait_for(self.client.close(), 1)
        self.assertTrue(all(t.done() for t in self.client.tasks))
        self.assertTrue(self.ws.closed)

    async def test_rejected(self):
        await self.ws.events.get()
        self.ws.events.put_nowait({"type": "error", "payload": {"message": "private"}})
        with self.assertRaisesRegex(RuntimeError, "Session rejected"):
            await self.client.connect(b"jpg", "", [])
