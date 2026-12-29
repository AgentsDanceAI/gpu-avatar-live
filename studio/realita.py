"""Realita streaming client. A new instance owns one websocket and one media output."""
import asyncio
import base64
import contextlib
import hmac
import json
import os
import time
import uuid

import websockets

ENDPOINT = "wss://nia.sensetime.com/biz/realita/stream"
CHUNK = 4800  # 100 ms, mono signed 16-bit PCM, 24 kHz
DEFAULT_POSE = "[Shot 1] <Subject 1> faces the camera, relaxed, hands at rest. Natural blinks. Follow <Audio 1>."
STYLE = ("Use <Picture 1> as the visual reference for [Shot 1]. Keep the identity, framing, clothes, "
         "lighting, background and art style of <Subject 1>. Static camera. Match lip movement to "
         "<Audio 1> and relax the mouth during pauses. No cuts, text or extra objects.")


def credentials():
    return os.getenv("REALITA_AK", "").strip(), os.getenv("REALITA_SK", "").strip()


def sign(ak, sk):
    def enc(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=")

    now = int(time.time())
    head = enc(b'{"alg":"HS256","typ":"JWT"}')
    body = enc(json.dumps({"iss": ak, "nbf": now - 5, "exp": now + 600}).encode())
    msg = head + b"." + body
    return (msg + b"." + enc(hmac.digest(sk.encode(), msg, "sha256"))).decode()


class Realita:
    def __init__(self):
        self.viewer = {}
        self.ended = ""
        self.ws = None
        self.sid = ""
        self.closed = False
        self.tasks = []
        self.reset = None
        self.epoch = 0
        self.queue = asyncio.Queue(maxsize=256)
        self.lock = asyncio.Lock()

    async def _send(self, name, **payload):
        async with self.lock:
            if self.closed and name != "session.close":
                return
            msg = dict(type=name, command_id=str(uuid.uuid4()), payload=payload)
            if self.sid:
                msg["session_id"] = self.sid
            try:
                await asyncio.wait_for(self.ws.send(json.dumps(msg)), 5)
            except Exception:
                self.ended = "send_error"
                raise RuntimeError("Realita connection ended") from None

    async def connect(self, image, prompt, urls):
        ak, sk = credentials()
        if not ak or not sk or self.closed:
            raise RuntimeError("Realita unavailable")
        self.ws = await websockets.connect(ENDPOINT + "?jwt=" + sign(ak, sk), open_timeout=8,
                                           close_timeout=2, max_size=8_000_000)
        if self.closed:
            await self.ws.close()
            raise RuntimeError("Stopped")
        mime = "image/png" if image.startswith(b"\x89PNG") else "image/jpeg"
        avatar = {"image": {"mime_type": mime, "data": base64.b64encode(image).decode()},
                  "prompt": (STYLE + " " + prompt).strip(), "aspect_ratio": "9:16"}
        output = {"rtmps_urls": urls} if urls else {"managed_webrtc": {"provider": "agora"}}
        await self._send("session.configure", avatar=avatar, **output)
        while not self.closed:
            msg = json.loads(await self.ws.recv())
            if msg["type"] in ("error", "session.closed"):
                raise RuntimeError("Session rejected")
            if msg["type"] == "session.ready":
                break
        if self.closed:
            raise RuntimeError("Stopped")
        self.sid = msg["session_id"]
        if not self.sid or self.closed:
            raise RuntimeError("Session unavailable")
        if not urls:
            rtc = msg["payload"]["webrtc"]
            client = rtc["client"]
            self.viewer = dict(app=rtc["appid"], channel=rtc["channel_id"], token=client["token"],
                               uid=int(client["user_id"]), avatar=str(rtc["avatar"]["user_id"]))
            if not all(self.viewer.values()):
                raise RuntimeError("Incomplete viewer credentials")
        self.tasks = [asyncio.create_task(self._guard(fn)) for fn in (self._read, self._audio, self._heartbeat)]

    async def _guard(self, fn):
        try:
            await fn()
        except Exception:
            # Never log the socket URL, server payload, credentials or push address.
            self.ended = "connection_error"
        if not self.closed and not self.ended:
            self.ended = "disconnected"

    async def _read(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if msg["type"] == "session.closed" or (msg["type"] == "error" and
                                                    msg.get("payload", {}).get("fatal", True)):
                self.ended = "closed"
                return

    async def _heartbeat(self):
        while not self.closed:
            await asyncio.sleep(20)
            if not self.closed:
                await self._send("ping")

    async def _audio(self):
        while not self.closed:
            generation, first = await self.queue.get()
            if not first or generation != self.epoch:
                continue
            stream = str(uuid.uuid4())
            buf = bytearray(first)
            seq = 0
            start = time.monotonic()
            await self._send("input.audio.start", stream_id=stream)
            final = False
            while not self.closed and generation == self.epoch:
                if len(buf) < CHUNK and not final:
                    try:
                        g, part = await asyncio.wait_for(self.queue.get(), timeout=1.5)
                    except asyncio.TimeoutError:
                        g, part = generation, None
                    if g != generation:
                        # An interrupt always enqueues a sentinel before the next utterance.
                        break
                    if part is None:
                        final = True
                    else:
                        buf.extend(part)
                    continue
                n = min(CHUNK, len(buf) // 2 * 2)
                if not n:
                    await self._send("input.audio.end", stream_id=stream)
                    break
                # No catch-up burst after an upstream pause.
                if seq:
                    start = max(start + (CHUNK / 48000) / 1.3, time.monotonic())
                    await asyncio.sleep(max(0, start - time.monotonic()))
                if generation != self.epoch:
                    break
                await self._send("input.audio.append", stream_id=stream, sequence=seq,
                                 data=base64.b64encode(buf[:n]).decode())
                del buf[:n]
                seq += 1

    async def feed(self, data):
        if not self.closed and not self.ended and data:
            self._put(data)

    async def flush(self, text=""):
        if not self.closed and not self.ended:
            self._put(None)

    def _put(self, data):
        try:
            self.queue.put_nowait((self.epoch, data))
        except asyncio.QueueFull:
            self.ended = "audio_overflow"

    async def interrupt(self):
        self.epoch += 1
        while not self.queue.empty():
            self.queue.get_nowait()
        self._put(None)
        if not self.closed and self.sid:
            with contextlib.suppress(RuntimeError):
                await self._send("response.cancel")

    async def action(self, phrase):
        if self.closed or self.ended or not self.sid:
            return False
        if self.reset:
            self.reset.cancel()
        try:
            await self._send("avatar.set_motion", prompt="[Shot 1] Static camera. <Subject 1> " + phrase)
        except RuntimeError:
            return False
        self.reset = asyncio.create_task(self._guard_reset())
        return True

    async def _guard_reset(self):
        await asyncio.sleep(5)
        if not self.closed:
            try:
                await self._send("avatar.set_motion", prompt=DEFAULT_POSE)
            except Exception:
                self.ended = "motion_error"

    async def close(self):
        if self.closed:
            return
        self.closed = True
        self.epoch += 1
        self.viewer = {}
        tasks = self.tasks + ([self.reset] if self.reset else [])
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self.ws is not None:
            if self.sid:
                with contextlib.suppress(Exception):
                    await self._send("session.close")
            with contextlib.suppress(Exception):
                await self.ws.close()
