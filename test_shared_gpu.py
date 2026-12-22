import asyncio
import contextlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import worker


class Socket:
    def __init__(self):
        self.sent = []

    async def send(self, raw):
        self.sent.append(json.loads(raw))


class SharedGpu(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.slot = asyncio.Lock()
        self.a, self.b = [
            worker.Link("ws://" + host, "test", worker.engine_from_env(), Path(tmp.name), self.slot)
            for host in ("local", "public")
        ]
        self.a.ws, self.b.ws = Socket(), Socket()

        async def ready(s, msg):
            await s.link.send_json({"type": "ready", "session": s.sid})

        self.enterContext(patch.object(worker.Session, "start", ready))

    async def test_simultaneous_then_handover(self):
        await asyncio.gather(self.a._claim({"session": "a"}), self.b._claim({"session": "b"}))
        await self.a.session.start_task
        self.assertEqual(self.a.ws.sent[0]["type"], "ready")
        self.assertEqual(self.b.ws.sent[0]["type"], "ended")
        self.assertIn("占用", self.b.ws.sent[0]["why"])
        self.assertIsNone(self.b.session)
        self.assertTrue(self.a.session.work.exists())
        await self.a.session.stop("server_stop")
        await self.b._claim({"session": "b2"})
        await self.b.session.start_task
        self.assertEqual(self.b.ws.sent[-1]["type"], "ready")
        await self.b.session.stop("server_lost")
        self.assertFalse(self.slot.locked())

    async def test_per_session_engine_and_default(self):
        with patch.dict(os.environ, {"LOCAVATAR_BIN": "base", "LOCAVATAR_MODELS": "base-weights"}, clear=True):
            spec = worker.engine_from_env()
            self.assertEqual(list(worker.available_engines(spec)), ["s3"])
            alt = worker.engine_from_env("h3")
            self.assertNotEqual(alt.binary, spec.binary)
            self.assertNotEqual(alt.models, spec.models)
            root = self.a.work
            binary = root / "daemon"
            binary.touch(mode=0o700)
            script = root / alt.h3_scripts.relative_to(alt.src) / "h3_live_worker.py"
            script.parent.mkdir(parents=True)
            script.touch()
            os.environ.update(LOCAVATAR_SRC=str(root), LOCAVATAR_H3_BIN=str(binary), LOCAVATAR_H3_MODELS=str(root))
            self.a.specs = worker.available_engines(spec)
            self.assertEqual(list(self.a.specs), ["s3", "h3"])
            self.assertEqual(self.a.specs["h3"].binary, str(binary))
            self.assertEqual(self.a.specs["s3"].models, "base-weights")
        for kind in ("h3", "s3", "h3", ""):
            await self.a._claim({"session": "test", "engine": kind})
            await self.a.session.start_task
            self.assertEqual(self.a.session.engine.spec.kind, kind or "s3")
            await self.a.session.stop("test")
            self.assertFalse(self.slot.locked())

    async def test_studio_selection(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from studio import studio

        gpu = studio.Worker(None, "GPU", 2, "s3", ["h3", "s3", "bad"])
        gpu.send = AsyncMock()
        room = studio.Room({"s": SimpleNamespace(songs={}, worker=gpu)}, image=b"", name="test",
                           who="", voice="test", rtmp=[], max_s=30, prompt="")
        room.engine = "h3"
        with patch.object(studio, "worker_portrait", return_value=b"photo"):
            room.ready.set()
            await room._start_gpu()
        self.assertEqual(gpu.send.await_args.args[0]["engine"], "h3")
        self.assertEqual(room.state()["engine"], "h3")
        self.assertEqual(gpu.engine, "s3")
        room.engine = "bad"
        with self.assertRaises(studio.web.HTTPBadRequest):
            await room._start_gpu()
        self.assertEqual(gpu.send.await_count, 1)
        self.assertEqual(studio.Worker(None, "old", 2, "h3").engines, ["h3"])

    async def test_disconnect_during_start_and_slow_cleanup(self):
        entered, closing, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def slow_start(s, msg):
            entered.set()
            await asyncio.Event().wait()

        async def close():
            closing.set()
            await finish.wait()

        with patch.object(worker.Session, "start", slow_start):
            await self.a._claim({"session": "a"})
            await entered.wait()
            old = self.a.session
            old.engine.close = close
            stop = asyncio.create_task(old.stop("server_lost"))
            await closing.wait()
            await self.b._claim({"session": "b"})
            self.assertIsNone(self.b.session)
            finish.set()
            await stop
            self.assertTrue(old.start_task.cancelled())
        await self.b._claim({"session": "b2"})
        await self.b.session.start_task
        await old.stop("late")
        self.assertTrue(self.slot.locked())
        await self.b.session.stop("max_time")

    async def test_failed_start_releases_card(self):
        async def fail(s, msg):
            raise ValueError("fake startup failure")

        with patch.object(worker.Session, "start", fail):
            await self.b._claim({"session": "failed"})
            await self.b.session.start_task
        self.assertFalse(self.slot.locked())
        self.assertEqual(self.b.ws.sent[-1]["why"], "start_failed:ValueError")
        await self.a._claim({"session": "next"})
        await self.a.session.start_task
        await self.a.session.stop("engine_error")

    async def test_two_websockets(self):
        from websockets.asyncio.server import serve

        peers = asyncio.Queue()

        async def accept(ws):
            hello = json.loads(await ws.recv())
            await peers.put((ws, hello["type"]))
            await ws.wait_closed()

        async def recv(ws):
            return json.loads(await asyncio.wait_for(ws.recv(), 3))

        async with serve(accept, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            with patch.dict(os.environ, AVATAR_SECONDARY_URL=url + "/public"), patch.object(worker, "gpu_name", return_value="mock"):
                task = asyncio.create_task(worker.serve(url + "/local", "test", self.a.spec, self.a.work))
                try:
                    a, b = [await asyncio.wait_for(peers.get(), 4) for _ in range(2)]
                    self.assertEqual((a[1], b[1]), ("hello", "hello"))
                    a, b = a[0], b[0]
                    await a.send('{"type":"start","session":"bad","engine":"unknown"}')
                    self.assertEqual((await recv(a))["type"], "ended")
                    self.assertFalse(self.slot.locked())
                    await asyncio.gather(a.send('{"type":"start","session":"a"}'),
                                         b.send('{"type":"start","session":"b"}'))
                    x, y = await asyncio.gather(recv(a), recv(b))
                    if x["type"] != "ready":
                        a, b, x, y = b, a, y, x
                    self.assertEqual((x["type"], y["type"]), ("ready", "ended"))
                    self.assertIn("占用", y["why"])
                    await b.send(json.dumps({"type":"stop","session":x["session"]}))
                    await b.send('{"type":"start","session":"retry"}')
                    self.assertIn("占用", (await recv(b))["why"])
                    await a.send(json.dumps({"type":"stop","session":x["session"]}))
                    self.assertEqual((await recv(a))["type"], "ended")
                    await b.send('{"type":"start","session":"next"}')
                    self.assertEqual((await recv(b))["type"], "ready")
                    await b.close()
                    reconnect, hello = await asyncio.wait_for(peers.get(), 6)
                    self.assertEqual(hello, "hello")
                    await a.send('{"type":"start","session":"last"}')
                    self.assertEqual((await recv(a))["type"], "ready")
                    await a.send('{"type":"stop","session":"last"}')
                    self.assertEqual((await recv(a))["type"], "ended")
                finally:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
