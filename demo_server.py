#!/usr/bin/env python3
"""最小示例服务端: 等 worker.py 来报到, 用一张图 + 一段音频开一场, 把回传的直播画面存成 MP4。

不接任何业务 (大模型、弹幕、礼物都没有), 只用来验证「显卡机 → 推流 / 回传」整条链路通不通, 也是接自己服务端时的协议参考。

  # 终端 1: 示例服务端
  python demo_server.py --secret s3cret --image portrait.png --audio speech.wav [--rtmp rtmp://…]
  # 终端 2: 显卡机上的 worker (同一台机器就连 127.0.0.1)
  AVATAR_SERVER_URL=ws://127.0.0.1:8765 AVATAR_SECRET=s3cret LOCAVATAR_BIN=… LOCAVATAR_MODELS=… python worker.py

结束后 out/ 里有: live.mp4 (worker 回传的分片 MP4 拼起来, 24 帧带声音)、preview_*.jpg (几张预览)。
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import pathlib
import time

import websockets

IN_RATE = 24000


def check_ticket(secret: str, ticket: str) -> bool:
    try:
        exp, sig = ticket.split(".", 1)
        if not exp.isdigit() or not time.time() < int(exp) <= time.time() + 600:
            return False
        want = hmac.new(secret.encode(), exp.encode(), hashlib.sha256).hexdigest()[:32]
        return hmac.compare_digest(sig, want)
    except ValueError:
        return False


def load_pcm24k(path: str) -> bytes:
    """任意音频 → 24kHz 单声道 16 位 PCM (worker 要的格式)。"""
    import av

    out = bytearray()
    with av.open(path) as f:
        rs = av.AudioResampler(format="s16", layout="mono", rate=IN_RATE)
        for frame in f.decode(audio=0):
            for r in rs.resample(frame):
                out += bytes(r.planes[0])[: r.samples * 2]
        for r in rs.resample(None):
            out += bytes(r.planes[0])[: r.samples * 2]
    return bytes(out)


async def run(args) -> None:
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pcm = load_pcm24k(args.audio)
    image = pathlib.Path(args.image).read_bytes()
    done = asyncio.get_running_loop().create_future()

    async def handler(ws):
        if not check_ticket(args.secret, ws.request.headers.get("X-GPU-Ticket", "")):
            await ws.close(code=4403)
            return
        hello = json.loads(await ws.recv())
        print("worker 报到:", hello.get("name"))
        ready, ended = asyncio.Event(), asyncio.Event()
        mp4 = bytearray()
        previews = 0

        async def reader():
            nonlocal previews
            async for m in ws:
                if isinstance(m, bytes):
                    if m[:1] in (b"\x01", b"\x02"):
                        mp4.extend(m[1:])
                    elif m[:2] == b"\xff\xd8":
                        previews += 1
                        if previews % 40 == 1:
                            (out / f"preview_{previews:04d}.jpg").write_bytes(m)
                    continue
                j = json.loads(m)
                if j.get("type") == "ready":
                    print(f"引擎就绪: {j['width']}x{j['height']}, 推流 {j.get('pushing', 0)} 路")
                    ready.set()
                elif j.get("type") == "stat":
                    print("  stat", {k: j.get(k) for k in ("queued_s", "speaking", "dropped", "live_dropped", "rtmp_errors")})
                elif j.get("type") == "ended":
                    print("结束:", j.get("why"))
                    ended.set()

        t = asyncio.create_task(reader())
        sid = f"demo-{int(time.time())}"
        await ws.send(json.dumps({"type": "start", "session": sid, "image": base64.b64encode(image).decode(),
                                  "size": args.size, "upscale": args.upscale, "rtmp": [args.rtmp] if args.rtmp else [],
                                  "prompt": args.prompt, "max_s": 600}))
        await asyncio.wait_for(ready.wait(), timeout=600)
        await asyncio.sleep(2)                                   # 先看两秒待机画面
        step = IN_RATE * 2 // 10                                 # 0.1 秒一包, 按 2 倍实时发 (大模型出声一般比实时快)
        for i in range(0, len(pcm), step):
            await ws.send(pcm[i:i + step])
            await asyncio.sleep(0.05)
        await ws.send(json.dumps({"type": "flush"}))
        await asyncio.sleep(len(pcm) / (IN_RATE * 2) + 4)        # 等她说完再多放几秒待机
        await ws.send(json.dumps({"type": "stop", "session": sid}))
        await asyncio.wait_for(ended.wait(), timeout=30)
        t.cancel()
        (out / "live.mp4").write_bytes(bytes(mp4))
        print(f"存好了: {out / 'live.mp4'} ({len(mp4) // 1024} KB), 预览 {previews} 张")
        if not done.done():
            done.set_result(None)

    host, port = args.listen.rsplit(":", 1)
    async with websockets.serve(handler, host, int(port), max_size=32 << 20):
        print(f"等 worker 来连: ws://{args.listen}")
        await done


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--listen", default="0.0.0.0:8765")
    ap.add_argument("--secret", required=True, help="和 worker 的 AVATAR_SECRET 一样")
    ap.add_argument("--image", required=True, help="形象图 (竖图, 最好 2:3)")
    ap.add_argument("--audio", required=True, help="她要说的话 (任意格式, 会转成 24k 单声道)")
    ap.add_argument("--rtmp", default="", help="可选: 推流地址")
    ap.add_argument("--size", type=int, nargs=2, default=[384, 576], help="引擎底图宽高 (32 的倍数)")
    ap.add_argument("--upscale", type=int, default=2, choices=[1, 2])
    ap.add_argument("--prompt", default="", help="外观描述 (二次元形象要写明画风; 空 = 引擎默认的写实直播)")
    ap.add_argument("--out", default="out")
    asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    main()
