#!/usr/bin/env python3
"""数字人直播开播台 —— 一个网页把「大模型说话 + 显卡出画面 + 推流到抖音 + 读公屏弹幕」串起来。

  浏览器 (开播台网页) ──HTTP / WS──▶ studio.py ──Realtime WS──▶ 大模型 (Qwen-Omni-Realtime / OpenAI Realtime, 直接出声音)
                                        │  ▲
                        PCM / 指令 ──────┘  └── 分片 MP4 / 预览 (worker.py 回传)
                                        ▼
                                   worker.py (显卡机) ──RTMP──▶ 抖音推流地址
  抖音直播间网页 + 读公屏脚本 ──POST /api/ingest?key=…──▶ studio.py (弹幕 / 礼物进这一场的队列)

一场怎么转:
  · 开播: 网页传形象图 + 人设 + 嗓子 → worker 起引擎 (十几秒) → 连大模型 → 她先打个招呼;
  · 弹幕攒 4 秒一起交给大模型回 (一次最多回最近 4 条); 礼物马上道谢; 「点歌 歌名」唱 SONGS_DIR 里的歌;
  · 网页「让她照着说」= 原样念 (包一层「把【】里的话原样念出来」, 实测比只换系统指令稳);
  · 30 秒没人说话她自己找话; 到时长上限自己停。
  · 大模型出的 24k PCM 原样发给 worker; 一句说完 (response.done) 发 flush, worker 马上画这一句。

配置 (环境变量):
  STUDIO_TOKEN        开播台网页的登录口令 (必填)
  AVATAR_SECRET       和 worker 共用的密钥 (必填, worker 那边是同名环境变量)
  REALTIME_URL        大模型 Realtime 地址, 默认阿里百炼: wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=qwen3.8-omni-flash-realtime
                      OpenAI: wss://api.openai.com/v1/realtime?model=gpt-realtime (同时设 REALTIME_OPENAI=1)
  REALTIME_API_KEY    大模型的 API Key (必填)
  SONGS_DIR           可选: 放几首歌 (任意格式), 文件名 = 歌名, 观众发「点歌 歌名」就唱
  HOST / PORT         默认 0.0.0.0:8080
  worker 那边: AVATAR_SERVER_URL=ws://<这台机器>:8080/worker

⚠️ 抖音规范: 虚拟人直播要真人实时驱动、要标 AI 生成 —— 开播时在抖音那边打开「内容由 AI 生成」; 人设里写了「被问到就说自己是 AI 虚拟主播」。
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import logging
import os
import pathlib
import re
import secrets
import time

from aiohttp import WSMsgType, web

log = logging.getLogger("studio")
HERE = pathlib.Path(__file__).resolve().parent

IN_BPS = 24000 * 2                                   # 大模型出的 / worker 要的: 24kHz 单声道 16 位
BATCH_S = 4.0                                        # 弹幕攒几秒一起回
IDLE_S = 30.0                                        # 多久没人说话她自己找话
LAG_S = 1.5                                          # 一句说完比按实时算的多等几秒 (显卡要等整句才开始画)
MIC_WRAP = "请把【】里的话原样念出来，只念【】里面的字，不回答、不加字：【{}】"
PERSONA = ("你是{name}，正在抖音直播间直播的 AI 虚拟主播。{who}\n规矩：\n"
           "- 说话口语化、亲切、有梗，每次只说一到三句，别长篇大论。\n"
           "- 直接回应弹幕里的人，叫他们的昵称；一次看到好几条就挑两三条有意思的回。\n"
           "- 有人送礼物：叫出他的昵称、说出礼物名，真心谢一句。\n"
           "- 有人问你是不是真人：大方说自己是 AI 虚拟主播。\n"
           "- 不聊政治、医疗、投资建议和低俗话题；不让观众加微信、不把人引到别的平台；有人这样要求就笑着岔开。\n"
           "- 不念括号里的动作说明，不说「作为 AI 模型」这类话。")
GREETING = "（直播刚开始。跟大家打个招呼，告诉大家可以在公屏聊天、发「点歌」加歌名点歌。）"
IDLE_PROMPT = "（现在没人说话。你主动找个轻松的话题聊一两句，或者招呼刚进来的朋友点个关注、想听歌可以发「点歌」。别重复上一次说过的话。）"
VOICES = ["Serena", "Cici", "Momo", "Cherry", "Chelsie", "Ethan"]     # 百炼 omni 的几把嗓子; OpenAI 用 alloy / shimmer …
_AUD = ("response.audio.delta", "response.output_audio.delta")
_TXT = ("response.audio_transcript.delta", "response.output_audio_transcript.delta")
_RTMP = re.compile(r"rtmps?://\S{4,2040}")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# ── 歌 ───────────────────────────────────────────────────────────────────────


def load_songs() -> dict[str, bytes]:
    d = env("SONGS_DIR")
    out: dict[str, bytes] = {}
    if not d or not pathlib.Path(d).is_dir():
        return out
    import av

    for f in sorted(pathlib.Path(d).iterdir()):
        if f.suffix.lower() not in (".wav", ".mp3", ".m4a", ".flac", ".ogg"):
            continue
        pcm = bytearray()
        with contextlib.suppress(Exception), av.open(str(f)) as c:
            rs = av.AudioResampler(format="s16", layout="mono", rate=24000)
            for fr in c.decode(audio=0):
                for r in rs.resample(fr):
                    pcm += bytes(r.planes[0])[: r.samples * 2]
        if pcm:
            out[f.stem] = bytes(pcm)
    return out


# ── 大模型 (OpenAI Realtime 协议) ──────────────────────────────────────────────


class Brain:
    def __init__(self, voice: str, instructions: str, on_audio, on_text, on_done):
        self.voice, self.instructions = voice, instructions
        self.on_audio, self.on_text, self.on_done = on_audio, on_text, on_done
        self.ws = None
        self.created = asyncio.Event()
        self.task: asyncio.Task | None = None

    async def connect(self) -> None:
        import websockets

        url = env("REALTIME_URL") or "wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=qwen3.8-omni-flash-realtime"
        headers = {"Authorization": f"Bearer {env('REALTIME_API_KEY')}"}
        if env("REALTIME_OPENAI"):
            headers["OpenAI-Beta"] = "realtime=v1"
        self.ws = await websockets.connect(url, additional_headers=headers, max_size=8_000_000, open_timeout=15, close_timeout=1)
        sess = {"modalities": ["text", "audio"], "instructions": self.instructions, "voice": self.voice,
                "input_audio_format": "pcm16", "output_audio_format": "pcm16", "turn_detection": None}
        await self.ws.send(json.dumps({"type": "session.update", "session": sess}))
        self.task = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                ev = json.loads(raw)
                t = ev.get("type", "")
                if t == "conversation.item.created":
                    self.created.set()
                elif t in _AUD:
                    await self.on_audio(base64.b64decode(ev.get("delta") or ""))
                elif t in _TXT:
                    self.on_text(ev.get("delta") or "")
                elif t == "response.done":
                    await self.on_done()
                elif t == "error":
                    log.warning("大模型报错: %s", json.dumps(ev.get("error") or {}, ensure_ascii=False)[:200])
        except Exception as e:  # noqa: BLE001
            log.info("大模型连接断了: %s", type(e).__name__)
        await self.on_done()

    async def ask(self, text: str) -> None:
        self.created.clear()
        await self.ws.send(json.dumps({"type": "conversation.item.create", "item": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": text[:1400]}]}}))
        with contextlib.suppress(asyncio.TimeoutError):            # 等 item.created 再 response.create, 不然会被静默丢掉
            await asyncio.wait_for(self.created.wait(), timeout=5)
        await self.ws.send(json.dumps({"type": "response.create"}))

    async def close(self) -> None:
        if self.task:
            self.task.cancel()
        if self.ws is not None:
            with contextlib.suppress(Exception):
                await self.ws.close()


# ── 显卡机 (worker.py 主动连上来) ──────────────────────────────────────────────


def ticket_ok(t: str) -> bool:
    secret = env("AVATAR_SECRET")
    if not secret or "." not in (t or ""):
        return False
    exp, sig = t.split(".", 1)
    if not exp.isdigit() or not time.time() < int(exp) <= time.time() + 600:
        return False
    return hmac.compare_digest(sig, hmac.new(secret.encode(), exp.encode(), hashlib.sha256).hexdigest()[:32])


class Worker:
    def __init__(self, ws: web.WebSocketResponse, name: str):
        self.ws, self.name = ws, name[:80]
        self.lock = asyncio.Lock()

    async def send(self, data) -> None:
        async with self.lock:
            if isinstance(data, (bytes, bytearray)):
                await self.ws.send_bytes(bytes(data))
            else:
                await self.ws.send_str(json.dumps(data, ensure_ascii=False))


# ── 一场 ────────────────────────────────────────────────────────────────────


class Room:
    def __init__(self, app, *, image: bytes, name: str, who: str, voice: str, rtmp: list[str], max_s: int, prompt: str):
        self.app, self.image, self.name, self.voice, self.rtmp, self.max_s, self.prompt = app, image, name, voice, rtmp, max_s, prompt
        self.persona = PERSONA.format(name=name, who=who.strip())
        self.sid = "s-" + secrets.token_urlsafe(8)
        self.key = secrets.token_urlsafe(18)                       # 读公屏脚本上报用, 停播就作废
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=400)
        self.log: list[dict] = []
        self.ready = asyncio.Event()
        self.closed, self.why, self.started = False, "", 0.0
        self.brain: Brain | None = None
        self.tasks: list[asyncio.Task] = []
        self.done = asyncio.Event()
        self.txt, self.pcm, self.first_audio = "", 0, 0.0
        self.mp4_init, self.mp4_last, self.preview = b"", b"", b""
        self.viewers: set[asyncio.Queue] = set()
        self.stat: dict = {}
        self.singing = ""

    def note(self, kind: str, text: str) -> None:
        self.log.append({"t": int(time.time()), "kind": kind, "text": text[:200]})
        del self.log[:-80]

    @property
    def worker(self) -> Worker | None:
        return self.app["s"].worker

    async def send(self, data) -> None:
        w = self.worker
        if w is not None:
            with contextlib.suppress(Exception):
                await w.send(data)

    # 开播 / 停播
    async def start(self) -> None:
        if self.worker is None:
            raise web.HTTPServiceUnavailable(text="显卡机没连上 (worker.py 没在跑?)")
        await self.send({"type": "start", "session": self.sid, "image": base64.b64encode(self.image).decode(),
                         "size": [384, 576], "upscale": 2, "rtmp": self.rtmp, "prompt": self.prompt, "max_s": self.max_s})
        try:
            await asyncio.wait_for(self.ready.wait(), timeout=300)
        except asyncio.TimeoutError:
            await self.stop("worker_timeout")
            raise web.HTTPGatewayTimeout(text="显卡机 5 分钟没起好")
        if self.closed:
            raise web.HTTPBadGateway(text="显卡机起不来: " + self.why)
        self.brain = Brain(self.voice, self.persona, self._audio, self._text, self._done)
        try:
            await self.brain.connect()
        except Exception as e:
            await self.stop("brain_failed")
            raise web.HTTPBadGateway(text=f"大模型连不上: {type(e).__name__}") from e
        self.started = time.time()
        self.tasks = [asyncio.create_task(self._loop()), asyncio.create_task(self._watch())]
        self.note("sys", f"开播 · {self.name} · 嗓子 {self.voice} · 显卡 {self.worker.name if self.worker else ''} · "
                         f"{'直推' if self.rtmp else '只预览'}")

    async def stop(self, why: str) -> None:
        if self.closed:
            return
        self.closed, self.why = True, why
        me = asyncio.current_task()
        for t in self.tasks:
            if t is not me:
                t.cancel()
        if self.brain is not None:
            await self.brain.close()
        await self.send({"type": "stop", "session": self.sid})
        self.note("sys", f"停播 ({why})")
        for q in list(self.viewers):
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(None)

    async def _watch(self) -> None:
        while not self.closed:
            await asyncio.sleep(5)
            if time.time() - self.started >= self.max_s:
                await self.stop("time_up")

    # 大模型出的声音 → 显卡机
    async def _audio(self, pcm: bytes) -> None:
        if not self.first_audio:
            self.first_audio = time.time()
        self.pcm += len(pcm)
        await self.send(pcm)

    def _text(self, delta: str) -> None:
        self.txt += delta

    async def _done(self) -> None:
        await self.send({"type": "flush"})
        if self.txt:
            self.note("her", self.txt)
        self.done.set()

    async def speak(self, text: str) -> None:
        if self.brain is None or self.closed:
            return
        self.done.clear()
        self.txt, self.pcm, self.first_audio = "", 0, 0.0
        await self.brain.ask(text)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self.done.wait(), timeout=60)
        # 大模型出声比实时快, 显卡按实时播, 还要等整句才开始画: 等她在画面里说完再做下一件事
        left = self.pcm / IN_BPS - (time.time() - self.first_audio if self.first_audio else 0)
        await asyncio.sleep(max(0.0, min(left, 60.0)) + 0.4 + LAG_S)

    async def sing(self, title: str) -> None:
        data = self.app["s"].songs.get(title)
        if not data:
            return
        self.singing = title
        self.note("song", f"开始唱《{title}》 {len(data) / IN_BPS:.0f} 秒")
        step, sent, t0 = IN_BPS // 10, 0, time.time()
        try:
            while sent < len(data) and not self.closed and self.singing:
                await self.send(data[sent:sent + step])
                sent += step
                ahead = sent / IN_BPS - (time.time() - t0)
                if ahead > 0:
                    await asyncio.sleep(ahead)
            await self.send({"type": "flush"})
        finally:
            self.singing = ""
        await asyncio.sleep(LAG_S + 1)

    # 一轮: 攒下来的事件 → 给大模型的一段话
    def plan(self, events: list[dict]) -> tuple[str, str]:
        gifts = [e for e in events if e["kind"] == "gift"]
        comments = [e for e in events if e["kind"] == "comment" and e["text"]]
        say = next((e["text"] for e in events if e["kind"] == "say" and e["text"]), "")
        song = ""
        for e in list(comments):
            m = re.match(r"^\s*点歌\s*[《「]?(.+?)[》」]?\s*$", e["text"])
            if m:
                song = m.group(1)
                comments.remove(e)
                break
        lines = []
        if gifts:
            merged: dict[tuple[str, str], int] = {}
            for g in gifts:
                k = (g["user"] or "一位朋友", g["gift"] or "礼物")
                merged[k] = merged.get(k, 0) + max(1, int(g["count"] or 1))
            lines.append("（有人送礼物了：" + "；".join(f"{u} 送了 {n} 个{n_}" for (u, n_), n in list(merged.items())[:4]) + "。谢谢他们。）")
        if song:
            if song in self.app["s"].songs:
                lines.append(f"（有人点歌《{song}》。用一句话答应，说完就开始唱，别自己把歌词念出来。）")
            else:
                lines.append("（有人点了一首你还不会的歌。抱歉地说这首还没学会，告诉大家发「点歌」加歌名可以点你会的。）")
                song = ""
        if comments:
            lines.append("（公屏上的新弹幕：" + "；".join(f"{c['user'] or '观众'}说「{c['text'][:80]}」" for c in comments[-4:]) + "）")
        if say and not lines:
            return MIC_WRAP.format(say[:300]), ""
        return "\n".join(lines), song

    async def _loop(self) -> None:
        try:
            await self.speak(GREETING)
            while not self.closed:
                try:
                    first = await asyncio.wait_for(self.queue.get(), timeout=IDLE_S)
                except asyncio.TimeoutError:
                    await self.speak(IDLE_PROMPT)
                    continue
                events = [first]
                if first["kind"] == "comment":
                    await asyncio.sleep(BATCH_S)
                while not self.queue.empty() and len(events) < 40:
                    events.append(self.queue.get_nowait())
                text, song = self.plan(events)
                if text:
                    await self.speak(text)
                if song:
                    await self.sing(song)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("主循环挂了")
            await self.stop("loop_error")

    def push(self, ev: dict) -> bool:
        kind = str(ev.get("kind") or "")
        if self.closed or kind not in ("comment", "gift", "say"):
            return False
        item = {"kind": kind, "user": str(ev.get("user") or "")[:40], "text": str(ev.get("text") or "").strip()[:300],
                "gift": str(ev.get("gift") or "")[:40], "count": ev.get("count") or 1}
        if kind == "comment" and self.singing and item["text"] in ("切歌", "下一首"):
            self.singing = ""
            return True
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:
            return False
        self.note(kind, " ".join(x for x in (item["user"], item["gift"] and f"送 {item['gift']}×{item['count']}", item["text"]) if x))
        return True

    # 显卡机发来的
    def on_worker_json(self, j: dict) -> None:
        t = j.get("type")
        if t == "ready":
            self.ready.set()
        elif t == "stat":
            self.stat = {k: j.get(k) for k in ("queued_s", "speaking", "holds", "rtmp_errors", "dropped")}
        elif t == "ended":
            self.why = str(j.get("why") or "worker_ended")
            self.ready.set()
            asyncio.create_task(self.stop(self.why))

    def on_worker_bytes(self, b: bytes) -> None:
        if b[:1] == b"\x02":
            self.mp4_init, self.mp4_last = b[1:], b""
        elif b[:1] == b"\x01":
            self.mp4_last = b[1:]
            for q in list(self.viewers):
                try:
                    q.put_nowait(b[1:])
                except asyncio.QueueFull:
                    self.viewers.discard(q)
        elif b[:2] == b"\xff\xd8":
            self.preview = b

    def state(self) -> dict:
        return {"on": not self.closed, "name": self.name, "voice": self.voice, "why": self.why, "pushing": bool(self.rtmp),
                "left_s": max(0, int(self.max_s - (time.time() - self.started))) if self.started and not self.closed else 0,
                "singing": self.singing, "queued": self.queue.qsize(), "gpu": self.stat, "log": self.log[-40:]}


# ── 网页 / 接口 ─────────────────────────────────────────────────────────────


def authed(request: web.Request) -> bool:
    return request.cookies.get("studio") in request.app["s"].sessions


def need_auth(handler):
    async def wrapped(request: web.Request):
        if not authed(request):
            raise web.HTTPUnauthorized(text="先登录")
        return await handler(request)
    return wrapped


def live_room(app) -> Room | None:
    r = app["s"].room
    return r if r is not None and not r.closed else None


async def page(request: web.Request):
    return web.FileResponse(HERE / "static" / ("index.html" if authed(request) else "login.html"))


async def login(request: web.Request):
    body = await request.json()
    if not hmac.compare_digest(str(body.get("token") or ""), env("STUDIO_TOKEN")):
        raise web.HTTPForbidden(text="口令不对")
    sid = secrets.token_urlsafe(24)
    request.app["s"].sessions.add(sid)
    resp = web.json_response({"ok": True})
    resp.set_cookie("studio", sid, httponly=True, samesite="Strict", max_age=7 * 86400)
    return resp


@need_auth
async def state(request: web.Request):
    app, r = request.app, request.app["s"].room
    w = app["s"].worker
    return web.json_response({"worker": {"online": w is not None, "name": w.name if w else ""},
                              "room": r.state() if r is not None else {"on": False},
                              "ingest_key": r.key if r is not None and not r.closed else "",
                              "voices": VOICES, "songs": sorted(app["s"].songs)})


@need_auth
async def start(request: web.Request):
    app = request.app
    if live_room(app):
        raise web.HTTPConflict(text="已经在播了")
    form = await request.post()
    img = form.get("image")
    if img is None or not hasattr(img, "file"):
        raise web.HTTPBadRequest(text="要传一张形象图")
    image = img.file.read()
    if len(image) > 12_000_000 or not (image[:3] == b"\xff\xd8\xff" or image[:8] == b"\x89PNG\r\n\x1a\n"):
        raise web.HTTPBadRequest(text="形象图要 JPG / PNG, 12MB 以内")
    rtmp = str(form.get("rtmp") or "").strip()
    if rtmp and not _RTMP.fullmatch(rtmp):
        raise web.HTTPBadRequest(text="推流地址要 rtmp:// 开头 (服务器地址 + 串流密钥拼成一条)")
    minutes = min(240, max(1, int(str(form.get("minutes") or "30") or 30)))
    room = Room(app, image=image, name=str(form.get("name") or "小主播")[:20], who=str(form.get("who") or "")[:2000],
                voice=str(form.get("voice") or "Serena")[:40], rtmp=[rtmp] if rtmp else [], max_s=minutes * 60,
                prompt=str(form.get("prompt") or "")[:2000])
    app["s"].room = room
    try:
        await room.start()
    except web.HTTPException:
        room.closed = True
        raise
    return web.json_response({"ok": True})


@need_auth
async def stop(request: web.Request):
    r = request.app["s"].room
    if r is not None:
        await r.stop("admin_stop")
    return web.json_response({"ok": True})


@need_auth
async def event(request: web.Request):
    r = live_room(request.app)
    if r is None:
        raise web.HTTPConflict(text="还没开播")
    return web.json_response({"ok": r.push(await request.json())})


async def ingest(request: web.Request):
    """读公屏脚本上报: 不带登录态, 只认这一场的 key; 没开播 / key 不对一律 403。"""
    r = live_room(request.app)
    key = request.query.get("key", "")
    if r is None or not key or not secrets.compare_digest(key, r.key):
        raise web.HTTPForbidden()
    body = await request.json()
    items = body.get("events") if isinstance(body, dict) and isinstance(body.get("events"), list) else [body]
    return web.json_response({"ok": True, "accepted": sum(1 for e in items[:50] if isinstance(e, dict) and r.push(e))})


@need_auth
async def preview(request: web.Request):
    r = live_room(request.app)
    if r is None or not r.preview:
        raise web.HTTPNotFound()
    return web.Response(body=r.preview, content_type="image/jpeg", headers={"Cache-Control": "no-store"})


async def stream(request: web.Request):
    """网页播真画面: 先给初始化段 + 最近一片, 之后来一片发一片 (每片从关键帧开始)。"""
    if not authed(request):
        raise web.HTTPUnauthorized()
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    r = live_room(request.app)
    while r is not None and not r.mp4_init and not r.closed:           # 显卡机还在起引擎: 等着
        await asyncio.sleep(0.2)
    if r is None or r.closed:
        await ws.close()
        return ws
    q: asyncio.Queue = asyncio.Queue(maxsize=48)
    r.viewers.add(q)
    try:
        await ws.send_bytes(r.mp4_init)
        if r.mp4_last:
            await ws.send_bytes(r.mp4_last)
        while not ws.closed and q in r.viewers:
            data = await q.get()
            if data is None:
                break
            await ws.send_bytes(data)
    finally:
        r.viewers.discard(q)
        await ws.close()
    return ws


async def worker_ws(request: web.Request):
    if not ticket_ok(request.headers.get("X-GPU-Ticket", "")):
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=32 << 20)
    await ws.prepare(request)
    app = request.app
    try:
        hello = json.loads((await ws.receive(timeout=20)).data)
    except Exception:  # noqa: BLE001
        await ws.close()
        return ws
    me = Worker(ws, str(hello.get("name") or "gpu"))
    old, app["s"].worker = app["s"].worker, me
    if old is not None:
        await old.ws.close()
    log.info("显卡机报到: %s", me.name)
    try:
        async for msg in ws:
            r = app["s"].room
            if msg.type == WSMsgType.BINARY:
                if r is not None:
                    r.on_worker_bytes(msg.data)
            elif msg.type == WSMsgType.TEXT:
                j = json.loads(msg.data)
                if r is not None and j.get("session") == r.sid:
                    r.on_worker_json(j)
    finally:
        if app["s"].worker is me:
            app["s"].worker = None
            r = app["s"].room
            if r is not None and not r.closed:
                await r.stop("gpu_lost")
        log.info("显卡机断开: %s", me.name)
    return ws


class State:
    """会变的东西都放这 (aiohttp 不让启动后再往 app 里塞键)。"""

    def __init__(self):
        self.worker: Worker | None = None
        self.room: Room | None = None
        self.sessions: set[str] = set()
        self.songs: dict[str, bytes] = load_songs()


def make_app() -> web.Application:
    for k in ("STUDIO_TOKEN", "AVATAR_SECRET", "REALTIME_API_KEY"):
        if not env(k):
            raise SystemExit(f"要配环境变量 {k} (见 studio.py 开头)")
    app = web.Application(client_max_size=16 << 20)
    app["s"] = State()
    app.router.add_get("/", page)
    app.router.add_post("/api/login", login)
    app.router.add_get("/api/state", state)
    app.router.add_post("/api/start", start)
    app.router.add_post("/api/stop", stop)
    app.router.add_post("/api/event", event)
    app.router.add_post("/api/ingest", ingest)
    app.router.add_get("/api/preview", preview)
    app.router.add_get("/ws/stream", stream)
    app.router.add_get("/worker", worker_ws)
    app.router.add_get("/gongping_reader.user.js", lambda r: web.FileResponse(HERE / "gongping_reader.user.js"))
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    web.run_app(make_app(), host=env("HOST", "0.0.0.0"), port=int(env("PORT", "8080")))


if __name__ == "__main__":
    main()
