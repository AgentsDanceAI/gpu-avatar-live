#!/usr/bin/env python3
"""gpu-avatar-live worker —— 把 locavatar 的单卡数字人引擎变成「能直播的数字人」。

两种引擎可选 (LOCAVATAR_ENGINE), 在 stdin / stdout 上说同一套协议, 本脚本其余部分一模一样:
  · s3 (默认) = Vidu S3 Avatar Mini, `vidu_generate --live-worker`;
  · h3        = SenseNova-Realita (基于 MiniMax H3), `h3_live_worker.py` 驱动 `h3_stream_daemon`。

跑在显卡机上。它主动用 WebSocket 连你的服务器报到; 服务器发一张形象图开一场, 再源源不断发「数字人要说的话」(PCM);
它切段交给引擎出画面, 没人说话时放待机画面, 段与段之间交叉淡化, 然后:
  · 推 RTMP (可以直接填抖音 / B 站 / 视频号的推流地址);
  · 回传分片 MP4 (24 帧带声音), 网页用 MediaSource 直接播;
  · 回传每秒 4 张 JPEG 预览 (浏览器不支持 MediaSource 时用)。

  你的服务器 ──WS (PCM / 指令)──▶ 本机 (这个脚本) ──stdin──▶ vidu_generate --live-worker
                                        │◀──stdout (RGB 帧 + 48k 声音)──┘
                                        ├── RTMP ──▶ 直播平台
                                        └── 分片 MP4 / 预览 JPEG ──WS──▶ 你的服务器 ──▶ 网页

为什么是显卡机主动连服务器: 很多算力平台开对外端口要额外认证 (比如 AutoDL 的自定义服务要实名), 主动连出去不用开任何端口,
机器重启后脚本自己重连。鉴权: 票 = 「到期秒.HMAC-SHA256(密钥, 到期秒)[:32]」放在请求头 X-GPU-Ticket, 5 分钟有效。

协议 (文字帧都是 JSON):
  本机 → 服务器   {"type":"hello","name":"显卡名 · 引擎名","engine":"s3"|"h3","v":2}   连上就报到 (v2 起形象图可以走 image_url)
                  {"type":"ready","session","width","height","pushing","motion"} 引擎起好、待机画面备好, 可以说话了
                  {"type":"stat","session","queued_s","speaking","rtmp_errors","dropped","live_dropped","holds"}   每 2 秒一次
                  {"type":"ended","session","why"}                     这一场结束 (停播 / 出错 / 到上限)
                  二进制 = 预览 JPEG (0xFF 开头); 或 1 字节类型 + 分片 MP4 (0x02 初始化段 / 0x01 分片, 每片从关键帧开始)
  服务器 → 本机   {"type":"start","session","image"(base64) 或 "image_url","size":[w,h],"upscale","rtmp":[…],"prompt","overlay","max_s"}
                  image_url = 相对 AVATAR_SERVER_URL 的地址 (例 "image/s-xxx" → https://域名/worker/image/s-xxx), 带 X-GPU-Ticket 用 HTTPS 取。
                  大图塞进一条 WebSocket 消息 (几百 KB) 在有的网络里会卡住送不到, 所以 v2 起服务器只发地址。
                  二进制 = 24kHz 单声道 16 位 PCM (数字人要说的话)
                  {"type":"flush"}       一句说完了: 攒着的声音马上拿去渲染
                  {"type":"interrupt"}   打断: 丢掉没播的
                  {"type":"motion","text":"英文动作描述","seconds":3,"next":false}   换动作 (只有 h3): 正在说话就用在下一段话上,
                                         没在说话就单独画一段不出声的动作片段; "next":true = 只用在接下来那句话上 (大模型马上要说的,
                                         比如打招呼时挥手), 不单独画; ready 里 "motion":true 才支持
                  {"type":"stop","session"}

声音怎么切: 引擎一次吃一个 1–12 秒 (0.5 秒一档) 的音频文件, 整段先过主干再一窗一窗出画面, 所以不能边收边画。
  · 服务器发 flush (一句说完) 或 1.2 秒没新声音 = 这句完了, 整句交给引擎, 只有这一段末尾补静音;
  · 句子中间要切 (攒到 8 秒 / 屏上快播空 / 空着等了 2.5 秒) 只切在 0.5 秒整数倍里最安静的点, 不补静音 (补了就是说到一半停一下);
  · H3 换一种切法 (每段请求有约 1.5 秒首帧开销, 只快 1.15 倍, 碎段追不上): 引擎在画时不切, 一空下来把攒着的一次取走,
    一段最长 16 秒。模拟 H3 速度、声音按 2 倍实时进来: 25 秒一句只被拉长 0.8–1.8 秒 (按 S3 的切法是 3.2 秒)。
  · 屏上还能放多久 = 已排上的 + 正在画的 − 还要画多久; 不够下一段出第一窗就先画攒到的, 不让画面停住干等。
  说话和待机之间、段与段之间都做 5 帧交叉淡化; 待机画面 = 开场时用两个种子各生成 3 秒安静片段, 首尾淡化接成一圈。
  实测 (RTX PRO 6000): 声音按 2 倍实时进来, 8 秒 + 30 秒两句只停住 1 帧; 按 1 倍实时进来也只停住 1 帧 (切得更碎)。

用法 (Vidu S3):
  AVATAR_SERVER_URL=wss://your.server/gpu/worker AVATAR_SECRET=… \
  LOCAVATAR_BIN=/path/to/locavatar/build-sm120/bin/vidu_generate \
  LOCAVATAR_MODELS=/path/to/models/avatar-mini-int4 \
  python worker.py
用法 (SenseNova-Realita H3):
  AVATAR_SERVER_URL=… AVATAR_SECRET=… LOCAVATAR_ENGINE=h3 \
  LOCAVATAR_SRC=/path/to/locavatar \
  LOCAVATAR_BIN=/path/to/locavatar/build-sm120a-h3/bin/h3_stream_daemon \
  LOCAVATAR_MODELS=/path/to/models/h3-realtime \
  H3_VAE=fast8 \
  python worker.py
依赖: websockets, numpy, av (PyAV, 带 libx264 / aac), pillow; 中文角标要装中文字体 (fonts-wqy-microhei)。
  H3 另要 torch 和 tokenizers==0.22.2 (1.0 改了接口, h3_live_worker.py 跑不起来)。底图宽高都要是 32 的倍数。
本地试跑用同目录的 demo_server.py。

⚠️ 许可: 本脚本 MIT。但它驱动的 locavatar 引擎和模型权重有它们自己的许可, 用之前自己读一遍原文:
   · Vidu S3 社区许可: 美国 / 英国 / 欧盟 / 韩国不在授权范围; 商用要在界面上显著标注「Vidu S3」
     (推出去的画面默认带「AI 生成 · Powered by Vidu S3」角标); 年收入超过 100 万美元要另找授权方签。
   · MiniMax H3 许可 (SenseNova-Realita 权重): 同样排除欧盟 / 英国 / 韩国 / 美国; 产品上要写「Powered by MiniMax H3」、
     界面上显著显示「MiniMax H3」(选 h3 时角标默认就是「AI 生成 · Powered by MiniMax H3」); 年收入超过 2000 万美元要先拿书面授权;
     对外发布的生成内容要标明是机器生成。
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import io
import json
import logging
import os
import pathlib
import queue
import re
import shutil
import signal
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("gpu-avatar")

FPS = 24
OUT_RATE = 48000                     # 引擎吐的声音: 48k 立体声 16 位, 每帧 2000 个采样
FRAME_SAMPLES = OUT_RATE // FPS
FRAME_PCM_BYTES = FRAME_SAMPLES * 4
SILENT = bytes(FRAME_PCM_BYTES)
IN_RATE = 24000                      # 服务器发来的: 24k 单声道 16 位
IN_BPS = IN_RATE * 2
XFADE = 5                            # 交叉淡化帧数
LEAD = 4                             # 新片段比「现在」晚几帧上屏 (给编码 / 推流一点余量)
IDLE_SEEDS = (43, 44)
IDLE_S = 3.0
# 切段 (早先的版本攒满 3 / 6 秒就硬切, 切在句子中间还补静音到 0.5 秒整数倍 ——
# 一句话说到一半停一下; 声音进来得慢时第二段还没攒够第一段就播完了, 画面停住干等)。现在:
#   · 一句话说完 (服务器发 flush) 或 1.2 秒没新声音 = 这句完了, 整句交给引擎, 只有这一段末尾补静音;
#   · 句子中间要切 (攒到一段的上限, 或屏上快播空了) 只切在 0.5 秒整数倍、挑最安静的那个点, 不补静音;
#   · 屏上快播空了 (已排上的 + 正在画的, 减去下一段出第一窗要的时间, 不到 SAFETY_S) 就把攒到的先画, 不让画面停住。
GAP_FLUSH_S = 1.2
# 一段最长 / 快播空时最少攒多少 / 屏上空着等多久先画: 按引擎分, 见 EngineSpec.max_seg_s 等
SAFETY_S = 0.5
HEAD_S = float(os.environ.get("HEAD_S") or 1.5)   # S3 屏上空着时先画的开头最长几秒 (对话要快: 12-18 他要 1~2 秒有反应)
# 速度 / 首窗按底图尺寸估初值, 开播后按实测改 (EngineSpec.speed_at / Engine.speed)。
# ⚠️ 早先写死成 384×576 的值 (S3 实时的 1.8 倍): 有人用底图 480×800 (放大到 960×1600) 开播, 实际只有 1.1–1.3 倍,
#    切段按 1.8 倍算偏晚, 说话时屏上画面放空、停住。
REF_PX = 384 * 576                   # speed / first_window_s 是在这个底图尺寸下量的
MEASURE_SAFETY = 0.9                 # 实测速度打九折再用
# 码率按画面像素数放大 (768×1152 = 推流 3 Mbps / 网页 2 Mbps); 环境变量 PUSH_KBPS / PREVIEW_KBPS 可直接指定。
# 早先写死 3 / 2 Mbps: 960×1600 每个像素分到的码率只有 768×1152 的六成, 头发、衣服花纹发糊。
REF_OUT_PX = 768 * 1152
PUSH_BPS = (3_000_000, 1_500_000, 8_000_000)        # (768×1152 时, 最低, 最高)
PREVIEW_BPS = (2_000_000, 1_000_000, 5_000_000)
PREVIEW_EVERY = 6                   # 每 6 帧发一张预览 (每秒 4 张)
PREVIEW_W = 360
HARD_MAX_S = 4 * 3600                # 服务器那边有每场上限; 这里再兜一道, 防止服务器断了以后一直推
TICKET_TTL_S = 300


def ticket(secret: str, now: float | None = None) -> str:
    exp = int((time.time() if now is None else now) + TICKET_TTL_S)
    return f"{exp}.{hmac.new(secret.encode(), str(exp).encode(), hashlib.sha256).hexdigest()[:32]}"


def fetch_image(ws_url: str, rel: str, secret: str) -> bytes:
    """服务器发来的 image_url (相对 AVATAR_SERVER_URL) → 用 HTTPS 取形象图。wss://域名/worker + image/s-x → https://域名/worker/image/s-x"""
    u = urllib.parse.urlsplit(ws_url)
    base = urllib.parse.urlunsplit(("https" if u.scheme == "wss" else "http", u.netloc, u.path.rstrip("/") + "/", "", ""))
    url = urllib.parse.urljoin(base, rel)
    if urllib.parse.urlsplit(url).netloc != u.netloc:
        raise RuntimeError("image_url 指到别的域名了")
    # 分段取 (每段 32KB, 各自 15 秒超时、重试 4 次): 大一点的回包经 Cloudflare 往国内下行会卡住, 小段稳。
    # 服务器不认 Range (回 200) 就整个收下。
    out, total, chunk = bytearray(), None, 32 << 10
    while total is None or len(out) < total:
        for i in range(4):
            try:
                req = urllib.request.Request(url, headers={"X-GPU-Ticket": ticket(secret), "User-Agent": "gpu-avatar-live-worker",
                                                           "Range": f"bytes={len(out)}-{len(out) + chunk - 1}"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    if r.status == 200:
                        return r.read(24 << 20)
                    data = r.read(chunk + 1)
                    total = int(str(r.headers.get("Content-Range") or "").rsplit("/", 1)[-1])
                break
            except Exception as e:  # noqa: BLE001
                if i == 3:
                    raise
                log.info("取形象图第 %d KB 处重试: %s", len(out) >> 10, e)
                time.sleep(1 + i)
        if not data:
            raise RuntimeError("形象图取到一半是空的")
        out += data
    return bytes(out)


def blend(a: np.ndarray, b: np.ndarray, w: float) -> np.ndarray:
    """a → b, w = b 的权重。"""
    return (a.astype(np.float32) * (1 - w) + b.astype(np.float32) * w).round().astype(np.uint8)


def pad_seconds(n_bytes: int) -> float:
    """这段声音交给引擎时的时长: 补到 0.5 秒的整数倍, 至少 1 秒。"""
    s = n_bytes / IN_BPS
    return max(1.0, -(-s // 0.5) * 0.5)


def bitrate_for(w: int, h: int, spec: tuple[int, int, int], env: str) -> int:
    """按输出像素数放大码率 (spec = 768×1152 时的码率, 最低, 最高); 环境变量 (单位 kbps) 优先。"""
    with contextlib.suppress(ValueError):
        if os.environ.get(env):
            return int(float(os.environ[env]) * 1000)
    base, lo, hi = spec
    return int(min(hi, max(lo, base * w * h / REF_OUT_PX)) // 100_000 * 100_000)


def write_wav(path: pathlib.Path, pcm: bytes, seconds: float) -> None:
    need = int(seconds * IN_BPS)
    data = pcm[:need] + bytes(max(0, need - len(pcm)))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(IN_RATE)
        w.writeframes(data)


# ── 引擎 (两种, 协议一样: vidu_generate --live-worker / h3_live_worker.py) ─────────────


@dataclass(frozen=True)
class EngineSpec:
    """用哪个模型出画面。两种引擎在 stdin / stdout 上说的是同一套协议 (ready / frames / done / cancelled),
    只是起法、速度、许可证要求的角标不一样。"""
    kind: str                    # s3 = Vidu S3 Avatar Mini; h3 = SenseNova-Realita (基于 MiniMax H3)
    binary: str                  # s3: vidu_generate; h3: h3_stream_daemon
    models: str                  # s3: models/avatar-mini-int4; h3: models/h3-realtime
    src: str = "locavatar"       # h3: locavatar 源码目录 (要用里面的 engines/nvidia/h3/scripts/h3_live_worker.py)
    vae: str = "fast8"           # h3: fast8 (最快) / sol24 (更清楚, 慢 4–7%)
    python: str = sys.executable  # h3: 跑 h3_live_worker.py 的 Python (要 torch / pillow / numpy / tokenizers==0.22.2)

    @property
    def label(self) -> str:
        return "SenseNova-Realita H3" if self.kind == "h3" else "Vidu S3"

    @property
    def overlay(self) -> str:
        # 两家许可证都要求在产品上标出模型名: Vidu S3 社区许可要显著标注「Vidu S3」;
        # MiniMax H3 许可要写「Powered by MiniMax H3」, 并在界面上显著显示「MiniMax H3」。
        return "AI 生成 · Powered by MiniMax H3" if self.kind == "h3" else "AI 生成 · Powered by Vidu S3"

    @property
    def speed(self) -> float:
        """引擎出帧是实时的几倍, 留了余量。RTX PRO 6000 上 384×576 放大 2 倍: S3 约 2 倍; H3 约 1.15 倍。
        这是底图 384×576 (REF_PX) 的值; 别的尺寸按 speed_at() 估初值, 开播后 Engine 再按实测改 (见 Engine.speed)。"""
        return 1.1 if self.kind == "h3" else 1.8

    @property
    def px_k(self) -> float:
        """底图像素多了以后慢多少: 速度 ∝ (像素数)^-k。RTX PRO 6000 实测 (都放大 2 倍):
        S3 底图 384×576 / 384×640 / 480×800 / 512×864 = 49.8 / 45.1 / 31.7 / 27.0 fps → k ≈ 0.85;
        H3 底图 384×576 / 480×640 = 实时的 1.15 / 1.06 倍 → k ≈ 0.25。"""
        return 0.25 if self.kind == "h3" else 0.85

    def speed_at(self, px: int) -> float:
        """按底图像素数估的速度 (开播前的初值; 例: S3 底图 480×800 ≈ 1.13 倍, 384×576 = 1.8 倍)。"""
        return self.speed * (REF_PX / max(px, 1)) ** self.px_k

    def first_window_at(self, seconds: float, px: int) -> float:
        """按底图像素数估的首窗时间 (开播前的初值): 底图越大越慢, 和 speed_at 同一个比例。"""
        return self.first_window_s(seconds) * (max(px, 1) / REF_PX) ** self.px_k

    # 切段 (说明见文件头「声音怎么切」)。S3 比实时快约 2 倍, 碎一点也追得上; H3 每段请求都有约 1.5 秒的首帧开销, 又只快 1.15 倍,
    # 段切碎了就追不上 (粗算一段要 11 秒以上才抵得掉开销), 所以 H3 尽量整句交、长段交: 它是流式出的, 不受 S3 那个 12 秒上限。
    @property
    def max_seg_s(self) -> float:      # 一段最长多少秒 (攒到就切)
        return 16.0 if self.kind == "h3" else 8.0

    @property
    def min_seg_s(self) -> float:      # 屏上快播空时, 至少攒多少秒才切
        return 6.0 if self.kind == "h3" else 1.5

    @property
    def idle_start_s(self) -> float:   # 屏上空着、这句还没说完: 等多久就先画攒到的
        return float(os.environ.get("IDLE_START_S") or (2.5 if self.kind == "h3" else 0.0))

    @property
    def pull(self) -> bool:
        """H3 用「引擎空了再取」: 引擎在画时不切, 一空下来把攒着的一次取走 (段越少, 首帧开销越少)。S3 照旧按屏上余量提前切。"""
        return self.kind == "h3"

    def first_window_s(self, seconds: float) -> float:
        """一段声音交给引擎后多久出第一窗。S3 整段先过主干 (约 0.17 秒/秒) 再出画面; H3 按 17 帧一块流式出, 跟段长关系不大,
        实测首帧 1.4–1.9 秒。"""
        return 1.6 if self.kind == "h3" else 0.3 + 0.17 * seconds

    @property
    def h3_scripts(self) -> pathlib.Path:
        return pathlib.Path(self.src) / "engines/nvidia/h3/scripts"

    def motion_prompt(self, action: str, quiet: bool) -> str:
        """SenseNova-Realita 的分段动作提示词 (和它官方的 motion prompt 同一种写法), action 是一句英文动作描述。"""
        action = action.strip().rstrip(".")
        if quiet:
            return ("[Shot 1] Static Shot. Unedited raw camera feed in silence. "
                    f"<Subject 1> {action}, then returns to a relaxed pose, strictly keeping all clothing, headwear, veils, "
                    "and accessories intact, with a gently closed mouth and natural breathing.")
        return ("[Shot 1] Static Shot. Unedited raw camera feed. "
                f"<Subject 1> {action} while speaking, strictly keeping all clothing, headwear, veils, and accessories intact, "
                "with accurate lip-sync matching <Audio 1>.")

    def h3_motion_script(self, out: pathlib.Path) -> pathlib.Path | None:
        """locavatar 的 h3_live_worker.py 每段请求只用两句固定的动作提示词 (说话 / 待机)。在本机现场抄一份、只改一行,
        让请求里的 "motion" 字段能换掉它。不往仓库里放改过的副本 (locavatar 不是 MIT)。上游那行变了就返回 None, 照常用原版。"""
        src = self.h3_scripts / "h3_live_worker.py"
        marker = "active_motion = idle_motion_prompt if quiet else motion_prompt"
        try:
            text = src.read_text(encoding="utf-8")
        except OSError:
            return None
        if text.count(marker) != 1:
            return None
        patched = text.replace(marker, 'active_motion = str(req.get("motion") or "").strip() or (idle_motion_prompt if quiet else motion_prompt)')
        dst = out / "h3_live_worker_motion.py"
        out.mkdir(parents=True, exist_ok=True)
        dst.write_text("# 由 gpu-avatar-live 的 worker.py 从 locavatar 的 h3_live_worker.py 生成, 只改了一行: "
                       "每段请求可以带 \"motion\" 换动作提示词。\n" + patched, encoding="utf-8")
        return dst

    def command(self, image: pathlib.Path, w: int, h: int, upscale: int, prompt: str, out: pathlib.Path,
                script: pathlib.Path | None = None) -> list[str]:
        if w % 32 or h % 32:
            raise ValueError(f"底图宽高要是 32 的倍数, 收到 {w}x{h}")
        sr = ["--nanovsr", f"{self.models}/upscale_models/nanovsr_644k_x4.safetensors", "--upscale", "2"] if upscale == 2 else []
        if self.kind == "h3":
            script = script or self.h3_scripts / "h3_live_worker.py"
            cmd = [self.python, str(script), "--live-worker", "--model-root", self.models, "--image", str(image),
                   "--avatar-size", str(w), str(h), "--output", str(out), "--daemon-bin", self.binary, "--h3-vae", self.vae]
            if self.vae != "fast8":
                cmd += ["--force-vae"]
            return cmd + sr                  # H3 固定用 SenseNova-Realita 官方的结构化提示词, 不收自定义 prompt
        cmd = [self.binary, "--live-worker", "--model-root", self.models, "--image", str(image),
               "--avatar-size", str(w), str(h), "--output", str(out),
               "--cache-backbone-nvfp4", "--cache-refiner-nvfp4", "--cache-text-bf16", "--sage-attention", "all"] + sr
        return cmd + (["--prompt", prompt] if prompt else [])


# S3 的动作 (key 和开播台的动作表一致)。要打过「每段换动作」补丁的 vidu_generate (认环境变量 LOCAVATAR_LIVE_ACTIONS,
# 开播时把这些描述和两条基础提示词一起编码, 每段请求带 "action": 下标); 没打补丁的引擎就没有动作, 跟原来一样。
# 12-18 实测: 外观描述里写「举右手挥手」, S3 开源版会边说边举右手挥 —— 它认动作文字。大的手臂动作做得出来, 胸前的小手势做不出来,
# 所以描述都写成「把手举到脸旁 / 举高」这种大动作。
S3_ACTIONS = {
    "right": "raises her right hand high with the palm open toward the camera",
    "left": "raises her left hand high with the palm open toward the camera",
    "bigheart": "raises both arms above her head and forms a big heart shape with them",
    "heart": "raises both hands up beside her cheek and forms a clear heart shape with her fingers",
    "wave": "raises her right hand high above her shoulder and waves it widely from side to side",
    "kiss": "raises her right hand to her lips, kisses her fingers and then sweeps the hand out toward the camera",
    "thumb": "raises her right hand up next to her face with a big, clear thumbs-up",
    "clap": "raises both hands in front of her chest and claps them together several times",
    "bow": "puts her palms together and gives a small grateful bow",
    "wink": "winks playfully at the camera",
    "shy": "covers her mouth with one hand and giggles shyly",
    "cheers": "raises her right hand high holding a small glass, as if making a toast",
    "sway": "sways her body gently from side to side to the rhythm",
    "nod": "nods her head a few times",
    "shake": "shakes her head gently",
    "salute": "raises her right hand to her forehead in a crisp salute",
    "spin": "slowly turns around on the spot in a full circle, then faces the camera again",
}
S3_ACTION_KEYS = list(S3_ACTIONS)


def engine_from_env(kind: str = "") -> EngineSpec:
    # Preserve the original single-engine configuration. An alternate engine
    # must use its own paths, never the default engine's executable or weights.
    default = (os.environ.get("LOCAVATAR_ENGINE") or "s3").strip().lower()
    kind = kind or default
    if kind not in ("s3", "h3"):
        raise SystemExit(f"LOCAVATAR_ENGINE 只能是 s3 或 h3, 收到 {kind!r}")
    def path(key):
        return os.getenv(f"LOCAVATAR_{kind.upper()}_{key}") or (os.getenv("LOCAVATAR_" + key) if kind == default else None)

    if kind == "h3":
        vae = (os.environ.get("H3_VAE") or "fast8").strip().lower()
        if vae not in ("fast8", "sol24", "full"):
            raise SystemExit(f"H3_VAE 只能是 fast8 / sol24 / full, 收到 {vae!r}")
        return EngineSpec("h3", path("BIN") or "locavatar/build-sm120a-h3/bin/h3_stream_daemon",
                          path("MODELS") or "models/h3-realtime",
                          src=os.environ.get("LOCAVATAR_SRC") or "locavatar", vae=vae,
                          python=os.environ.get("LOCAVATAR_PYTHON") or sys.executable)
    return EngineSpec("s3", path("BIN") or "locavatar/build-sm120/bin/vidu_generate",
                      path("MODELS") or "models/avatar-mini-int4")


def available_engines(default: EngineSpec) -> dict[str, EngineSpec]:
    specs = {default.kind: default}
    other = "s3" if default.kind == "h3" else "h3"
    if not all(os.getenv(f"LOCAVATAR_{other.upper()}_{key}") for key in ("BIN", "MODELS")):
        return specs
    spec = engine_from_env(other)
    if (os.access(spec.binary, os.X_OK) and pathlib.Path(spec.binary).is_file()
            and pathlib.Path(spec.models).is_dir()
            and (other != "h3" or (spec.h3_scripts / "h3_live_worker.py").is_file())):
        specs[other] = spec
    else:
        log.warning("附加模型 %s 路径无效，仅启用默认模型", other)
    return specs


class Engine:
    def __init__(self, spec: EngineSpec, work: pathlib.Path):
        self.spec, self.work = spec, work
        self.proc: asyncio.subprocess.Process | None = None
        self.motion = False                  # 这台引擎能不能每段换动作 (h3 且副本生成成功)
        self.width = self.height = 0
        self.req = 0
        self.lock = asyncio.Lock()
        self.px = REF_PX                     # 这一场的底图像素数
        self.steady: Steady | None = None    # 待机片段画好后设上: 之后出的每一窗都拉回同一个亮度 / 颜色
        self.measured: float | None = None   # S3 实测: 每秒画出几秒画面 (含首窗)
        self.first_ratio: float | None = None  # 实测首窗 / 估的首窗

    @property
    def speed(self) -> float:
        """出帧是实时的几倍 —— S3 量到过就用实测 (打九折), 没量到用按尺寸估的初值。"""
        if self.measured is not None:
            return min(4.0, max(0.5, self.measured * MEASURE_SAFETY))
        return self.spec.speed_at(self.px)

    def first_window_s(self, seconds: float) -> float:
        """一段交给引擎以后多久出第一窗 —— 按尺寸估, 量到过就按实测比例修正。"""
        est = self.spec.first_window_at(seconds, self.px)
        return est * min(4.0, max(0.5, self.first_ratio)) if self.first_ratio is not None else est

    def _measure(self, seconds: float, latency: float, frames: int, total: float) -> None:
        """一段画完记一笔 (滑动平均): 速度 = 画出的秒数 / 交出去到画完的总时间 (含首窗, 和 spec.speed 同一个口径)。
        只有 S3 按实测改: H3 每段都有约 1.5 秒首帧开销, 总时间口径算出来远低于它的 1.1, 它的切法 (引擎空了再取) 已在真卡上调好,
        改了反而切得更碎; H3 只记日志。第一段带暖机不算; 太短的段量不准也不算。"""
        if self.req <= 1 or seconds < 1.5 or frames < FPS or total <= 0.2:
            return
        sp = frames / FPS / total
        ratio = latency / max(0.05, self.spec.first_window_at(seconds, self.px))
        if self.spec.kind == "s3":
            self.measured = sp if self.measured is None else 0.5 * self.measured + 0.5 * sp
            self.first_ratio = ratio if self.first_ratio is None else 0.5 * self.first_ratio + 0.5 * ratio
        log.info("引擎实测: 实时的 %.2f 倍 (切段按 %.2f), 首窗 %.2f 秒 (估 %.2f)",
                 sp, self.speed, latency, self.spec.first_window_at(seconds, self.px))

    def _s3_has_actions(self) -> bool:
        """这个 vidu_generate 打没打过「每段换动作」补丁 (二进制里有没有那个环境变量名)。"""
        try:
            return b"LOCAVATAR_LIVE_ACTIONS" in pathlib.Path(self.spec.binary).read_bytes()
        except OSError:
            return False

    async def start(self, image: pathlib.Path, w: int, h: int, upscale: int, prompt: str) -> None:
        self.px, self.measured, self.first_ratio = w * h, None, None
        log.info("底图 %dx%d: 按尺寸估 %s 出帧是实时的 %.2f 倍", w, h, self.spec.label, self.spec.speed_at(self.px))
        nv = self._torch_nvidia()
        env = {**os.environ, "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True", "OMP_NUM_THREADS": "12"}
        if nv:
            libs = [str(nv / p) for p in ("cudnn/lib", "cuda_nvrtc/lib", "nvjitlink/lib")] + [str(nv.parent / "torch/lib")]
            env["LD_LIBRARY_PATH"] = ":".join(libs + [env.get("LD_LIBRARY_PATH", "")]).rstrip(":")
        script = self.spec.h3_motion_script(self.work / "h3") if self.spec.kind == "h3" else None
        self.motion = script is not None
        if self.spec.kind == "s3" and os.environ.get("S3_ACTIONS", "1") != "0" and self._s3_has_actions():
            path = self.work / "actions.json"
            path.write_text(json.dumps([S3_ACTIONS[k] for k in S3_ACTION_KEYS]))
            env["LOCAVATAR_LIVE_ACTIONS"] = str(path)
            self.motion = True
        if self.spec.kind == "h3":
            if script is None:
                log.warning("h3_live_worker.py 里没找到要改的那一行 (上游改过?), 用原版, 这一场换不了动作")
            # 副本放在工作目录里, 它要 import 的 h3_bundle / h3_run 等还在 locavatar 原目录
            env["PYTHONPATH"] = ":".join([str(self.spec.h3_scripts), env.get("PYTHONPATH", "")]).rstrip(":")
        cmd = self.spec.command(image, w, h, upscale, prompt, self.work / "engine", script)
        errlog = open(self.work / "engine.log", "ab", buffering=0)  # noqa: SIM115  跟着进程活
        self.proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                         stderr=errlog, env=env, limit=1 << 20,
                                                         start_new_session=True)   # 自成一个进程组, 关的时候连子进程一起杀
        ready = await asyncio.wait_for(self._message(), timeout=300)
        if ready.get("event") != "ready" or ready.get("fps") != FPS:
            raise RuntimeError(f"engine not ready: {str(ready)[:200]}")
        self.width, self.height = int(ready["width"]), int(ready["height"])

    @staticmethod
    def _torch_nvidia() -> pathlib.Path | None:
        with contextlib.suppress(Exception):
            import importlib.util
            spec = importlib.util.find_spec("torch")
            if spec and spec.origin:
                p = pathlib.Path(spec.origin).parent.parent / "nvidia"
                return p if p.is_dir() else None
        return None

    async def _message(self) -> dict:
        assert self.proc is not None and self.proc.stdout is not None
        line = await self.proc.stdout.readline()
        if not line:
            raise RuntimeError("engine exited (see engine.log)")
        return json.loads(line)

    async def render(self, seconds: float, audio: pathlib.Path | None, seed: int, on_window, motion: str = "") -> str:
        """渲染一段; 每出一窗调 on_window(list[(rgb ndarray, pcm bytes)])。返回 done / cancelled。
        motion = 英文动作描述 (只有 self.motion 为真时才带上)。"""
        async with self.lock:
            assert self.proc is not None and self.proc.stdin is not None and self.proc.stdout is not None
            self.req += 1
            req = {"id": self.req, "duration": seconds, "quiet": audio is None, "seed": seed}
            if audio is not None:
                req["audio"] = str(audio)
            if motion and self.motion:
                if self.spec.kind == "h3":
                    req["motion"] = self.spec.motion_prompt(motion, quiet=audio is None)
                elif motion in S3_ACTIONS:
                    req["action"] = S3_ACTION_KEYS.index(motion)
            self.proc.stdin.write((json.dumps(req) + "\n").encode())
            await self.proc.stdin.drain()
            frame_bytes = self.width * self.height * 3
            t0, latency, got = time.monotonic(), None, 0   # 量速度用
            while True:
                m = await self._message()
                ev = m.get("event")
                if ev in ("done", "cancelled"):
                    if ev == "done" and latency is not None:
                        self._measure(seconds, latency, got, time.monotonic() - t0)
                    return ev
                if ev == "error":
                    raise RuntimeError(str(m.get("message"))[:200])
                if ev != "frames":
                    continue
                n = int(m["count"])
                if latency is None:
                    latency = time.monotonic() - t0
                if m["rgb_bytes"] != n * frame_bytes or m["pcm_bytes"] != n * FRAME_PCM_BYTES:
                    raise RuntimeError("bad media window")
                rgb = await self.proc.stdout.readexactly(m["rgb_bytes"])
                pcm = await self.proc.stdout.readexactly(m["pcm_bytes"])
                arr = np.frombuffer(rgb, dtype=np.uint8).reshape(n, self.height, self.width, 3)
                if self.steady is not None:                 # 亮度 / 颜色拉回原图 (见 Steady), 放线程里做, 别卡住出帧的时钟
                    arr = await asyncio.to_thread(self.steady.batch, arr)
                on_window([(arr[i], pcm[i * FRAME_PCM_BYTES:(i + 1) * FRAME_PCM_BYTES]) for i in range(n)])
                got += n

    def cancel(self) -> None:
        if self.proc is not None and self.proc.stdin is not None and self.proc.returncode is None:
            with contextlib.suppress(Exception):
                self.proc.stdin.write((json.dumps({"cancel": self.req}) + "\n").encode())

    async def close(self) -> None:
        """整组杀掉, 最多等 5 秒。⚠️ 实际踩过: 只 kill 引擎再无限等 proc.wait(), 引擎没了 (显存 0)
        却一直等不到 —— 停播收尾卡住, 后面的开播指令全排在后面, 开播台一直「开播中」。"""
        proc, self.proc = self.proc, None
        if proc is None or proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            log.warning("引擎 5 秒没退干净, 不等了 (pid %s)", proc.pid)


# ── 时间线: 第几帧该放什么 ──────────────────────────────────────────────────────


MUSIC = ("cafe", "piano", "silk", "lofi", "pop", "dance")


class MusicBed:
    """Mix only on output so music never drives the avatar's lips."""
    def __init__(self, directory):
        self.directory = directory
        self.track, self.volume = "off", 25
        self.samples = None
        self.pos = self.gain = self.duck = 0
        self.hold = self.drain = False

    def select(self, track, volume):
        if track not in ("off", *MUSIC) or type(volume) is not int or not 0 <= volume <= 100:
            raise ValueError("invalid music settings")
        if track != self.track:
            samples = None
            if track != "off":
                with wave.open(str(self.directory / (track + ".wav")), "rb") as w:
                    if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (24000, 1, 2):
                        raise ValueError("expected 24 kHz mono")
                    samples = np.frombuffer(w.readframes(24000 * 90), "<i2").astype(np.float32)
                    if len(samples) < FRAME_SAMPLES:
                        raise ValueError("empty music")
                    # Interpolate once, outside the frame clock.
                    samples = np.stack((samples, (samples + np.roll(samples, -1)) * .5), axis=1).ravel()
            self.samples, self.track, self.pos, self.gain = samples, track, 0, 0.
        self.volume = volume

    def mix(self, pcm, busy):
        if not busy:
            self.drain = False
        if self.samples is None or self.hold or self.drain or not self.volume:
            self.gain = 0.
            return pcm
        voice = np.frombuffer(pcm, "<i2").reshape(-1, 2).astype(np.float32)
        self.duck = 8 if np.mean(voice * voice) > 160**2 else max(0, self.duck - 1)
        target = self.volume / 100 * (.18 if self.duck else 1)
        gain = target if target < self.gain else self.gain + .09 * (target - self.gain)
        n = len(voice)
        x = self.samples[self.pos:self.pos+n]
        if len(x) < n:
            x = np.concatenate((x, self.samples[:n-len(x)]))
        self.pos = (self.pos+n) % len(self.samples)
        voice += (x * np.linspace(self.gain, gain, n, dtype=np.float32))[:, None]
        self.gain = gain
        return voice.clip(-32768, 32767).astype("<i2").tobytes()


class Timeline:
    """按 24 fps 的墙钟排帧。说话的片段排在 frames 里; 没排到的帧放待机圈 (idle); 片段开头从当时屏上的画面淡入,
    片段结束后淡回待机。"""

    def __init__(self, idle: list[np.ndarray]):
        self.idle = idle
        self.t0 = time.monotonic()
        self.frames: dict[int, tuple[np.ndarray, bytes]] = {}
        self.tail = 0                                    # 下一个片段帧排在哪
        self.fade_from: tuple[int, np.ndarray] | None = None   # (从第几帧开始淡回待机, 片段最后一帧)
        self.holds = 0                                   # 下一窗来晚、停在上一帧等的帧数 (就是「卡」)

    def now(self) -> int:
        return int((time.monotonic() - self.t0) * FPS)

    def busy_s(self) -> float:
        return max(0, self.tail - self.now()) / FPS

    def _idle(self, i: int) -> np.ndarray:
        return self.idle[i % len(self.idle)]

    def shown(self, i: int) -> np.ndarray:
        if i in self.frames:
            return self.frames[i][0]
        base = self._idle(i)
        if self.fade_from is not None and 0 <= i - self.fade_from[0] < XFADE:
            return blend(self.fade_from[1], base, (i - self.fade_from[0] + 1) / (XFADE + 1))
        return base

    def add(self, frames: list[tuple[np.ndarray, bytes]], *, first: bool) -> None:
        now = self.now()
        start = max(self.tail, now + (LEAD if first else 1))
        if not first and start > self.tail and self.fade_from is not None:
            hold = self.fade_from[1]                       # 下一窗来晚了: 停在上一窗最后一帧, 声音补静音
            for i in range(max(self.tail, now), start):
                self.frames[i] = (hold, SILENT)
                self.holds += 1
        if first:
            frames = [(blend(self.shown(start + k), rgb, (k + 1) / (XFADE + 1)) if k < XFADE else rgb, pcm)
                      for k, (rgb, pcm) in enumerate(frames)]
        for k, fr in enumerate(frames):
            self.frames[start + k] = fr
        self.tail = start + len(frames)
        if frames:
            self.fade_from = (self.tail, frames[-1][0])

    def cut(self) -> None:
        """打断: 丢掉还没放的, 从当前画面淡回待机。"""
        now = self.now()
        shown = self.shown(now)
        for i in [i for i in self.frames if i > now]:
            del self.frames[i]
        self.tail = now + 1
        self.fade_from = (self.tail, shown)

    def take(self, i: int) -> tuple[np.ndarray, bytes]:
        for old in [k for k in self.frames if k < i - 2]:
            del self.frames[old]
        if i in self.frames:
            return self.frames[i]
        return self.shown(i), SILENT


try:
    import cv2 as _cv2           # 可选: pip install opencv-python-headless (亮度修正快 17 倍)
except ImportError:
    _cv2 = None


class Steady:
    """压住引擎出画的亮度 / 颜色漂移。实测 (12-18, 白底粉紫二次元图): 每段从接近原图的亮度开始、越画越暗,
    3 秒掉 15~19 级; 接回下一段 (待机圈每 3 秒一个接缝、每句话开头) 时猛地一亮 —— 看着就是「一闪一闪」。
    每帧按 R/G/B 把均值和对比度拉回第一帧 (最接近原图) 的数: 查表做, 768×1152 一帧约 5 毫秒。
    修正量有上限 (均值 ±25 级, 对比度 0.9~1.1 倍), 比心、挥手这类大动作把画面平均值带偏时不会被硬拉。"""

    def __init__(self, ref: np.ndarray):
        s = ref[::4, ::4].reshape(-1, 3).astype(np.float32)
        self.mu, self.sd = s.mean(0), s.std(0) + 1e-3
        self.x = np.arange(256, dtype=np.float32)

    def __call__(self, rgb: np.ndarray) -> np.ndarray:
        s = rgb[::4, ::4].reshape(-1, 3).astype(np.float32)
        mu, sd = s.mean(0), s.std(0) + 1e-3
        g = np.clip(self.sd / sd, 0.9, 1.1)
        off = np.clip(self.mu - mu, -25, 25)
        if _cv2 is not None:      # OpenCV 查表 0.4 毫秒一帧; numpy 要 6.8 毫秒, 一窗 24 帧会把引擎拖到 1.1 倍实时 (12-18 实测)
            lut = np.stack([np.clip((self.x - mu[c]) * g[c] + mu[c] + off[c], 0, 255) for c in range(3)], axis=-1)
            return _cv2.LUT(rgb, lut.astype(np.uint8).reshape(256, 1, 3))
        flat = rgb.reshape(-1, 3)
        out = np.empty_like(flat)
        for c in range(3):
            lut = np.clip((self.x - mu[c]) * g[c] + mu[c] + off[c], 0, 255).astype(np.uint8)
            out[:, c] = lut[flat[:, c]]
        return out.reshape(rgb.shape)

    def batch(self, frames) -> list[np.ndarray]:
        return [self(f) for f in frames]


def idle_loop(clips: list[list[np.ndarray]]) -> list[np.ndarray]:
    """几段安静片段首尾相接成一圈, 每个接缝淡化 XFADE 帧 (含最后一段接回第一段)。"""
    seq: list[np.ndarray] = []
    starts = []
    for c in clips:
        starts.append(len(seq))
        seq += list(c)
    n = len(clips)
    for j in range(n):
        prev_last = clips[j - 1][-1]
        s = starts[j]
        for k in range(min(XFADE, len(clips[j]))):
            seq[s + k] = blend(prev_last, clips[j][k], (k + 1) / (XFADE + 1))
    return seq


# ── 输出: RTMP 推流 + 预览 + 角标 ────────────────────────────────────────────────


def make_overlay(text: str, width: int) -> tuple[np.ndarray, np.ndarray] | None:
    """右下角的角标 (默认「AI 生成 · Powered by Vidu S3」): 返回 (RGB, alpha), 每帧按 alpha 叠上去。"""
    if not text:
        return None
    from PIL import Image, ImageDraw, ImageFont

    size = max(14, width // 40)
    font = None
    for cand in ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if os.path.exists(cand):
            with contextlib.suppress(Exception):
                font = ImageFont.truetype(cand, size)
                break
    if font is None:
        font = ImageFont.load_default()
        text = text.encode("ascii", "ignore").decode().strip(" ·") or "Powered by Vidu S3"
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    l, t, r, b = probe.textbbox((0, 0), text, font=font)
    pad = size // 2
    img = Image.new("RGBA", (r - l + pad * 2, b - t + pad * 2), (0, 0, 0, 110))
    ImageDraw.Draw(img).text((pad - l, pad - t), text, font=font, fill=(255, 255, 255, 235))
    arr = np.asarray(img)
    return arr[..., :3].copy(), (arr[..., 3:4].astype(np.float32) / 255.0)


def apply_overlay(frame: np.ndarray, ov: tuple[np.ndarray, np.ndarray] | None) -> np.ndarray:
    if ov is None:
        return frame
    rgb, a = ov
    h, w = rgb.shape[:2]
    fh, fw = frame.shape[:2]
    m = max(8, fw // 48)
    y0, x0 = fh - h - m, fw - w - m
    if y0 < 0 or x0 < 0:
        return frame
    out = frame.copy()
    region = out[y0:y0 + h, x0:x0 + w].astype(np.float32)
    out[y0:y0 + h, x0:x0 + w] = (region * (1 - a) + rgb.astype(np.float32) * a).round().astype(np.uint8)
    return out


class RtmpOut:
    """一路推流 = 一个独立的编码线程 (libx264 zerolatency + AAC)。队列满了丢帧, 不拖慢主时钟。"""

    def __init__(self, url: str, w: int, h: int, bitrate: int = 3_000_000):
        self.url, self.w, self.h, self.bitrate = url, w, h, bitrate
        self.q: queue.Queue = queue.Queue(maxsize=FPS * 2)
        self.ok = True
        self.err = ""
        self.dropped = 0
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def put(self, i: int, rgb: np.ndarray, pcm: bytes) -> None:
        if not self.ok:
            return
        try:
            self.q.put_nowait((i, rgb, pcm))
        except queue.Full:
            self.dropped += 1

    def close(self) -> None:
        with contextlib.suppress(queue.Full):
            self.q.put_nowait(None)
        self.th.join(timeout=5)

    def _run(self) -> None:
        import av

        try:
            c = av.open(self.url, mode="w", format="flv", timeout=(10, 10))
            v = c.add_stream("libx264", rate=FPS, options={"preset": "veryfast", "tune": "zerolatency", "profile": "high"})
            vc = v.codec_context
            vc.width, vc.height, vc.pix_fmt = self.w, self.h, "yuv420p"
            vc.bit_rate, vc.gop_size = self.bitrate, FPS * 2
            a = c.add_stream("aac", rate=OUT_RATE)
            ac = a.codec_context
            ac.layout, ac.bit_rate = "stereo", 128_000
            from fractions import Fraction
            while (item := self.q.get()) is not None:
                i, rgb, pcm = item
                vf = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                vf.pts, vf.time_base = i, Fraction(1, FPS)
                af = av.AudioFrame(format="s16", layout="stereo", samples=FRAME_SAMPLES)
                af.planes[0].update(pcm)
                af.sample_rate, af.pts, af.time_base = OUT_RATE, i * FRAME_SAMPLES, Fraction(1, OUT_RATE)
                for pkt in (*v.encode(vf), *a.encode(af)):
                    c.mux(pkt)
            for pkt in (*v.encode(None), *a.encode(None)):
                c.mux(pkt)
            c.close()
        except Exception as e:  # noqa: BLE001
            self.ok, self.err = False, f"{type(e).__name__}: {str(e)[:120]}"
            log.warning("rtmp 推流断了: %s", self.err)


class _Sink:
    """PyAV 往里写的内存文件 (分片 MP4 只会顺序写, 不 seek)。"""

    def __init__(self):
        self.buf = bytearray()

    def write(self, data) -> int:
        self.buf += data
        return len(data)

    def drain(self) -> bytes:
        out, self.buf = bytes(self.buf), bytearray()
        return out


class LiveMp4:
    """给网页直接播的那一路: 真画面 24 帧 + 声音, 编成分片 MP4 (H.264 High@4.0 + AAC), 经服务器转给网页的 MediaSource
    (codecs="avc1.640028,mp4a.40.2")。
    每 0.25 秒一个关键帧、一个关键帧切一片 → 每片都能单独起播, 网页中途打开从最近一片接上就行。
    on_chunk(kind, data) 在编码线程里调: kind 2 = 初始化段 (ftyp+moov), kind 1 = 一个分片 (moof+mdat)。"""

    GOP = FPS // 4                 # 0.25 秒一个关键帧一片 (12-18 为了对话快, 原 0.5 秒)

    def __init__(self, w: int, h: int, on_chunk, bitrate: int = 2_000_000):
        self.w, self.h, self.on_chunk, self.bitrate = w, h, on_chunk, bitrate
        self.q: queue.Queue = queue.Queue(maxsize=FPS * 2)
        self.ok, self.err, self.dropped = True, "", 0
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    put = RtmpOut.put
    close = RtmpOut.close

    def _run(self) -> None:
        import av
        from fractions import Fraction

        try:
            sink = _Sink()
            c = av.open(sink, mode="w", format="mp4",
                        options={"movflags": "empty_moov+default_base_moof+frag_keyframe", "flush_packets": "1"})
            v = c.add_stream("libx264", rate=FPS, options={
                "preset": "veryfast", "tune": "zerolatency", "profile": "high", "level": "4.0",
                "x264-params": f"keyint={self.GOP}:min-keyint={self.GOP}:scenecut=0"})
            vc = v.codec_context
            vc.width, vc.height, vc.pix_fmt = self.w, self.h, "yuv420p"
            vc.bit_rate, vc.gop_size = self.bitrate, self.GOP
            a = c.add_stream("aac", rate=OUT_RATE)
            ac = a.codec_context
            ac.layout, ac.bit_rate = "stereo", 96_000
            sent_init = False

            def emit(data: bytes) -> None:
                nonlocal sent_init
                if not data:
                    return
                if not sent_init:
                    at = data.find(b"moof")
                    if at < 4:                      # 头还没写全, 等下一次
                        sink.buf[:0] = data
                        return
                    self.on_chunk(2, data[:at - 4])
                    sent_init, data = True, data[at - 4:]
                self.on_chunk(1, data)

            while (item := self.q.get()) is not None:
                i, rgb, pcm = item
                vf = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                vf.pts, vf.time_base = i, Fraction(1, FPS)
                af = av.AudioFrame(format="s16", layout="stereo", samples=FRAME_SAMPLES)
                af.planes[0].update(pcm)
                af.sample_rate, af.pts, af.time_base = OUT_RATE, i * FRAME_SAMPLES, Fraction(1, OUT_RATE)
                for pkt in (*v.encode(vf), *a.encode(af)):
                    c.mux(pkt)
                emit(sink.drain())
            c.close()
        except Exception as e:  # noqa: BLE001
            self.ok, self.err = False, f"{type(e).__name__}: {str(e)[:120]}"
            log.warning("网页直播那一路断了: %s", self.err)


def preview_jpeg(rgb: np.ndarray) -> bytes:
    from PIL import Image

    img = Image.fromarray(rgb)
    w, h = img.size
    img = img.resize((PREVIEW_W, round(h * PREVIEW_W / w)))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=70)
    return buf.getvalue()


# ── 一场 ────────────────────────────────────────────────────────────────────────


class Session:
    def __init__(self, sid: str, link: "Link", engine: Engine, work: pathlib.Path):
        self.sid, self.link, self.engine, self.work = sid, link, engine, work
        self.start_task: asyncio.Task | None = None
        self.pcm = bytearray()
        self.last_pcm = 0.0
        self.segs: asyncio.Queue = asyncio.Queue()
        self.tl: Timeline | None = None
        self.outs: list[RtmpOut] = []
        self.live: LiveMp4 | None = None       # 给网页直接播的那一路
        self.live_pending = 0
        self.live_dropped = 0
        self.live_lock = threading.Lock()
        self.overlay = None
        self.scene = "off"
        self.music = None
        self.scenes = None
        self.scene_pool = None
        self.tasks: list[asyncio.Task] = []
        self.closed = False
        self.speaking = False
        self.seg_no = 0
        self.pending_s = 0.0                 # 已交给引擎、还没排上时间线的秒数
        self.utt_t0 = 0.0                    # 这一句第一包声音进来的时间
        self.sent_end = 0                    # H3: 攒着的声音里, 上一句在第几个字节说完 (0 = 还没说完)
        self.started = time.time()
        self.max_s = HARD_MAX_S
        self.next_motion: tuple[str, float] | None = None   # (英文动作描述, 什么时候点的) —— 用在下一段上, 15 秒没用上就作废

    async def start(self, msg: dict) -> None:
        sha = re.sub(r"[^0-9a-f]", "", str(msg.get("image_sha") or ""))[:32]
        cache = self.work.parent / "image-cache"
        hit = cache / f"{sha}.img" if len(sha) == 32 else None
        if msg.get("image"):
            img_bytes = base64.b64decode(msg["image"])
        elif hit is not None and hit.is_file():
            img_bytes = hit.read_bytes()                 # 同一张形象图取过了 (预设形象反复用), 不再走网络
            log.info("形象图用本机缓存 %s", sha[:8])
        else:
            for i in range(3):
                try:
                    img_bytes = await asyncio.to_thread(fetch_image, self.link.url, str(msg.get("image_url") or ""), self.link.secret)
                    break
                except Exception as e:  # noqa: BLE001
                    log.warning("取形象图失败 (%d/3): %s", i + 1, e)
                    if i == 2:
                        raise
                    await asyncio.sleep(1 + i)
            if hit is not None and hashlib.sha256(img_bytes).hexdigest()[:32] == sha:
                with contextlib.suppress(OSError):
                    cache.mkdir(parents=True, exist_ok=True)
                    hit.write_bytes(img_bytes)
                    for old in sorted(cache.glob("*.img"), key=lambda p: p.stat().st_mtime)[:-50]:   # 最多留 50 张 (每张几十 KB)
                        old.unlink(missing_ok=True)
        ext = ".png" if img_bytes[:8] == b"\x89PNG\r\n\x1a\n" else ".jpg"
        image = self.work / f"portrait{ext}"
        image.write_bytes(img_bytes)
        w, h = (int(x) for x in msg.get("size") or (384, 576))
        upscale = 2 if int(msg.get("upscale") or 2) == 2 else 1
        self.max_s = min(HARD_MAX_S, int(msg.get("max_s") or HARD_MAX_S) + 60)
        await self.engine.start(image, w, h, upscale, str(msg.get("prompt") or ""))
        clips: list[list[np.ndarray]] = []
        for seed in IDLE_SEEDS:
            frames: list[np.ndarray] = []
            await self.engine.render(IDLE_S, None, seed, lambda win, fs=frames: fs.extend(rgb for rgb, _ in win))
            clips.append(frames)
        if os.environ.get("STEADY", "1") != "0" and clips and clips[0]:
            self.engine.steady = Steady(clips[0][0])        # 以第一帧 (最接近原图) 为准, 待机圈和之后每句话都拉回这个亮度
            clips = [await asyncio.to_thread(self.engine.steady.batch, c) for c in clips]
        W, H = self.engine.width, self.engine.height
        directory = pathlib.Path(os.environ.get("AVATAR_SCENES_DIR") or pathlib.Path(__file__).with_name("models") / "scenes")
        if (directory / "music").is_dir():
            self.music = MusicBed(directory / "music")
            try:
                await asyncio.to_thread(self.music.select, msg.get("music", "off"), msg.get("volume", 25))
            except Exception:
                log.exception("背景音乐加载失败，保留原声")
        if msg.get("scenes") and (directory / "matte.ts").is_file():
            try:
                from scenes import Scenes
                self.scene_pool = ThreadPoolExecutor(1, thread_name_prefix="matte")
                self.scenes = await asyncio.get_running_loop().run_in_executor(
                    self.scene_pool, Scenes, directory, image, W, H, bool(msg.get("desk")), msg.get("scene_preset", ""))
                if msg.get("scene") in self.scenes.plates:
                    self.scene = msg["scene"]
            except Exception:
                log.exception("固定背景初始化失败，保留原画")
        if self.closed:
            return
        self.tl = Timeline(idle_loop(clips))
        self.overlay = make_overlay(str(msg.get("overlay") if msg.get("overlay") is not None else self.engine.spec.overlay), W)
        push, prev = bitrate_for(W, H, PUSH_BPS, "PUSH_KBPS"), bitrate_for(W, H, PREVIEW_BPS, "PREVIEW_KBPS")
        self.outs = [RtmpOut(u, W, H, push) for u in (msg.get("rtmp") or [])[:5] if str(u).startswith("rtmp")]
        self.live = LiveMp4(W, H, self._live_chunk(asyncio.get_running_loop()), prev)
        self.tasks = [asyncio.create_task(self._clock()), asyncio.create_task(self._render()), asyncio.create_task(self._segmenter())]
        await self.link.send_json({"type": "ready", "session": self.sid, "engine": self.engine.spec.kind,
                                   "width": W, "height": H, "pushing": len(self.outs),
                                   "music_ok": self.music is not None, "music": self.music.track if self.music else "off",
                                   "motion": self.engine.motion, "scenes": self.scenes is not None, "scene": self.scene})
        log.info("开播 %s %dx%d 推流 %d 路 %.1f Mbps, 网页 %.1f Mbps", self.sid[-6:], W, H, len(self.outs), push / 1e6, prev / 1e6)

    def _live_chunk(self, loop):
        def on_chunk(kind: int, data: bytes) -> None:
            with self.live_lock:
                if kind == 1 and self.live_pending > 24:
                    self.live_dropped += 1
                    return
                self.live_pending += 1
            fut = asyncio.run_coroutine_threadsafe(self.link.send_bytes(bytes([kind]) + data), loop)

            def done(_f) -> None:
                with self.live_lock:
                    self.live_pending -= 1

            fut.add_done_callback(done)
        return on_chunk

    # 声音进来
    def feed(self, pcm: bytes) -> None:
        if not self.closed:
            if not self.pcm:
                self.utt_t0 = time.monotonic()
            self.pcm += pcm
            self.last_pcm = time.monotonic()
            self._pull() if self.engine.spec.pull else self._maybe_cut()

    def _runway_s(self) -> float:
        """屏上还能连着放多久 —— 已排上时间线的 + 已交给引擎还没排上的, 减去这些还要画多久。"""
        busy = self.tl.busy_s() if self.tl is not None else 0.0
        return busy + self.pending_s - self.pending_s / self.engine.speed

    def _maybe_cut(self) -> None:
        buf = len(self.pcm) / IN_BPS
        sp = self.engine.spec
        if buf >= sp.max_seg_s:
            self._cut(sp.max_seg_s, "max")
            return
        runway = self._runway_s()
        need = self.engine.first_window_s(buf) + SAFETY_S   # 这段交出去到出第一窗大约要多久
        if runway > 0.05 and buf >= sp.min_seg_s and runway < need:
            self._cut(buf, "starve")                    # 屏上快播空了: 先画攒到的
        elif runway <= 0.05 and buf >= 1.0 and time.monotonic() - self.utt_t0 >= sp.idle_start_s:
            # 屏上空着: 别等整句, 先切个开头去画 —— 开头越短出第一窗越快 (S3 首窗约 0.3+0.17×秒), 后面的边播边画
            self._cut(min(buf, HEAD_S) if not sp.pull else buf, "head")

    def _cut(self, max_s: float, why: str) -> None:
        """句子中间切一刀: 只切在 0.5 秒整数倍, 挑最后 1.5 秒里最安静的点; 切下来的不补静音, 剩下的留着接着攒。"""
        step = IN_BPS // 2
        hi = int(min(len(self.pcm), max_s * IN_BPS)) // step * step
        if hi < IN_BPS:
            return
        a = np.frombuffer(bytes(self.pcm[:hi + 2400 * 2]), dtype=np.int16).astype(np.float32)
        best, best_e = hi, None
        for c in range(hi, max(IN_BPS, hi - 3 * step) - 1, -step):
            k = c // 2
            e = float(np.mean(a[max(0, k - 960):k + 960] ** 2)) if k < len(a) else 0.0   # 切点前后各 40 毫秒
            if best_e is None or e < best_e:
                best, best_e = c, e
        data = bytes(self.pcm[:best])
        del self.pcm[:best]
        if self.sent_end:
            self.sent_end = max(0, self.sent_end - best)
        self._submit(data, pad=False, why=why)
        if self.pcm:
            self.utt_t0 = time.monotonic()

    def flush(self) -> None:
        """这句说完了: 剩下的整段交出去 (末尾补静音到 0.5 秒整数倍)。H3: 只记下句尾, 等引擎空了再取。"""
        if self.engine.spec.pull:
            if self.pcm:
                self.sent_end = len(self.pcm)
                self._pull()
            return
        if self.pcm:
            data, self.pcm = bytes(self.pcm), bytearray()
            self._submit(data, pad=True, why="end")

    def _take_motion(self) -> str:
        m, self.next_motion = self.next_motion, None
        return m[0] if m and time.monotonic() - m[1] < 15 else ""

    def _submit(self, data: bytes, *, pad: bool, why: str) -> None:
        secs = pad_seconds(len(data)) if pad else len(data) / IN_BPS
        self.pending_s += secs
        motion = self._take_motion()
        log.info("切段 %.1f 秒 (%s) 屏上还能放 %.1f 秒%s", secs, why, self._runway_s() - secs + secs / self.engine.speed,
                 f" 动作: {motion[:40]}" if motion else "")
        self.segs.put_nowait((data, secs, motion))

    def motion(self, msg: dict) -> None:
        """换动作。正在说话 (或攒着话、排着段) 就用在下一段话上; 屏上空着就单独画一段不出声的动作片段。"""
        if not self.engine.motion:
            return
        if self.engine.spec.kind == "s3":
            text = str(msg.get("key") or "")              # S3 只能做开播时编码好的那几个 (动作表的 key)
            if text not in S3_ACTIONS:
                return
        else:
            text = str(msg.get("text") or "").strip()[:200]
        if not text:
            return
        self.next_motion = (text, time.monotonic())
        # 还有话攒着没画 → 用在下一段话上; 否则马上单独画一段 (排在屏上正在放的后面)。
        # 原来「屏上还在放」也算忙、等下一句话, 话一直不来就丢了 (12-18 开场白收尾时点的举右手被后来的飞吻顶掉)
        busy = bool(self.pcm)
        if not busy and not msg.get("next"):
            secs = min(6.0, max(1.5, float(msg.get("seconds") or 3.0)))
            self.pending_s += secs
            log.info("动作片段 %.1f 秒: %s", secs, text[:40])
            self.segs.put_nowait((None, secs, self._take_motion()))

    def _pull(self) -> None:
        """H3 的切法: 引擎在画就不切; 空下来以后 ——
        · 攒着的里面有说完的一句: 交到句尾 (补静音), 下一句已经进来的留着;
        · 攒到一段的上限: 先切一段;
        · 屏上还在放上一段: 快放完 (不够下一段出第一窗) 才把攒到的全拿走, 不然再多攒一点;
        · 屏上空着: 等了 idle_start_s 这句还没完, 就先画攒到的。"""
        if not self.pcm or self.speaking or not self.segs.empty():
            return
        sp = self.engine.spec
        buf = len(self.pcm) / IN_BPS
        if self.sent_end:
            if self.sent_end <= int(sp.max_seg_s * IN_BPS):
                data = bytes(self.pcm[:self.sent_end])
                del self.pcm[:self.sent_end]
                self.sent_end = 0
                self._submit(data, pad=True, why="end")
                if self.pcm:
                    self.utt_t0 = time.monotonic()
            else:
                self._cut(sp.max_seg_s, "max")
            return
        if buf >= sp.max_seg_s:
            self._cut(sp.max_seg_s, "max")
            return
        runway = self._runway_s()
        if runway > 0.05:
            if buf >= 1.0 and runway <= self.engine.first_window_s(buf) + SAFETY_S + 0.5:
                self._cut(buf, "pull")
        elif buf >= 1.0 and time.monotonic() - self.utt_t0 >= sp.idle_start_s:
            self._cut(buf, "slow")

    def interrupt(self) -> None:
        self.pcm = bytearray()
        self.sent_end = 0
        while not self.segs.empty():
            self.segs.get_nowait()
        self.pending_s = 0.0
        self.engine.cancel()
        if self.tl is not None:
            self.tl.cut()

    async def _segmenter(self) -> None:
        while not self.closed:
            await asyncio.sleep(0.1)
            if not self.pcm:
                continue
            if time.monotonic() - self.last_pcm >= GAP_FLUSH_S:
                self.flush()
            elif self.engine.spec.pull:
                self._pull()                             # H3: 引擎一空就看要不要取
            else:
                self._maybe_cut()                        # 没有新声音进来时屏上照样在播, 也要看会不会播空

    async def _render(self) -> None:
        while not self.closed:
            data, secs, motion = await self.segs.get()
            self.seg_no += 1
            path = None
            if data is not None:                       # None = 不出声的动作片段
                path = self.work / f"seg{self.seg_no % 8}.wav"
                write_wav(path, data, secs)
            first = [True]
            left = [secs]

            def on_window(win, first=first, left=left):
                if self.tl is not None and not self.closed:
                    self.tl.add(win, first=first[0])
                    first[0] = False
                    got = min(left[0], len(win) / FPS)
                    left[0] -= got
                    self.pending_s = max(0.0, self.pending_s - got)

            self.speaking = True
            try:
                await self.engine.render(secs, path, 42, on_window, motion)
            except Exception as e:  # noqa: BLE001
                log.warning("渲染失败: %s", e)
                await self.stop("engine_error")
                return
            finally:
                self.speaking = False
                self.pending_s = max(0.0, self.pending_s - left[0])
            if self.engine.spec.pull:
                self._pull()                             # 引擎刚空下来: 马上取, 别等下一个 0.1 秒

    async def _clock(self) -> None:
        assert self.tl is not None
        i = self.tl.now()
        last_stat = 0.0
        while not self.closed:
            target = self.tl.t0 + i / FPS
            delay = target - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            elif delay < -0.5:                                # 落后太多 (机器卡了): 跳到现在, 不追
                i = self.tl.now()
            rgb, pcm = self.tl.take(i)
            if self.music is not None:
                busy = self.speaking or bool(self.pcm) or not self.segs.empty() or i < self.tl.tail
                pcm = self.music.mix(pcm, busy)
            if self.scenes is not None and self.scene != "off":
                try:
                    rgb = await asyncio.get_running_loop().run_in_executor(
                        self.scene_pool, self.scenes.render, rgb, self.scene, i)
                except Exception:
                    log.exception("固定背景合成失败，恢复原画")
                    self.scene = "off"
                    await self.link.send_json({"type": "scene", "session": self.sid, "name": "off", "error": True})
            frame = apply_overlay(rgb, self.overlay)
            for o in self.outs:
                o.put(i, frame, pcm)
            if self.live is not None:
                self.live.put(i, frame, pcm)
            if i % PREVIEW_EVERY == 0:
                with contextlib.suppress(Exception):
                    await self.link.send_bytes(await asyncio.to_thread(preview_jpeg, frame))
            now = time.time()
            if now - last_stat >= 2:
                last_stat = now
                bad = [o.err for o in self.outs if not o.ok]
                await self.link.send_json({"type": "stat", "session": self.sid, "queued_s": round(self.tl.busy_s(), 1),
                                           "speaking": self.speaking, "rtmp_errors": bad[:2],
                                           "dropped": sum(o.dropped for o in self.outs), "live_dropped": self.live_dropped,
                                           "holds": self.tl.holds})
                if self.outs and all(not o.ok for o in self.outs):
                    await self.stop("rtmp_failed")
                    return
                if now - self.started > self.max_s:
                    await self.stop("max_time")
                    return
            i += 1

    async def stop(self, why: str) -> None:
        """每一步都限时, 哪一步卡住都不会把后面的开播堵死。"""
        if self.closed:
            return
        self.closed = True
        log.info("停播中 %s why=%s", self.sid[-6:], why)
        me = asyncio.current_task()
        if self.start_task is not None and self.start_task is not me and not self.start_task.done():
            self.start_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.start_task
        for t in self.tasks:
            if t is not me:
                t.cancel()
        if self.scene_pool is not None:
            self.scene_pool.shutdown(wait=False, cancel_futures=True)
            self.scenes = None
        await self.engine.close()
        for o in [*self.outs, *([self.live] if self.live else [])]:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.to_thread(o.close), timeout=7)
        if self.link.slot is not None and self.link.session is self:
            self.link.session = None
            self.link.slot.release()
        with contextlib.suppress(Exception):
            await self.link.send_json({"type": "ended", "session": self.sid, "why": why})
        log.info("停播 %s why=%s 开了 %d 秒", self.sid[-6:], why, int(time.time() - self.started))


# ── 和服务器的连接 ──────────────────────────────────────────────────────────────


class Link:
    def __init__(self, url: str, secret: str, spec: EngineSpec, work: pathlib.Path,
                 slot: asyncio.Lock | None = None):
        self.url, self.secret, self.spec, self.work = url, secret, spec, work
        self.specs = available_engines(spec)
        self.slot = slot
        self.ws = None
        self.session: Session | None = None
        self.send_lock = asyncio.Lock()
        self.life_lock = asyncio.Lock()        # 同一时间只有一个开播 / 换场在做

    async def send_json(self, obj: dict) -> None:
        await self._send(json.dumps(obj, ensure_ascii=False))

    async def send_bytes(self, data: bytes) -> None:
        await self._send(data)

    async def _send(self, data) -> None:
        """10 秒发不出去 (网络堵死 / 对面不读) 就当这条连接坏了: 关掉让 run_forever 重连, 别让发送一直挂着把别的事堵住。"""
        ws = self.ws
        if ws is None:
            return

        async def go() -> None:
            async with self.send_lock:
                await ws.send(data)

        try:
            await asyncio.wait_for(go(), timeout=10)
        except asyncio.TimeoutError:
            log.warning("发给服务器 10 秒没发出去, 断开重连")
            with contextlib.suppress(Exception):
                await ws.close()

    async def run_forever(self) -> None:
        import websockets

        backoff = 2
        while True:
            try:
                async with websockets.connect(self.url, additional_headers={"X-GPU-Ticket": ticket(self.secret)},
                                              max_size=24 << 20, ping_interval=20, ping_timeout=40, open_timeout=20) as ws:
                    self.ws = ws
                    backoff = 2
                    name = gpu_name()
                    await self.send_json({"type": "hello", "name": f"{name} · {self.spec.label}", "gpu": name,
                                          "engine": self.spec.kind, "engines": list(self.specs), "v": 2})
                    log.info("已连上服务器 %s, 待命", urllib.parse.urlsplit(self.url).hostname)
                    await self._serve(ws)
            except Exception as e:  # noqa: BLE001
                log.warning("和服务器断了: %s", type(e).__name__)
            finally:
                self.ws = None
                if self.session is not None:          # 服务器断了就停播, 不在没人管的情况下一直推
                    await self.session.stop("server_lost")
                    if self.slot is None:  # 共享模式由 stop 收尾后释放，断线可能发生在收尾期间
                        self.session = None
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)

    async def _serve(self, ws) -> None:
        """收服务器的消息。开播 / 停播放到单独的任务里做 (收尾可能要几秒), 这里只管接着收 —— 不能让一次收尾把后面的消息堵住。"""
        async for raw in ws:
            s = self.session
            if isinstance(raw, bytes):
                if s is not None and not s.closed:
                    s.feed(raw)
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            t = msg.get("type")
            if t in ("start", "stop"):
                log.info("收到 %s %s", t, str(msg.get("session") or "")[-6:])
            if t == "start":
                if str(msg.get("engine") or self.spec.kind) not in self.specs:
                    await self.send_json({"type": "ended", "session": msg.get("session"), "why": "显卡未启用所选模型"})
                    continue
                if self.slot is None:
                    asyncio.create_task(self._switch(msg))
                else:
                    await self._claim(msg)
            elif s is None or s.closed:
                continue
            elif t == "flush":
                s.flush()
            elif t == "interrupt":
                s.interrupt()
            elif t == "motion":
                s.motion(msg)
            elif t == "scene" and msg.get("session") == s.sid and s.scenes is not None:
                name = msg.get("name")
                if name == "off" or name in s.scenes.plates:
                    s.scene = name
                await self.send_json({"type": "scene", "session": s.sid, "name": s.scene, "request": msg.get("request")})
            elif t == "music_hold" and msg.get("session") == s.sid and s.music is not None:
                s.music.hold = bool(msg.get("on"))
                s.music.drain = not s.music.hold
            elif t == "music" and msg.get("session") == s.sid and s.music is not None:
                try:
                    s.music.select(msg.get("name"), msg.get("volume"))
                except Exception:
                    log.exception("音乐切换失败")
                await self.send_json({"type": "music", "session": s.sid, "name": s.music.track,
                                      "volume": s.music.volume, "request": msg.get("request")})
            elif t == "stop" and str(msg.get("session") or s.sid) == s.sid:
                asyncio.create_task(s.stop(str(msg.get("why") or "server_stop")))

    def _new_session(self, sid: str, msg: dict) -> Session:
        spec = self.specs[str(msg.get("engine") or self.spec.kind)]
        d = self.work / ("session-" + re.sub(r"[^A-Za-z0-9_-]", "", sid)[-24:])
        for old_dir in self.work.glob("session*"):
            if old_dir != d:
                shutil.rmtree(old_dir, ignore_errors=True)
        d.mkdir(parents=True, exist_ok=True)
        return Session(sid, self, Engine(spec, d), d)

    async def _claim(self, msg: dict) -> None:
        """同一个事件循环中先到先占，不排队，避免开播台超时后又自动开播。"""
        sid = str(msg.get("session") or "")
        assert self.slot is not None
        if self.slot.locked():
            if self.session is not None and self.session.sid == sid:
                return  # 同一连接重发，不能发 ended 停掉正在播的场次
            await self.send_json({"type": "ended", "session": sid,
                                  "why": "显卡已被占用，请在上一场停播完成后重试"})
            return
        await self.slot.acquire()  # 未上锁时立即返回；先占卡才能动共享工作目录
        try:
            self.session = self._new_session(sid, msg)
            self.session.start_task = asyncio.create_task(self._start(self.session, msg))
        except Exception as exc:
            self.session = None
            self.slot.release()
            log.exception("准备开播失败")
            await self.send_json({"type": "ended", "session": sid, "why": f"start_failed:{type(exc).__name__}"})

    async def _switch(self, msg: dict) -> None:
        """换一场: 先把上一场收掉 (最多等 20 秒), 再起新的。每场单独一个工作目录, 上一场的目录在这里清掉。"""
        old = self.session
        if old is not None and not old.closed:          # 先停上一场 (它要是卡在起引擎, 停掉它锁才放得出来)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(old.stop("replaced"), timeout=20)
        async with self.life_lock:
            sid = str(msg.get("session") or "")
            self.session = self._new_session(sid, msg)
            await self._start(self.session, msg)

    async def _start(self, s: Session, msg: dict) -> None:
        try:
            await s.start(msg)
        except Exception as e:  # noqa: BLE001
            log.warning("开播失败: %s", e)
            await s.stop(f"start_failed:{type(e).__name__}")


def gpu_name() -> str:
    with contextlib.suppress(Exception):
        import subprocess
        return subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], capture_output=True, text=True,
                              timeout=10).stdout.strip().splitlines()[0]
    return "gpu"


async def serve(url: str, secret: str, spec: EngineSpec, work: pathlib.Path) -> None:
    other = os.environ.get("AVATAR_SECONDARY_URL", "").strip()
    if not other or other == url:
        await Link(url, secret, spec, work).run_forever()
        return
    slot = asyncio.Lock()
    await asyncio.gather(Link(url, secret, spec, work, slot).run_forever(),
                         Link(other, secret, spec, work, slot).run_forever())


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    url = os.environ.get("AVATAR_SERVER_URL") or ""
    secret = os.environ.get("AVATAR_SECRET") or ""
    if not url or not secret:
        raise SystemExit("要配 AVATAR_SERVER_URL (服务器的 WebSocket 地址) 和 AVATAR_SECRET (和服务器共用的密钥)")
    spec = engine_from_env()
    work = pathlib.Path(os.environ.get("GPU_WORK") or tempfile.gettempdir()) / "gpu-avatar"
    work.mkdir(parents=True, exist_ok=True)
    log.info("引擎 %s: %s (模型 %s)", spec.label, spec.binary, spec.models)
    asyncio.run(serve(url, secret, spec, work))


if __name__ == "__main__":
    main()
