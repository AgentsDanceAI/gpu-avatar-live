#!/usr/bin/env python3
"""数字人直播开播台 —— 一个网页把「大模型说话 + 出画面 + 推流到抖音 + 读公屏弹幕」串起来。

画面有两种出法, 开播时选:
  · 自建显卡: worker.py (显卡机, 跑 locavatar) 出画面、推流, 回传分片 MP4 给网页;
  · Vidu 云端: Vidu 开放平台「实时交互数字人组件版」出画面, 平台托管 RTC 房间直推抖音, 网页进房间看 (不用显卡机)。

  浏览器 (开播台网页) ──HTTP / WS──▶ studio.py ──Realtime WS──▶ 大模型 (Qwen-Omni-Realtime / OpenAI Realtime, 直接出声音)
                                        │
                     24k PCM / 指令 ─────┤
                                        ├──▶ worker.py (显卡机) ──RTMP──▶ 抖音推流地址      (分片 MP4 回传给网页)
                                        └──▶ Vidu 云端 (组件版)   ──RTMP──▶ 抖音推流地址      (网页进托管 RTC 房间看)
  抖音直播间网页 + 读公屏脚本 ──POST /api/ingest?key=…──▶ studio.py (弹幕 / 礼物进这一场的队列)

一场怎么转:
  · 开播: 网页传形象图 + 人设 + 嗓子 → 显卡机起引擎 (十几秒) 或 Vidu 建会话 → 连大模型 → 她先打个招呼;
  · 弹幕攒 4 秒一起交给大模型回 (一次最多回最近 4 条); 礼物马上道谢; 「点歌 歌名」唱 SONGS_DIR 里的歌;
  · 网页「让她照着说」= 原样念 (包一层「把【】里的话原样念出来」, 实测比只换系统指令稳);
  · 30 秒没人说话她自己找话; 到时长上限自己停。
  · 大模型出的 24k PCM 原样发给 worker; 一句说完 (response.done) 发 flush, worker 马上画这一句。

配置 (环境变量):
  STUDIO_TOKEN        开播台网页的登录口令 (必填)
  REALTIME_URL        大模型 Realtime 地址, 默认阿里百炼: wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=qwen3.8-omni-flash-realtime
                      OpenAI: wss://api.openai.com/v1/realtime?model=gpt-realtime (同时设 REALTIME_OPENAI=1)
  REALTIME_API_KEY    大模型的 API Key (必填)
  AVATAR_SECRET       自建显卡用: 和 worker 共用的密钥 (worker 那边是同名环境变量)
  VIDU_API_KEY        Vidu 云端用: Vidu 开放平台的 API Key (platform.vidu.cn 创建)
  VIDU_API_KEYS       可选, 有好几个 Vidu 号时用: "名字=key,名字=key"。每次开播问一遍各号的积分包, 挑最早到期、余额不少于
                      VIDU_MIN_CREDITS (默认 45 = Vidu 平台自己的下限, 低于它根本开不了) 的号先用 (快过期的积分先花掉), 这一场最长播到这个号的积分用完为止 (1 积分/秒)
  VIDU_API_URL        可选, 默认 https://api.vidu.cn (国内站)
  VIDU_MODEL / VIDU_RESOLUTION   可选, 默认 vidu-s3 / 720p
  SONGS_DIR           默认 PRESETS_DIR/songs，文件名 = 歌名，观众发「点歌 歌名」就唱
  PRESETS_DIR         可选: 预设形象 (presets.json + 形象图), 网页上点一下就填好图 / 名字 / 人设 / 嗓子; 格式见「预设形象」一节
  STUDIO_MAX_SECONDS  可选: 每场最长多少秒 (盖过网页上填的分钟数; 试 Vidu 时设小一点, 比如 30, 从建会话那一刻算)
  STUDIO_SIZE / STUDIO_UPSCALE  可选: 自建显卡的底图尺寸和放大倍数, 默认 384x576 / 2 (输出 768×1152)
  HOST / PORT         默认 0.0.0.0:8080
  AVATAR_SECRET 和 VIDU_API_KEY 至少配一个。worker 那边: AVATAR_SERVER_URL=ws://<这台机器>:8080/worker

⚠️ Vidu 云端按秒计费 (组件版 1 积分/秒), 而且对方**没有 HTTP 挂断接口**, 只能在会话的 WebSocket 上发挂断。所以:
   每场有时长上限; 停播 / 到点 / 进程退出 (Ctrl-C) 都先发挂断; 建好会话却连不上 WebSocket 时另开一条连接把它挂掉。
   进程被 kill -9 的话, WebSocket 断开后对方约 15 秒自己收尾。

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
import math
import os
import pathlib
import re
import secrets
import threading
import time
import wave

from aiohttp import WSMsgType, web
from websockets.exceptions import ConnectionClosed

if __package__:
    from .realita import Realita, credentials
else:
    from realita import Realita, credentials

log = logging.getLogger("studio")
HERE = pathlib.Path(__file__).resolve().parent
SCENES = ("off", "room", "volcano", "wild", "sea", "falls", "city", "rain", "hearth", "coral", "stage", "aurora")
MUSIC = ("off", "cafe", "piano", "silk", "lofi", "pop", "dance")

IN_BPS = 24000 * 2                                   # 大模型出的 / worker 要的: 24kHz 单声道 16 位
LIVE_BACKLOG = 6                                     # 网页那路最多攒几片 (0.25 秒一片 = 1.5 秒), 再多就跳到最新
BATCH_S = 1.0                                        # 弹幕攒几秒一起回 (12-18 他要「最多 1~2 秒就有反应」, 原来 4 秒)
MIC_VAD = {"type": "server_vad", "threshold": 0.5, "prefix_padding_ms": 300, "silence_duration_ms": 500}   # 开麦: 停顿 0.5 秒算说完 (0.4 会把一句话里的逗号停顿切成好几轮)
IDLE_S = 30.0                                        # 多久没人说话她自己找话
LAG_S = 1.5                                          # 一句说完比按实时算的多等几秒 (显卡要等整句才开始画)
MIC_WRAP = "请把【】里的话原样念出来，只念【】里面的字，不回答、不加字：【{}】"
# 12-18 他看完规矩清单「都去掉」: 人设只剩身份 + 网页上的「人设补充」(其他 8 条规矩不加);
PERSONA = "你是{name}，正在抖音直播间直播的 AI 虚拟主播。{who}\n{act}\n{sing}"
# 唱歌: 只有 SONGS_DIR 里真有歌才提点歌 (12-18 没配歌的台, 她开场和冷场都在喊「发点歌」, 点了又唱不了)
SING_YES = "歌单：{songs}。只有对方明确点了歌单内的歌时，简短回答“好，这就为你播放《歌名》。”替换为实际歌名，随后由系统播放，无需解释演唱能力或念歌词。歌单外的歌请说明还没有，没听清歌名就请对方再说一遍。对方明确要求切歌或停止当前歌曲时，只回答“好，已停止播放。”"
SING_NO = "- 你不会唱歌，也不接点歌。别主动提唱歌、点歌；有人让你唱，就笑着说今天先不唱，换个话题聊。"
GREETING = "（直播刚开始。跟大家打个招呼，欢迎大家在公屏聊天。{sing}）"
GREETING_SING = "也可以告诉大家发「点歌」加歌名，点你会唱的歌。"
# 换动作 (只有显卡机跑 SenseNova-Realita / H3 时可用): 网页按钮的中文名 → 给模型的英文动作描述。
# 开场打招呼自动「挥手」, 道谢礼物自动「比心」。
MOTIONS = {
    "wave": ("挥手", "raises one hand and waves at the camera with a warm, friendly smile"),
    "heart": ("比心", "raises both hands and forms a heart shape with the fingers in front of the chest, smiling sweetly"),
    "thanks": ("作揖感谢", "puts both palms together in front of the chest and gives a small grateful bow"),
    "nod": ("点头", "nods gently a few times with an agreeing smile"),
    "laugh": ("开心笑", "laughs happily with bright eyes, shoulders shaking slightly"),
    "surprise": ("惊讶", "looks pleasantly surprised with raised eyebrows and wide eyes, then breaks into a smile"),
    "think": ("思考", "tilts the head slightly and touches the chin with one finger, thinking"),
    "thumb": ("点赞", "gives a thumbs-up to the camera with a confident smile"),
}
# 动作: Vidu 云端按文字做 (type=9, 12-10 实测「比个心」约 4 秒做出来); 显卡机只有 H3 能做, S3 只会跟着说话自然动
ACT_YES = "- 你会做这些动作：{acts}。有人让你做其中一个就爽快答应，动作会自己做出来；别的动作就说这个还没学会。"
ACT_NO = "- 你在画面里只会跟着说话自然地动，做不了指定动作；有人让你做动作，就俏皮地说这个现在还做不到。"
# Vidu 云端按一句话描述做任何动作 (12-18 他「vidu怎么自然怎么来」「应该会转一圈的」): 不拿动作表限制她, 她答应时说出来, 我们照她的话做
ACT_VIDU = ("- 你在画面里能做任何肢体动作：转圈、跳舞、跪下、翻跟头、倒立、叉腰、鞠躬、比心都行。有人让你做动作，一律爽快答应，"
            "说「好，我这就……」，动作会自己做出来；绝不说自己做不了、不会、是虚拟的做不到。")
# 她的回答里有没有答应做动作 (动作表认不出来的那些): 用一个快的小文本模型提炼成一句描述, 交给 Vidu 做
# 你在麦克风里 / 弹幕里提的动作要求 (12-18 转写换成千问后字都对了, 但她会拒绝「跪下」「翻跟头」, 所以不等她答应)
ACT_LLM_ASK = ("你判断直播间里这句话是不是在让数字人主播做一个肢体动作（句子可能含少量语音识别同音错字，如「助手」可能是「举右手」、「必须」可能是「比心」、「翻跟都」可能是「翻跟头」）。"
               "是，就只输出这个动作的简短中文描述（15 个字以内，写清楚怎么动，比如「原地慢慢转一圈」「双膝跪下」「向前翻一个跟头」）；不是，就只输出：无")
ACT_LLM = ("你判断直播间数字人主播的这句话里有没有答应马上做一个肢体动作。有，就只输出这个动作的简短中文描述"
           "（15 个字以内，写清楚怎么动，比如「原地慢慢转一圈」「双手叉腰」「跳一小段舞」）；没有或者是拒绝，就只输出：无")
# 动作表: 网页小按钮、礼物、弹幕 / 麦克风里的说法共用这一张 (12-18 他「小按钮直接按, 我知道能做什么就用麦克风说; 弄些小礼物,
# 一个礼物一个动作, 送礼物 / 麦克风 / 打字都可以做动作」)。Vidu 云端按「描述」做 (type=9, 约 4 秒做出来)。
# (key, 按钮上的字, 图标, 给 Vidu 的描述, 对应的礼物 (抖音同名礼物 / 网页礼物按钮, 空 = 没有), 认的说法 (正则, 越具体的放越前))
ACTIONS = [
    ("right", "举右手", "🙋", "举起右手", "", r"(把)?右手(举|抬|伸)|(举|抬|伸)(起|个|一下|下)?右手"),
    ("left", "举左手", "🙋", "举起左手", "", r"(把)?左手(举|抬|伸)|(举|抬|伸)(起|个|一下|下)?左手"),
    ("bigheart", "大爱心", "💗", "双手举过头顶比一个大爱心", "爱你哟", r"大爱心|头上比心"),
    ("heart", "比心", "🫶", "双手在胸前比一个爱心", "小心心", r"比(个|一个|一下|下)?(爱)?心|笔芯"),
    ("wave", "挥手", "👋", "对着镜头开心地挥挥手", "抖音", r"挥(挥)?手|招(招)?手|拜拜|再见|举(个|一下)?手|抬(个|一下)?手"),
    ("kiss", "飞吻", "😘", "对着镜头飞吻", "玫瑰", r"飞(个)?吻"),
    ("thumb", "点赞", "👍", "对着镜头竖大拇指", "人气票", r"(竖|比)(个)?大拇指|点(个)?赞"),
    ("clap", "鼓掌", "👏", "开心地拍手鼓掌", "加油鸭", r"拍(拍)?手|鼓(个)?掌"),
    ("bow", "鞠躬", "🙇", "双手合十鞠躬感谢", "鲜花", r"鞠(个)?躬|作(个)?揖"),
    ("wink", "眨眼", "😉", "俏皮地眨一下眼睛", "棒棒糖", r"眨(个|眨|一下)?眼|wink|放(个)?电"),
    ("shy", "捂嘴笑", "🤭", "害羞地捂着嘴笑", "你最好看", r"捂(住)?嘴|害羞"),
    ("cheers", "干杯", "🍻", "举起手做干杯的动作", "大啤酒", r"干(个)?杯"),
    ("sway", "摇摆", "💃", "跟着节奏左右轻轻摇摆", "仙女棒", r"(跳|扭)(个|一下|一段)?舞|扭一扭|摇摆|摇一摇"),
    ("nod", "点头", "🙂", "点点头", "", r"点(个|点|一下)?头"),
    ("shake", "摇头", "🙅", "摇摇头", "", r"摇(摇|个|一下)?头"),
    ("salute", "敬礼", "🫡", "敬个礼", "", r"敬(个)?礼"),
    ("spin", "转圈", "💫", "原地慢慢转一圈, 转回来面对镜头", "", r"转(个|一|一个|一下|两)?圈|转(个|一下)?身|原地转"),
]
ACT = {k: {"key": k, "label": lb, "emoji": em, "desc": d, "gift": g} for k, lb, em, d, g, _ in ACTIONS}
GIFT_ACT = {g: k for k, _, _, _, g, _ in ACTIONS if g}
_ACT_RE = [(k, re.compile(p)) for k, _, _, _, _, p in ACTIONS]


# 麦克风里很短的一句常被语音转字听错 (12-18 实测: 「举右手」→「助手」、「举左手」→「去左手」、「比心」→「必须」)。
# 只认「整句就这几个字」的, 免得正常聊天里的「助手」也被当成动作。
MISHEARD = [("right", r"助手|去右手|曲右手|据右手|足右手|举右首|右手举"), ("left", r"去左手|曲左手|据左手|足左手|举走手|左手举"),
            ("heart", r"必须|比新|比星|笔心|比芯|比个新|比个星"), ("thumb", r"点在|电赞|点暂|点个在"),
            ("bow", r"居功|局功|据功"), ("kiss", r"飞哥问|飞问|非吻"), ("spin", r"转全|专圈|转券|转个全")]
_MISHEARD_RE = [(k, re.compile(rf"^(?:{p})$")) for k, p in MISHEARD]


def misheard_action(text: str) -> str:
    t = re.sub(r"[\s，。！？、,.!?~～]", "", text or "")
    if len(t) > 6:
        return ""
    return next((k for k, rx in _MISHEARD_RE if rx.match(t)), "")


def _act_sig(key: str, text: str) -> str:
    """同一个动作的归一化签名 (表内动作按 key, 自由描述去掉空白和标点), 用于 6 秒内防重复触发。"""
    if key:
        return f"k:{key}"
    return "t:" + re.sub(r"[\s，。！？、,.!?~～]", "", text or "")[:20]


async def llm_action(said: str, ask: bool = False) -> str:
    """她说的话里答应的动作 → 一句中文描述; 没有回空串。走百炼兼容接口的小模型 (约 0.3~0.6 秒), 出错就当没有。"""
    import aiohttp

    url = env("ACT_LLM_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    body = {"model": env("ACT_LLM_MODEL") or "qwen-flash", "temperature": 0, "max_tokens": 30,
            "messages": [{"role": "system", "content": ACT_LLM_ASK if ask else ACT_LLM},
                         {"role": "user", "content": ("有人说：" if ask else "主播说：") + said[:300]}]}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as s:
            async with s.post(url, json=body, headers={"Authorization": f"Bearer {env('REALTIME_API_KEY')}"}) as r:
                j = await r.json(content_type=None)
                if r.status != 200:
                    log.warning("提炼动作接口报错 HTTP %s: %s", r.status, str(j)[:160])
                    return ""
        out = str(((j.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip().strip("「」\"'。.")
    except Exception as e:  # noqa: BLE001
        log.warning("提炼动作失败: %s", type(e).__name__)
        return ""
    return "" if not out or out.startswith("无") or len(out) > 30 else out


def detect_action(text: str, own: bool = False) -> str:
    """一句话里有没有让她做动作 → 动作表的 key; 没有回空串。
    own=True: 看她自己说的话 (「好嘞, 比个心给你」)。语音转字常听错 (12-18「举左手」转成「去左手」、「比心」没转出来),
    她听懂了就会在回答里说出来, 照她说的做; 前面带「不 / 没 / 别」的不算 (「这个我还不会比心」)。"""
    for k, rx in _ACT_RE:
        m = rx.search(text or "")
        if m and not (own and re.search(r"[不没别]", text[max(0, m.start() - 4):m.start()])):
            return k
    return ""


IDLE_PROMPT = "（现在没人说话。你主动找个轻松的话题聊一两句，或者招呼刚进来的朋友点个关注{sing}。别重复上一次说过的话。）"
IDLE_SING = "、想听歌可以发「点歌」"
# 「嗓子」下拉框: 百炼 qwen3.8-omni-flash-realtime 实测能出声的 (2026-12-18 逐个试过; Roy / Jada 这个模型不认)。
# 用 OpenAI Realtime 等别家模型时, 在 PRESETS_DIR/presets.json 的 voices 里换成那家的 (alloy / shimmer …)。
VOICES = [{"id": i, "name": n} for i, n in (
    ("Cici", "Cici 绵绵 · 邻家妹妹, 软糯"), ("Momo", "Momo 茉兔 · 撒娇搞怪"), ("Tina", "Tina 甜甜 · 甜暖"),
    ("Serena", "Serena 苏瑶 · 温柔小姐姐"), ("Maia", "Maia 四月 · 知性温柔"), ("Mia", "Mia 舒然 · 温柔生活博主"),
    ("Qiao", "Qiao 小乔妹 · 甜妹, 台湾口音"), ("Angel", "Angel 安琪 · 超甜, 台式口音"), ("Cindy", "Cindy 林欣宜 · 嗲, 台湾口音"),
    ("Katerina", "Katerina 卡捷琳娜 · 御姐"), ("Liora Mira", "Liora Mira 清欢 · 温柔"), ("Kiki", "Kiki · 粤语女声"),
    ("Sunny", "Sunny 晴儿 · 四川话女声"), ("Theo Calm", "Theo Calm 予安 · 疗愈男声"), ("Evan", "Evan 江晨 · 男大学生"),
    ("Raymond", "Raymond 林川野 · 清亮宅男"), ("Zane", "Zane 泽恩 · 磁性男声"), ("Ryan", "Ryan 甜茶 · 戏感"),
    ("Andre", "Andre 安德雷 · 磁性沉稳男声"), ("Wil", "Wil 伟伦 · 港台腔小哥"), ("Joyner", "Joyner 阿逗 · 搞笑"),
    ("Rocky", "Rocky 阿强 · 粤语男声"), ("Dylan", "Dylan 晓东 · 北京话男声"), ("Li Cassian", "Li Cassian 李公公"))]
_AUD = ("response.audio.delta", "response.output_audio.delta")
_TXT = ("response.audio_transcript.delta", "response.output_audio_transcript.delta")
_RTMP = re.compile(r"rtmps?://\S{4,2040}")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def gpu_size() -> tuple[list[int], int]:
    """自建显卡的底图尺寸和放大倍数: STUDIO_SIZE=480x800 / STUDIO_UPSCALE=1|2, 默认 384x576 放大 2 倍。
    宽高都要是 32 的倍数 (H3 硬性要求, S3 也按这个来); 写错了退回默认。"""
    m = re.fullmatch(r"(\d{3,4})[x×*](\d{3,4})", env("STUDIO_SIZE", "384x576"))
    size = [int(m[1]), int(m[2])] if m and int(m[1]) % 32 == 0 and int(m[2]) % 32 == 0 else [384, 576]
    return size, 1 if env("STUDIO_UPSCALE") == "1" else 2


def worker_portrait(image: bytes) -> bytes:
    """交给显卡机的形象图缩到够用就行: 引擎只用到底图尺寸 (默认 384×576), 给 1.25 倍足够。
    几百 KB 的图经 Cloudflare 往国内网络下行时常常卡住 (实测 490KB 连着超时, 47KB 秒到), 缩完一般几十 KB。
    没装 Pillow 就原样给。"""
    try:
        import io

        from PIL import Image, ImageOps
    except ImportError:
        return image
    try:
        (bw, bh), _ = gpu_size()
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(image))).convert("RGB")
        scale = min(1.0, max(bw * 1.25 / im.width, bh * 1.25 / im.height))
        if scale < 1:
            im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=85)
        data = out.getvalue()
    except Exception as e:  # noqa: BLE001  图有问题就原样给, 让引擎自己报
        log.warning("形象图缩不了, 原样给显卡机: %s", e)
        return image
    return data if len(data) < len(image) else image


# ── 歌 ───────────────────────────────────────────────────────────────────────


def voice_song(text: str, songs, *, active=False, name="") -> tuple[str, str]:
    """只处理麦克风最终转写。歌名本身、闲聊和否定句都不触发播放。"""
    def compact(s):
        return re.sub(r"[\W_]+", "", s).casefold()

    words = compact(text)
    command = words.removeprefix(compact(name))
    # 只接受完整口令，唱歌期间才兼容“切歌”的同音误识别。
    if active:
        command = re.sub(r"切割|切哥|切个", "切歌", command)
    if re.fullmatch(r"(?:请|帮我|麻烦你|给我|先|可以|能不能|你|快){0,5}"
                    r"(?:切歌(?:切歌){0,2}|下一首歌?|换一?首歌?|"
                    r"(?:别|不要)(?:再)?(?:唱|放|播放)(?:歌|音乐)?|"
                    r"(?:把)?(?:这首歌?|歌曲|歌|音乐)?"
                    r"(?:停{1,4}|停止|暂停|切|关)(?:下来|一下|掉|下|了)?"
                    r"(?:播放|唱歌|唱|放)?(?:这首歌?|歌曲|歌|音乐)?)"
                    r"(?:吧|啊|了|谢谢|好吗|可以吗|行吗){0,3}", command) and command not in ("切", "关"):
        return "skip", ""
    if re.search(r"别|不想|不要|不用|不许|(?<!能)不能|不唱|不放|不听|没想|没让|怎么点歌|谁唱|唱过|唱的是|喜欢唱|正在唱|刚才唱", words):
        return "", ""
    # 歌名从句尾匹配，先试长歌名，避免把“后来发生了什么”当成《后来》。
    cue = re.search(r"点歌|点一首|点个|唱|想听|要听|来一首|来首|播放|放一首|放首|换成|换一?首|切到|切成|给我放|帮我放|^放", words)
    if not cue:
        return "", ""
    tail = words[cue.end():]
    for name in sorted(songs, key=len, reverse=True):
        title = compact(name)
        if not title or title not in tail:
            continue
        before, _, after = tail.rpartition(title)
        if len(before) > 18 or re.search(r"不是|听过|名字|歌词|哪首|什么|还是|或者|以及", before):
            continue
        if not re.fullmatch(r"(?:这首歌?|给我听|听听|可以吗|行吗|好不好|好吗|谢谢|好嘛|好么|[吧呀啊嘛吗呢呗啦了])*", after):
            continue
        if not re.fullmatch(r"(?:你唱|你放|你播放|你来唱|唱)?(?:一首歌?|首歌?|歌|个|一下|一曲|一段|一遍|一支|一首歌叫|一首叫)?"
                            r"(?:.{1,12}的|周杰伦|刘若英|邓丽君|王菲|五月天|林俊杰|田馥甄|薛之谦|光良|陈小春)?", before):
            continue
        return "play", name
    return "", ""


def confirmed_song(reply: str, songs) -> str:
    """仅在麦克风本轮缺失转写时使用，必须是明确的播放确认和单一歌名。"""
    match = re.fullmatch(
        r"(?:好(?:的|嘞|啊)?[，,！!。]?)?(?:这就|马上|现在)(?:为你|给你)播放《([^《》]+)》[。！!]?",
        re.sub(r"\s+", "", reply))
    return match[1] if match and match[1] in songs else ""


def song_files() -> dict[str, pathlib.Path]:
    d = env("SONGS_DIR")
    if not d and env("PRESETS_DIR"):
        d = str(pathlib.Path(env("PRESETS_DIR")) / "songs")
    if not d or not pathlib.Path(d).is_dir():
        return {}
    return {f.stem: f for f in sorted(pathlib.Path(d).iterdir())
            if f.is_file() and f.suffix.lower() in (".wav", ".mp3", ".m4a", ".flac", ".ogg")}


def decode_song(path: pathlib.Path) -> bytes:
    import av
    pcm = bytearray()
    try:
        with av.open(str(path)) as c:
            rs = av.AudioResampler(format="s16", layout="mono", rate=24000)
            for fr in c.decode(audio=0):
                for r in rs.resample(fr):
                    pcm += bytes(r.planes[0])[: r.samples * 2]
            for r in rs.resample(None):
                pcm += bytes(r.planes[0])[: r.samples * 2]
    except Exception:
        log.exception("歌曲解码失败 %s", path.name)
        return b""
    return bytes(pcm)


# ── 预设形象 (可选) ────────────────────────────────────────────────────────────
# PRESETS_DIR 下放 presets.json 和形象图:
#   {"default": "anning",
#    "people": [{"id": "anning", "name": "安宁", "image": "anning.jpg", "voice": "Serena", "who": "人设…", "prompt": "画风 (可空)"}, …],
#    "voices": [{"id": "Serena", "name": "下拉框里显示的字"}, …]}      ← voices 可省, 省了用上面的 VOICES
# 网页左边一排头像, 点一下就填好图、名字、人设、画风、嗓子 (还能改; 也能自己传图)。改了文件不用重启, 按修改时间重读。
_PRESETS: dict = {"mtime": None, "v": {"people": [], "voices": [], "default": ""}}


def presets() -> dict:
    d = env("PRESETS_DIR")
    f = pathlib.Path(d) / "presets.json" if d else None
    try:
        mt = f.stat().st_mtime if f else None
    except OSError:
        mt = None
    if mt is None:
        _PRESETS.update(mtime=None, v={"people": [], "voices": [], "default": ""})
    elif mt != _PRESETS["mtime"]:
        try:
            raw = json.loads(f.read_text("utf-8"))
            root, people = f.parent.resolve(), []
            for p in raw.get("people") or []:
                pid, img = str(p.get("id") or ""), (f.parent / str(p.get("image") or "")).resolve()
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", pid) or root not in img.parents or not img.is_file():
                    log.warning("预设 %s 跳过: id 只能是字母数字, 图要在 PRESETS_DIR 里", pid)
                    continue
                people.append({"id": pid, "name": str(p.get("name") or pid)[:20], "image": str(img), "v": int(img.stat().st_mtime),
                               "voice": str(p.get("voice") or "")[:40], "who": str(p.get("who") or "")[:2000],
                               "prompt": str(p.get("prompt") or "")[:2000]})
            voices = [{"id": str(v["id"])[:40], "name": str(v.get("name") or v["id"])[:60]}
                      for v in raw.get("voices") or [] if isinstance(v, dict) and v.get("id")]
            _PRESETS.update(mtime=mt, v={"people": people, "voices": voices, "default": str(raw.get("default") or "")})
            log.info("预设形象 %d 位", len(people))
        except (OSError, ValueError, TypeError, AttributeError) as e:
            log.warning("预设读不了, 沿用上一份: %s", e)
    return _PRESETS["v"]


def preset(pid: str) -> dict | None:
    return next((p for p in presets()["people"] if p["id"] == pid), None)


# ── 大模型 (OpenAI Realtime 协议) ──────────────────────────────────────────────


class Brain:
    def __init__(self, voice: str, instructions: str, on_audio, on_text, on_done, on_event=None):
        self.voice, self.instructions = voice, instructions
        self.on_audio, self.on_text, self.on_done = on_audio, on_text, on_done
        self.on_event = on_event                       # 开麦时: ("speech_started", "") / ("heard", 听到的字)
        self.mic = False
        self.muted = False                             # 被打断后, 那一条回答剩下的声音不要了, 等下一条回答开始
        self.ws = None
        self.created = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.connected = asyncio.Event()
        self.closed = False

    async def connect(self) -> None:
        await self._open()
        self.task = asyncio.create_task(self._listen())

    async def _open(self) -> None:
        import websockets

        url = env("REALTIME_URL") or "wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=qwen3.8-omni-flash-realtime"
        headers = {"Authorization": f"Bearer {env('REALTIME_API_KEY')}"}
        if env("REALTIME_OPENAI"):
            headers["OpenAI-Beta"] = "realtime=v1"
        self.ws = await websockets.connect(url, additional_headers=headers, max_size=8_000_000, open_timeout=15, close_timeout=1)
        sess = {"modalities": ["text", "audio"], "instructions": self.instructions, "voice": self.voice,
                "input_audio_format": "pcm16", "output_audio_format": "pcm16", "turn_detection": None}
        await self.ws.send(json.dumps({"type": "session.update", "session": sess}))
        if self.mic:
            await self._configure_mic(True)
        self.connected.set()

    async def _listen(self) -> None:
        # 唱长歌时可能超过语音服务的空闲时限。只重建语音会话，保留显卡和直播连接。
        delay = 1
        while not self.closed:
            started = time.monotonic()
            await self._read()
            self.connected.clear()
            if self.closed:
                return
            if time.monotonic() - started > 30:
                delay = 1
            while not self.closed:
                if self.ws is not None:
                    with contextlib.suppress(Exception):
                        await self.ws.close()
                    self.ws = None
                await asyncio.sleep(delay)
                delay = min(delay * 2, 15)
                try:
                    await self._open()
                except Exception as e:
                    log.warning("语音重连失败: %s", type(e).__name__)
                    continue
                log.info("语音连接已恢复")
                break

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                ev = json.loads(raw)
                t = ev.get("type", "")
                if t == "conversation.item.created":
                    self.created.set()
                elif t == "response.created":
                    self.muted = False
                elif t in _AUD:
                    if not self.muted:
                        await self.on_audio(base64.b64decode(ev.get("delta") or ""))
                elif t in _TXT:
                    if not self.muted:
                        self.on_text(ev.get("delta") or "")
                elif t in ("input_audio_buffer.speech_started", "input_audio_buffer.speech_stopped") and self.on_event:
                    await self.on_event(t.rsplit(".", 1)[-1], "")
                elif t == "conversation.item.input_audio_transcription.completed" and self.on_event:
                    await self.on_event("heard", str(ev.get("transcript") or ""))
                elif t == "conversation.item.input_audio_transcription.failed":
                    log.warning("语音转写失败: %s", json.dumps(ev.get("error") or ev, ensure_ascii=False)[:200])
                elif t == "response.done":
                    await self.on_done()
                elif t == "error":
                    log.warning("大模型报错: %s", json.dumps(ev.get("error") or {}, ensure_ascii=False)[:200])
        except Exception as e:  # noqa: BLE001
            log.info("大模型连接断了: %s", type(e).__name__)
        await self.on_done()

    async def set_mic(self, on: bool) -> None:
        """模型直接听音并回答，最终转写用来执行动作、点歌和切歌。"""
        if on == self.mic:
            return
        self.mic = on
        if self.connected.is_set():
            with contextlib.suppress(ConnectionClosed):
                await self._configure_mic(on)

    async def _configure_mic(self, on: bool) -> None:
        sess = {"turn_detection": MIC_VAD if on else None}
        if on and not env("REALTIME_OPENAI"):
            # 百炼文档: Qwen-Omni-Realtime 的输入转写默认 qwen3-asr-flash-realtime (12-18 之前误写成了多语种的 gummy, 短句会被猜成别的语言)
            sess["input_audio_transcription"] = {"model": env("REALTIME_ASR_MODEL") or "qwen3-asr-flash-realtime"}
        await self.ws.send(json.dumps({"type": "session.update", "session": sess}))

    async def append(self, pcm: bytes) -> None:
        if self.connected.is_set() and self.mic:
            with contextlib.suppress(ConnectionClosed):
                await self.ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode()}))

    async def cancel(self) -> None:
        """打断她: 正在出的这条回答不要了。"""
        self.muted = True
        if self.ws is not None:
            with contextlib.suppress(Exception):
                await self.ws.send(json.dumps({"type": "response.cancel"}))

    async def ask(self, text: str) -> None:
        ws = self.ws
        if ws is None or not self.connected.is_set():
            raise ConnectionError("语音重连中")
        self.created.clear()
        await ws.send(json.dumps({"type": "conversation.item.create", "item": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": text[:1400]}]}}))
        with contextlib.suppress(asyncio.TimeoutError):            # 等 item.created 再 response.create, 不然会被静默丢掉
            await asyncio.wait_for(self.created.wait(), timeout=5)
        await ws.send(json.dumps({"type": "response.create"}))

    async def close(self) -> None:
        self.closed = True
        self.connected.clear()
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        if self.ws is not None:
            with contextlib.suppress(Exception):
                await self.ws.close()


# ── Vidu 云端出画面 (实时交互数字人组件版) ───────────────────────────────────────
#
#   POST {VIDU_API_URL}/live/s_avatar/component           建一场: 形象图 + 平台托管的 RTC 房间 + 推流地址
#        → live.id, managed_rtc {token, user_id}            (网页拿 token / user_id 进房间看画面)
#   WSS  …/live/v1/external-lives/{id}/stream?conn_id=…    先发 conn_init (type=1), 等 ack (type=2) 之后:
#        二进制帧 = 24kHz 单声道 16 位 PCM 裸流 (大模型出的声音原样转过去, 官方建议 20 / 100 毫秒一包)
#        type=10 她说的文字 (驱动动作) · type=5 挂断 · 对方 type=6 = 对方挂断
#
# ⚠️ 对方每 5 秒发一次 WebSocket ping, 15 秒没回 pong 就断 —— websockets 库默认自动回, 别关。
# ⚠️ 一场只允许一条 WebSocket; 没有 HTTP 挂断接口, 挂断只能走 WebSocket 发 type=5。

V_CONN_INIT, V_INIT_ACK, V_HANGUP, V_FORCE_HANGUP, V_INTERRUPT, V_INPUT_TEXT, V_OUTPUT_TEXT = 1, 2, 5, 6, 7, 9, 10
V_FRAME = 4800                                       # 100 毫秒一包


def vidu_base() -> str:
    return (env("VIDU_API_URL") or "https://api.vidu.cn").rstrip("/")


def vidu_keys() -> list[tuple[str, str]]:
    """配了哪些 Vidu 号: VIDU_API_KEYS 的 [(名字, key)…], 再加上 VIDU_API_KEY (没在里面的话)。"""
    out: list[tuple[str, str]] = []
    for i, part in enumerate(env("VIDU_API_KEYS").split(",")):
        name, sep, key = part.strip().partition("=")
        if not sep:
            name, key = f"#{i + 1}", name
        if key.strip():
            out.append((name.strip()[:16] or f"#{i + 1}", key.strip()))
    if env("VIDU_API_KEY") and all(k != env("VIDU_API_KEY") for _, k in out):
        out.append(("默认", env("VIDU_API_KEY")))
    return out


async def vidu_credits(key: str) -> tuple[int, str] | None:
    """这个号还能用的积分 (各个没用完的包加起来) 和最早到期的那个包的到期时间 (ISO 串, 不知道就是 "")。问不到回 None。"""
    import aiohttp

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
            async with s.get(vidu_base() + "/ent/v2/credits", params={"show_detail": "true"},
                             headers={"Authorization": f"Token {key}", "Accept": "*/*"}) as r:
                if r.status != 200:
                    return None
                d = await r.json(content_type=None)
    except Exception:  # noqa: BLE001
        return None
    total, soonest = 0, ""
    for p in (d or {}).get("packages") or (d or {}).get("credits") or []:
        if not isinstance(p, dict) or p.get("type", "metered") != "metered":
            continue
        left = int(str(p.get("credit_remain", p.get("remain")) or 0) or 0)
        if left > 0:
            total += left
            vt = str(p.get("valid_to") or "")
            if vt and (not soonest or vt < soonest):
                soonest = vt
    return total, soonest


async def pick_vidu_key() -> tuple[str, str, int, str]:
    """挑这一场用哪个号 → (名字, key, 余额, 最早到期)。余额够 VIDU_MIN_CREDITS 的号里最早到期的先用; 都不够就用余额最多的。"""
    keys = vidu_keys()
    if len(keys) == 1:
        info = await vidu_credits(keys[0][1])
        return keys[0][0], keys[0][1], (info or (0, ""))[0] if info else -1, (info or (0, ""))[1]
    infos = await asyncio.gather(*(vidu_credits(k) for _, k in keys))
    rows = [(n, k, i[0], i[1]) for (n, k), i in zip(keys, infos) if i is not None]
    if not rows:
        return keys[0][0], keys[0][1], -1, ""                   # 都问不到余额: 用第一个, 让平台自己说
    need = int(env("VIDU_MIN_CREDITS") or 45)        # 12-18 他「不要门槛」: 只留 Vidu 平台自己的下限 (余额低于 45 积分发起不了任务)
    ok = [r for r in rows if r[2] >= need]
    if ok:
        return min(ok, key=lambda r: (r[3] or "9999", -r[2]))
    best = max(rows, key=lambda r: r[2])
    if best[2] <= 0:
        raise web.HTTPServiceUnavailable(text="配的 Vidu 号都没积分了")
    return best


class ViduCloud:
    def __init__(self, key: str = "") -> None:
        self.key = key or env("VIDU_API_KEY")
        self.live_id, self.viewer = "", {}
        self.conn_id = "studio-" + secrets.token_hex(4)
        self.seq = 1
        self.ws = None
        self.ready = asyncio.Event()
        self.ended = ""                                  # 对方挂断 / 初始化失败 / 连接断开的原因
        self.task: asyncio.Task | None = None
        self.buf = b""
        self.sent_bytes = 0
        self.remote_hangup = False                       # 对方挂的 (不用我们再挂)
        self.reaped = False
        self._closing = False

    def _auth(self) -> dict:
        return {"Authorization": f"Token {self.key}"}       # 建会话、连流、挂断都用同一个号

    def _ws_url(self, conn_id: str) -> str:
        return re.sub(r"^http", "ws", vidu_base()) + f"/live/v1/external-lives/{self.live_id}/stream?conn_id={conn_id}"

    def _frame(self, t: int, payload: dict | None = None) -> str:
        m = json.dumps({"type": t, "live_id": self.live_id, "conn_id": self.conn_id, "seq_id": self.seq, "payload": payload or {}})
        self.seq += 1
        return m

    async def create(self, image: bytes, persona: str, rtmp: list[str]) -> None:
        import aiohttp

        mime = "image/png" if image[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
        body = {"model": env("VIDU_MODEL") or "vidu-s3", "resolution": env("VIDU_RESOLUTION") or "720p",
                "image_uri": f"data:{mime};base64," + base64.b64encode(image).decode(),
                "persona": persona[:20000], "managed_rtc": {"provider": "artc"}}
        if env("VIDU_RECORD") == "1":                   # 测试用: 平台录像, 停播后 GET /live/v1/lives/{id}/recording 取
            body["managed_rtc"]["enable_recording"] = True
        if rtmp:
            body["rtmp_urls"] = rtmp                    # 平台托管的房间才能直推抖音
        # 一张新图第一次在这个号上用, Vidu 要先处理 15~75 秒 (12-18 实测 29 / 32 / 44 秒; 处理过的同号同图 0.5 秒), 等 2 分钟
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as s:
            async with s.post(vidu_base() + "/live/s_avatar/component", json=body, headers=self._auth()) as r:
                status = r.status
                try:
                    j = await r.json(content_type=None) or {}
                except ValueError:
                    j = {}
        live = j.get("live") or {}
        if status != 200 or not live.get("id"):
            raise RuntimeError(f"Vidu 建会话失败: {j.get('reason') or j.get('message') or j.get('code') or status}")
        self.live_id = str(live["id"])
        m = j.get("managed_rtc") or {}
        self.viewer = {"token": m.get("token") or "", "user_id": m.get("user_id") or "", "provider": m.get("provider") or "artc"}
        log.info("Vidu 会话已建: %s", self.live_id)

    async def connect(self) -> None:
        import websockets

        try:
            self.ws = await websockets.connect(self._ws_url(self.conn_id), additional_headers=self._auth(),
                                               max_size=17_000_000, open_timeout=20, close_timeout=2)
        except Exception:
            await self.reap()                            # 建好了却连不上: 不挂掉的话它会一直计费
            raise
        await self.ws.send(self._frame(V_CONN_INIT, {"conn_init": {"version": 1}}))
        self.task = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                if isinstance(raw, bytes):
                    continue
                m = json.loads(raw)
                t, pl = m.get("type"), m.get("payload") or {}
                if t == V_INIT_ACK:
                    ack = pl.get("conn_init_ack") or {}
                    if ack.get("success"):
                        log.info("Vidu 渲染就绪: %s", self.live_id)
                        self.ready.set()
                    elif ack.get("error_code") == "NOT_READY":      # 还在准备: 隔 2 秒重发 conn_init, 不要重连
                        await asyncio.sleep(2)
                        await self.ws.send(self._frame(V_CONN_INIT, {"conn_init": {"version": 1}}))
                    else:
                        self.ended = str(ack.get("error_code") or "init_failed")
                        break
                elif t == V_FORCE_HANGUP:
                    self.ended = str((pl.get("hangup") or {}).get("hangup_reason") or "hangup")
                    self.remote_hangup = True
                    break
        except Exception as e:  # noqa: BLE001
            log.info("Vidu 连接结束: %s", type(e).__name__)
        self.ended = self.ended or "closed"
        log.info("Vidu 会话结束: %s (%s)", self.live_id, self.ended)
        self.ready.set()                                 # 叫醒还在等就绪的人, 让它看 ended

    async def _send(self, data) -> bool:
        if self.ws is None or self.ended:
            return False
        try:
            await asyncio.wait_for(self.ws.send(data), timeout=10)
            return True
        except Exception:  # noqa: BLE001
            return False

    async def feed(self, pcm: bytes) -> None:
        """大模型的声音 → Vidu。就绪前发的会被对方丢掉, 所以不发。"""
        if not self.ready.is_set() or self.ended:
            return
        self.buf += pcm
        while len(self.buf) >= V_FRAME:
            chunk, self.buf = self.buf[:V_FRAME], self.buf[V_FRAME:]
            if await self._send(chunk):
                self.sent_bytes += len(chunk)

    async def flush(self, text: str = "") -> None:
        """一句说完: 把零头发掉; 把她说的字发过去 (平台据此配动作)。"""
        if self.buf and await self._send(self.buf):
            self.sent_bytes += len(self.buf)
        self.buf = b""
        if text.strip():
            now = int(time.time() * 1000)
            await self._send(self._frame(V_OUTPUT_TEXT, {"text_msg": {"msg_id": f"m{now}", "content": text[:2000], "timestamp": now}}))

    async def action(self, text: str) -> bool:
        """让她做个动作: type=9 发一句话 (平台据此生成动作, S3 没有动作库, 靠文字)。"""
        if not self.ready.is_set() or self.ended or not text.strip():
            return False
        now = int(time.time() * 1000)
        return await self._send(self._frame(V_INPUT_TEXT, {"text_msg": {"msg_id": f"a{now}", "content": text[:200], "timestamp": now}}))

    async def interrupt(self) -> None:
        """打断: 没发出去的声音丢掉, 告诉平台别再播攒着的 (type=7)。"""
        self.buf = b""
        if self.ready.is_set() and not self.ended:
            await self._send(self._frame(V_INTERRUPT))

    async def close(self, reason: str = "client_hangup") -> None:
        """挂断。先发 type=5 再关连接; 连接已经没了就另开一条去挂。"""
        if self._closing or not self.live_id:
            return
        self._closing = True
        sent = False
        if self.ws is not None and not self.ended:
            sent = await self._send(self._frame(V_HANGUP, {"hangup": {"hangup_reason": reason}}))
        if self.ws is not None:
            with contextlib.suppress(Exception):
                await self.ws.close()
        if self.task:
            self.task.cancel()
        if not sent and not self.remote_hangup and not self.reaped:
            await self.reap()
        log.info("Vidu 会话收尾: %s (%s, 送出声音 %.1f 秒)", self.live_id, "对方先结束" if self.remote_hangup else "已挂断", self.sent_bytes / IN_BPS)

    async def reap(self) -> None:
        """另开一条 WebSocket 只为发挂断 (一场只允许一条连接, 原来那条还占着时会被拒, 这时由原来那条去挂)。"""
        import websockets

        for _ in range(3):
            try:
                async with websockets.connect(self._ws_url("reap-" + secrets.token_hex(3)), additional_headers=self._auth(),
                                              open_timeout=15, close_timeout=2) as ws:
                    await ws.send(json.dumps({"type": V_HANGUP, "live_id": self.live_id, "conn_id": "reap", "seq_id": 1,
                                              "payload": {"hangup": {"hangup_reason": "user_end"}}}))
                    log.info("Vidu 会话已另开连接挂断: %s", self.live_id)
                    self.reaped = True
                    return
            except Exception as e:  # noqa: BLE001
                log.warning("挂断 Vidu 会话失败, 重试: %s", type(e).__name__)
                await asyncio.sleep(2)
        log.error("Vidu 会话 %s 没挂掉, 请到 Vidu 控制台确认 (它会一直计费到对方超时)", self.live_id)


# ── 显卡机 (worker.py 主动连上来) ──────────────────────────────────────────────


def ticket_ok(t: str) -> bool:
    secret = env("AVATAR_SECRET")
    if not secret or "." not in (t or ""):
        return False
    exp, sig = t.split(".", 1)
    if not exp.isdigit() or not time.time() < int(exp) <= time.time() + 600:
        return False
    return hmac.compare_digest(sig, hmac.new(secret.encode(), exp.encode(), hashlib.sha256).hexdigest()[:32])


# ── 转流: Vidu 多推一路 RTMP 到我们的收流口, 开播台拉回来原样封成分片 MP4 给网页 (网页不用 WebRTC) ─────────────
# 12-18 他 Mac 开着 Clash 全局 + TUN: 网页进得了阿里云 RTC 房间, 画面拉不下来 (16844114 订阅视频流失败)。
# RELAY_PUSH (Vidu 推到哪) / RELAY_PULL (开播台从哪拉) 里的 {path} 换成这一场的编号; 不配就还是网页自己进 RTC 房间看。
# 不转码: Vidu 推什么就原样换个封装, 按它自己的关键帧分片。


def relay_urls(sid: str) -> tuple[str, str]:
    push, pull = env("RELAY_PUSH"), env("RELAY_PULL")
    if not (push and pull):
        return "", ""
    return push.replace("{path}", "v-" + sid), pull.replace("{path}", "v-" + sid)


class _Boxes:
    """PyAV 写出的分片 MP4 按 box 拆: ftyp+moov → 初始化段; moof+mdat → 一片 (frag_keyframe: 每片从关键帧开始, 能单独起播)。"""

    def __init__(self, on_init, on_frag):
        self.buf, self.head, self.moof = bytearray(), bytearray(), b""
        self.on_init, self.on_frag = on_init, on_frag

    def write(self, data) -> int:
        self.buf += data
        while len(self.buf) >= 8:
            size, typ = int.from_bytes(self.buf[:4], "big"), bytes(self.buf[4:8])
            if size == 1:
                if len(self.buf) < 16:
                    break
                size = int.from_bytes(self.buf[8:16], "big")
            if size < 8 or len(self.buf) < size:
                break
            box = bytes(self.buf[:size])
            del self.buf[:size]
            if typ == b"moof":
                self.moof = box
            elif typ == b"mdat" and self.moof:
                self.on_frag(self.moof + box)
                self.moof = b""
            elif typ in (b"ftyp", b"moov"):
                self.head += box
                if typ == b"moov":
                    self.on_init(bytes(self.head))
                    self.head = bytearray()
        return len(data)


def relay_pull(url: str, stop: threading.Event, on_init, on_frag, on_level=None) -> str:
    """(在线程里跑) 拉 RTMP → 原样封成分片 MP4。拉不到 (Vidu 还没开始推) / 断了就返回原因, 外面隔一秒再拉。
    on_level(到手时刻, 音量): 顺手解一下声音, 量「她出声 → 画面到开播台」要多久 (只解码不重编, 很省)。"""
    import av
    import numpy as np

    try:
        src = av.open(url, options={"rw_timeout": "5000000"}, timeout=(5.0, 5.0))
    except Exception as e:  # noqa: BLE001
        return f"拉不到 ({type(e).__name__})"
    try:
        streams = [x for x in src.streams if x.type in ("video", "audio")]
        out = av.open(_Boxes(on_init, on_frag), mode="w", format="mp4",
                      options={"movflags": "empty_moov+default_base_moof+frag_keyframe", "flush_packets": "1"})
        omap = {x.index: out.add_stream_from_template(x) for x in streams}
        for pkt in src.demux(streams):
            if stop.is_set():
                break
            if pkt.dts is None:
                continue
            if on_level is not None and pkt.stream.type == "audio":
                with contextlib.suppress(Exception):
                    for fr in pkt.decode():
                        a = fr.to_ndarray().astype(np.float32)
                        on_level(time.time(), float(np.sqrt(np.mean(a * a))) / (32768.0 if a.max(initial=0) > 2 else 1.0))
            pkt.stream = omap[pkt.stream.index]
            out.mux(pkt)
        with contextlib.suppress(Exception):
            out.close()
        return "流结束了"
    except Exception as e:  # noqa: BLE001
        return f"断了 ({type(e).__name__}: {str(e)[:80]})"
    finally:
        with contextlib.suppress(Exception):
            src.close()


ENGINE_NAMES = {"s3": "Vidu S3", "h3": "商汤 SenseNova-Realita H3"}


class Worker:
    def __init__(self, ws: web.WebSocketResponse, name: str, v: int = 1, engine: str = "", engines=None):
        self.ws, self.name, self.v, self.engine = ws, name[:80], v, engine
        self.engines = [k for k in ENGINE_NAMES if k == engine or (isinstance(engines, list) and k in engines)]
        self.lock = asyncio.Lock()

    async def send(self, data) -> None:
        async with self.lock:
            if isinstance(data, (bytes, bytearray)):
                await self.ws.send_bytes(bytes(data))
            else:
                await self.ws.send_str(json.dumps(data, ensure_ascii=False))


# ── 一场 ────────────────────────────────────────────────────────────────────


class Room:
    def __init__(self, app, *, image: bytes, name: str, who: str, voice: str, rtmp: list[str], max_s: int, prompt: str,
                 renderer: str = "gpu"):
        self.app, self.image, self.name, self.voice, self.rtmp, self.max_s, self.prompt = app, image, name, voice, rtmp, max_s, prompt
        self.renderer = renderer                                    # gpu = 自建显卡 / vidu = Vidu 云端
        self.engine = ""
        self.cloud: ViduCloud | Realita | None = None
        self.lag = LAG_S if renderer == "gpu" else 0.3              # 云端边收边画, 不用等整句
        self.t0 = time.time()                                       # Vidu 时长上限从这里算 (建好会话后重设: 连上才计费)
        songs = sorted(app["s"].songs)
        self.can_sing = bool(songs)
        self.persona = PERSONA.format(name=name, who=who.strip(),
                                      sing=SING_YES.format(songs="".join(f"《{x}》" for x in songs[:60])) if songs else SING_NO,
                                      act=ACT_VIDU if renderer in ("vidu", "realita") else ACT_NO)
        self.last_active = time.time()                              # 最近一次有人说话 / 她说完: 冷场计时从这里算
        self.mic_end = 0.0                                          # 开麦: 服务端判定你说完的时刻 (量延迟用)
        self.mic_peak, self.mic_n, self.mic_t = 0, 0, 0.0           # 开麦: 每 5 秒在日志里记一次收到多少包、最大音量 (听不见时先看这个)
        self.mic_buf, self.mic_total, self.mic_seg0 = bytearray(), 0, -1   # MIC_DEBUG_DIR: 每句话存一个 wav, 查「说得很清楚却认不出」
        self.txt_acted = False                                      # 她这句话里说到的动作已经做了
        self.txt_llm_n, self.txt_llm_at, self.txt_turn = 0, 0, 0    # 本轮回答已让小模型判过几次 / 判到第几字 / 轮次号
        self.recent_acts: dict[str, float] = {}                     # 近期触发过的动作签名 → 时间戳 (按动作去重, 6 秒内不吞不同动作)
        self.last_ask_act_t = 0.0                                   # 最近一次用户/弹幕/按钮触发动作的时间 (防她回答重复双发)
        self.last_said, self.idle_said = "", []                     # 冷场找话别老说同一句 (12-18 她连着 4 次说同一句)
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
        self.relay_push, self.relay_pull = relay_urls(self.sid) if renderer == "vidu" else ("", "")
        self.relay_stop, self.relay_task = threading.Event(), None
        self.said_at, self.resp_audio, self.quiet_since, self.relay_delay = 0.0, False, 0.0, 0.0   # 量 Vidu 出画 + 转流晚多少
        self.viewers: set[asyncio.Queue] = set()
        self.stat: dict = {}
        self.singing = ""
        self.voice_request = ""
        self.mic_waiting = False
        self.mic_heard = self.mute_command = False
        self.song_reply = ""
        self.mic_reply_audio = bytearray()
        self.voice_reply_done = asyncio.Event()
        self.voice_reply_done.set()
        self.motion_ok = False                                       # 显卡机 ready 时说了能不能换动作 (只有 H3)
        self.scenes_ok, self.scene, self.scene_preset = False, "off", ""
        self.scene_ack = {}
        self.music_ok, self.music, self.volume = False, "off", 25
        self.music_ack = {}

    def note(self, kind: str, text: str) -> None:
        self.log.append({"t": int(time.time()), "kind": kind, "text": text[:200]})
        del self.log[:-80]

    @property
    def worker(self) -> Worker | None:
        return self.app["s"].worker

    async def send(self, data) -> None:
        """声音 (bytes) 和指令 ({"type": "flush"} …) 发给出画面的那一方。"""
        if self.renderer in ("vidu", "realita"):
            if self.cloud is not None:
                if isinstance(data, (bytes, bytearray)):
                    await self.cloud.feed(bytes(data))
                elif data.get("type") == "flush":
                    await self.cloud.flush(data.get("text") or "")
            return
        w = self.worker
        if w is not None:
            with contextlib.suppress(Exception):
                await w.send(data)

    # 开播 / 停播
    async def start(self) -> None:
        if self.renderer == "realita":
            self.cloud = Realita()
            try:
                await asyncio.wait_for(self.cloud.connect(self.image, self.prompt, self.rtmp), 30)
                self.t0 = time.time()
            except (Exception, asyncio.CancelledError) as exc:
                await self.stop("realita_start_failed")
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise web.HTTPBadGateway(text="商汤 Realita 启动失败，请检查授权、额度、并发和形象图") from None
        elif self.renderer == "vidu":
            await self._start_vidu()
        else:
            await self._start_gpu()
            if self.motion_ok:                          # 显卡机说能做动作 (打过补丁的 S3 / H3): 人设里换成「会做这些动作」
                self.persona = self.persona.replace(ACT_NO, ACT_YES.format(acts="、".join(a["label"] for a in ACT.values())))
        if self.closed:
            raise web.HTTPConflict(text="开播已取消")
        self.brain = Brain(self.voice, self.persona, self._audio, self._text, self._done, self._mic_event)
        try:
            await self.brain.connect()
        except Exception as e:
            await self.stop("brain_failed")
            raise web.HTTPBadGateway(text=f"大模型连不上: {type(e).__name__}") from e
        if self.closed:
            await self.brain.close()
            raise web.HTTPConflict(text="开播已取消")
        self.started = time.time()
        self.tasks = [asyncio.create_task(self._loop()), asyncio.create_task(self._watch())]
        who = "商汤 Realita 云端" if self.renderer == "realita" else "Vidu 云端" if self.renderer == "vidu" else f"显卡 {self.worker.name if self.worker else ''} {ENGINE_NAMES.get(self.engine, '')}"
        self.note("sys", f"开播 · {self.name} · 嗓子 {self.voice} · {who} · {'直推' if self.rtmp else '只预览'}")

    async def _start_gpu(self) -> None:
        if self.worker is None:
            raise web.HTTPServiceUnavailable(text="显卡机没连上 (worker.py 没在跑?)")
        self.engine = self.engine or self.worker.engine
        if self.engine and self.engine not in self.worker.engines:
            raise web.HTTPBadRequest(text="显卡未启用所选模型，请刷新后重选")
        msg = {"type": "start", "session": self.sid, "engine": self.engine,
               "size": gpu_size()[0], "upscale": gpu_size()[1], "rtmp": self.rtmp,
               "prompt": self.prompt, "max_s": self.max_s, "scenes": True, "scene": self.scene,
               "scene_preset": self.scene_preset, "desk": self.scene_preset.endswith("-desk"),
               "music": self.music, "volume": self.volume}
        # 形象图先缩小 (见 worker_portrait); v2 的 worker 自己来取 (GET /worker/image/{sid}), 旧的照旧塞在消息里
        self.gpu_image = await asyncio.to_thread(worker_portrait, self.image)
        log.info("形象图给显卡机: %d KB (原图 %d KB)", len(self.gpu_image) // 1024, len(self.image) // 1024)
        if self.worker.v >= 2:
            msg["image_url"] = f"image/{self.sid}"
            msg["image_sha"] = hashlib.sha256(self.gpu_image).hexdigest()[:32]   # 显卡机取过同一张就用本机缓存, 不再下
        else:
            msg["image"] = base64.b64encode(self.gpu_image).decode()
        await self.send(msg)
        try:
            await asyncio.wait_for(self.ready.wait(), timeout=300)
        except asyncio.TimeoutError:
            await self.stop("worker_timeout")
            raise web.HTTPGatewayTimeout(text="显卡机 5 分钟没起好")
        if self.closed:
            raise web.HTTPBadGateway(text="显卡机起不来: " + self.why)

    async def _start_vidu(self) -> None:
        if not vidu_keys():
            raise web.HTTPServiceUnavailable(text="没配 VIDU_API_KEY")
        name, key, left, expires = await pick_vidu_key()
        if left > 0:      # 1 积分/秒: 这一场最长播到这个号的积分用完 (留 5 秒挂断的余量), 免得播到一半被平台掐断
            self.max_s = min(self.max_s, max(30, left - 5))
        why = f"Vidu 用「{name}」号" + (f" (剩 {left} 积分, {expires[:10]} 到期, 这场最长 {self.max_s // 60} 分 {self.max_s % 60} 秒)" if left >= 0 else "")
        log.info(why)
        self.note("sys", why)
        self.cloud = ViduCloud(key)
        try:
            await self.cloud.create(self.image, self.persona, self.rtmp + ([self.relay_push] if self.relay_push else []))
            self.t0 = time.time()                       # 按秒计费从连上 (conn_init 成功) 才算: 建会话等的那几十秒不占这场的时长
            if self.relay_pull:
                self.relay_task = asyncio.create_task(self._relay())
            await self.cloud.connect()
            await asyncio.wait_for(self.cloud.ready.wait(), timeout=max(5.0, min(90.0, self.max_s - (time.time() - self.t0))))
        except Exception as e:
            await self.stop("vidu_failed")
            if isinstance(e, asyncio.TimeoutError):
                if not self.cloud.live_id:      # 建会话的请求本身超时: 没拿到会话号, 也就没法挂 (平台那边多半没建成)
                    raise web.HTTPGatewayTimeout(text="Vidu 建会话超时, 稍后再试") from e
                raise web.HTTPGatewayTimeout(text="Vidu 没在时限内起好, 已挂断") from e
            raise web.HTTPBadGateway(text=str(e)[:200] if isinstance(e, RuntimeError) else f"连不上 Vidu: {type(e).__name__}") from e
        if self.cloud.ended:
            await self.stop(self.renderer + "_" + self.cloud.ended)
            raise web.HTTPBadGateway(text="Vidu 会话结束了: " + self.cloud.ended)

    async def stop(self, why: str) -> None:
        if self.closed:
            return
        self.closed, self.why = True, why
        self.ready.set()          # 显卡机在开播途中断了: 叫醒还在等就绪的开播请求, 别让网页干等 5 分钟
        self.relay_stop.set()
        if self.relay_task is not None:
            self.relay_task.cancel()
        me = asyncio.current_task()
        for t in self.tasks:
            if t is not me:
                t.cancel()
        if self.renderer == "realita" and self.cloud is not None:
            await self.cloud.close()
        if self.brain is not None:
            await self.brain.close()
        if self.cloud is not None and self.renderer != "realita":
            await self.cloud.close()                 # ⚠️ Vidu 按秒计费: 一定要挂断
        elif self.renderer == "gpu":
            await self.send({"type": "stop", "session": self.sid})
        self.note("sys", f"停播 ({why})")
        for q in list(self.viewers):
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(None)

    async def _watch(self) -> None:
        while not self.closed:
            await asyncio.sleep(1)
            if time.time() - (self.t0 if self.renderer in ("vidu", "realita") else self.started) >= self.max_s:
                await self.stop("time_up")
            elif self.cloud is not None and self.cloud.ended:
                await self.stop(self.renderer + "_" + self.cloud.ended)

    # 大模型出的声音 → 显卡机
    async def _audio(self, pcm: bytes) -> None:
        if self.singing or self.voice_request or self.mute_command:
            return  # 唱歌时麦克风继续听切歌指令，自动语音回复不混入歌曲。
        # 模型偶尔比转写先出声。仅缺转写时短暂留住开头，正常聊天不等整句。
        if self.mic_waiting and time.time() - self.mic_end < 1 and len(self.mic_reply_audio) < IN_BPS // 3:
            self.mic_reply_audio.extend(pcm)
            return
        if self.mic_reply_audio:
            pcm = bytes(self.mic_reply_audio) + pcm
            self.mic_reply_audio.clear()
        await self._send_reply_audio(pcm)

    async def _send_reply_audio(self, pcm: bytes) -> None:
        if not self.first_audio:
            self.first_audio = time.time()
        if not self.resp_audio:                            # 这条回答的第一口声音交出去的时刻
            self.resp_audio, self.said_at = True, time.time()
        if self.mic_end:                                   # 开麦这一轮: 记一下你说完到大模型出声多久 (画面开口还要再加出画的时间)
            gap = time.time() - self.mic_end
            self.mic_end = 0.0
            log.info("麦克风: 说完到大模型出声 %.2f 秒", gap)
            extra = (f"Vidu 云端 + 转流上一句实测 {self.relay_delay:.1f} 秒" if self.relay_delay else "Vidu 云端约 1.5 秒") \
                if self.renderer == "vidu" else ("商汤云端和播放延迟另计" if self.renderer == "realita" else "显卡约 2 秒")   # 12-18 实测: 说完到观众听到 Vidu (RTC) 2.5~2.6 秒、显卡 2.8 秒
            self.note("sys", f"(你说完 {gap:.1f} 秒后大模型开始回答; 画面上开口还要再加出画的时间, {extra})")
        self.pcm += len(pcm)
        await self.send(pcm)

    def _text(self, delta: str) -> None:
        if self.singing or self.voice_request or self.mute_command:
            if self.mic_waiting:
                self.song_reply = (self.song_reply + delta)[:120]
            return
        if not self.txt:                                    # 新的一条回答
            self.txt_acted, self.txt_llm_n, self.txt_llm_at = False, 0, 0
            self.txt_turn += 1
        self.txt += delta
        if self.txt_acted:
            return
        if k := detect_action(self.txt, own=True):
            self.txt_acted = True                           # 她嘴上答应了就马上做, 不等这句说完
            asyncio.get_running_loop().create_task(self.act(k, auto=True, from_reply=True))
        elif (self.renderer in ("vidu", "realita") and self.txt_llm_n == 0
              and (re.search(r"[。！？!?]", self.txt[3:]) or len(self.txt) >= 14)):
            self.txt_llm_n, self.txt_llm_at = 1, len(self.txt)  # 首句先查一次; 若未命中, _done 时还会拿整段补查一次
            asyncio.get_running_loop().create_task(self._free_act(self.txt, turn=self.txt_turn))

    async def _free_act(self, said: str, ask: bool = False, turn: int = -1) -> None:
        t = time.time()
        desc = await llm_action(said, ask=ask)
        if self.closed:
            return
        if not desc:
            log.info("动作提炼未命中(%s): %s", "你" if ask else "她", said.strip()[:60])
            return
        if not ask and turn == self.txt_turn:
            self.txt_acted = True
        log.info("%s的动作: %s (提炼 %.2f 秒)", "你要" if ask else "她答应", desc, time.time() - t)
        await self.act(text=desc, auto=True, from_reply=not ask)

    async def _done(self) -> None:
        if self.singing or self.voice_request or self.mute_command:
            if self.mic_waiting and not self.mute_command:
                reply = re.sub(r"[\s，,。！!]+", "", self.song_reply)
                if reply in ("好已停止播放", "好的已停止播放", "好这就为你切歌", "已停止播放"):
                    self._stop_voice_song()
                elif title := confirmed_song(self.song_reply, self.app["s"].songs):
                    self._queue_voice_song(title, "语音确认补点")
            self.mute_command = False
            self.song_reply = ""
            self.mic_waiting = False
            self.mic_reply_audio.clear()
            self.txt, self.resp_audio, self.mic_end = "", False, 0.
            self.done.set()
            self.voice_reply_done.set()
            return  # 自动答复不送到播放端，也不切断歌曲。
        if self.mic_waiting:
            self.mic_waiting = False
            title = confirmed_song(self.txt, self.app["s"].songs)
            if title:
                self._queue_voice_song(title, "语音确认补点")
        if self.mic_reply_audio:
            pcm = bytes(self.mic_reply_audio)
            self.mic_reply_audio.clear()
            await self._send_reply_audio(pcm)
        self.resp_audio = False
        await self.send({"type": "flush", "text": self.txt})
        if self.txt:
            if (self.renderer in ("vidu", "realita") and not self.txt_acted and self.txt_llm_n < 2
                    and len(self.txt) > self.txt_llm_at + 1):
                self.txt_llm_n, self.txt_llm_at = 2, len(self.txt)
                asyncio.get_running_loop().create_task(self._free_act(self.txt, turn=self.txt_turn))
            self.note("her", self.txt)
            self.last_said = self.txt
        self.txt = ""
        self.last_active = time.time()
        self.done.set()
        self.voice_reply_done.set()

    # 开麦: 浏览器麦克风的 24k PCM → 大模型自己听、自己断句回答; 你一开口她就停
    async def mic(self, pcm: bytes) -> None:
        if self.brain is None or self.closed:
            return
        if not self.brain.mic:
            await self.brain.set_mic(True)
            self.note("sys", "开麦了: 直接说话, 停顿一下她就回; 她说话时你开口会打断她")
            self.mic_peak, self.mic_n, self.mic_t = 0, 0, time.time()
        m = memoryview(pcm)[: len(pcm) // 2 * 2].cast("h")
        if len(m):
            self.mic_peak = max(self.mic_peak, max(m), -min(m))
        self.mic_n += 1
        if time.time() - self.mic_t >= 5:
            log.info("麦克风: 5 秒收到 %d 包, 最大音量 %.0f dBFS%s", self.mic_n, 20 * math.log10(max(self.mic_peak, 1) / 32768),
                     " (几乎静音: 浏览器那头没拿到声音)" if self.mic_peak < 330 else "")
            self.mic_peak, self.mic_n, self.mic_t = 0, 0, time.time()
        if env("MIC_DEBUG_DIR"):
            self.mic_buf += pcm
            self.mic_total += len(pcm)
            del self.mic_buf[:-24000 * 2 * 15]              # 只留最近 15 秒
        await self.brain.append(pcm)

    async def mic_off(self) -> None:
        if self.brain is not None and self.brain.mic and not self.closed:
            await self.brain.set_mic(False)
            self.note("sys", "关麦了")

    def _mic_dump(self) -> None:
        d = env("MIC_DEBUG_DIR")
        if not d or self.mic_seg0 < 0:
            return
        start = self.mic_seg0 - (self.mic_total - len(self.mic_buf))
        seg = bytes(self.mic_buf[max(0, start) // 2 * 2:])
        self.mic_seg0 = -1
        try:
            path = pathlib.Path(d)
            path.mkdir(parents=True, exist_ok=True)
            f = path / time.strftime("mic-%H%M%S.wav")
            with wave.open(str(f), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(24000)
                w.writeframes(seg)
            for old in sorted(path.glob("mic-*.wav"))[:-30]:   # 最多留 30 句
                old.unlink()
            log.info("麦克风这句存了: %s (%.1f 秒)", f.name, len(seg) / 48000)
        except OSError as e:
            log.info("存麦克风录音失败: %s", e)

    async def interrupt(self) -> None:
        if self.brain is not None:
            await self.brain.cancel()
        if self.cloud is not None:
            await self.cloud.interrupt()
        elif self.renderer == "gpu":
            await self.send({"type": "interrupt"})
        self.txt = ""
        self.resp_audio = False

    def _queue_voice_song(self, title: str, source: str) -> None:
        if self.closed or title in (self.singing, self.voice_request):
            return
        if not self.voice_request:
            try:
                self.queue.put_nowait({"kind": "voice_song"})
            except asyncio.QueueFull:
                self.note("sys", "点歌队列已满，请稍后再试")
                return
        self.voice_request = title
        self.singing = ""
        self.note("song", f"{source}《{title}》")

    def _stop_voice_song(self) -> None:
        title = self.singing or self.voice_request
        if title:
            self.note("song", f"语音切歌，停止《{title}》")
            self.singing = self.voice_request = ""
            self.voice_reply_done.set()
            self.mute_command = True

    async def _mic_event(self, kind: str, text: str) -> None:
        self.last_active = time.time()
        if kind == "speech_started":
            self.mic_heard = self.mute_command = False
            self.song_reply = ""
            self.mic_waiting = False
            self.mic_reply_audio.clear()
            self.mic_end = 0.0
            self.mic_seg0 = self.mic_total - 24000 * 2 // 2  # 从判定开口前 0.5 秒存
            if not self.singing:
                await self.interrupt()
        elif kind == "speech_stopped":
            self.mic_waiting = self.can_sing and not self.mic_heard
            self.voice_reply_done.clear()
            self.mic_end = time.time()
            self._mic_dump()
        elif kind == "heard" and text.strip():
            self.mic_heard = True
            self.mic_waiting = False
            said = text.strip()
            log.info("麦克风转写: %s", said[:120])
            self.note("mic", "你说: " + said)
            command, title = voice_song(said, self.app["s"].songs, active=bool(self.singing or self.voice_request), name=self.name)
            if command == "skip":
                self._stop_voice_song()
                return
            if command == "play":
                self._queue_voice_song(title, "语音点歌")
                if self.voice_request:
                    self.mic_reply_audio.clear()
                    self.txt = ""
                    if self.resp_audio:
                        await self.interrupt()
                return
            if (k := detect_action(said) or misheard_action(said)):
                await self.act(k, auto=True)
            elif self.renderer in ("vidu", "realita"):        # 表里没有的 (跪下、翻跟头…): 按你的原话提炼, 不等她答应
                asyncio.get_running_loop().create_task(self._free_act(said, ask=True))

    async def act(self, key: str = "", text: str = "", auto: bool = False, from_reply: bool = False) -> bool:
        """换动作: 预设 (key) 或自己写的描述 (text)。
        Vidu 云端: 发 type=9 一句中文, 平台做 (约 4 秒)。显卡机: 只有 H3 / 打补丁的 S3 能做。"""
        if self.closed:
            return False
        now = time.time()
        for old_k in [k for k, ts in self.recent_acts.items() if now - ts >= 10]:
            del self.recent_acts[old_k]
        sig = _act_sig(key, text)
        if auto:
            if from_reply and now - self.last_ask_act_t < 6:
                log.info("动作去重跳过(她答应, 6秒内已有指令动作): %s", key or text[:40])
                return True
            if sig in self.recent_acts and now - self.recent_acts[sig] < 6:
                log.info("动作去重跳过(同动作): %s", sig)
                return True
        if self.renderer in ("vidu", "realita"):
            a = ACT.get(key)
            phrase = (a["desc"] if a else text.strip())[:200]
            if not phrase or self.cloud is None or not await self.cloud.action(phrase):
                log.warning("云端动作未发: key=%s phrase=%s cloud=%s", key or "-", phrase[:40], self.cloud is not None)
                return False
            self.recent_acts[sig] = now
            if not from_reply:
                self.last_ask_act_t = now
            log.info("发动作(%s): %s -> %s", "自动" if auto else "手动", key or "free", phrase[:60])
            self.note("motion", ("自动 · " if auto else "") + "动作: " + (f"{a['emoji']} {a['label']}" if a else phrase[:30]))
            return True
        if self.renderer != "gpu" or not self.motion_ok:
            return False
        label, phrase = MOTIONS.get(key, ("", ""))
        if not phrase and key in ACT:                  # H3 没有英文描述的动作: 用中文描述
            label, phrase = ACT[key]["label"], ACT[key]["desc"]
        if not phrase:
            phrase = text.strip()[:200]
            label = phrase[:30]
        if not phrase:
            return False
        if self.engine == "s3" and key not in ACT:
            return False                                # 显卡 S3 只能做开播时编码好的那几个 (动作表), 自己写的做不了
        self.recent_acts[sig] = now
        if not from_reply:
            self.last_ask_act_t = now
        # 自动的 (打招呼) 只挂到她接下来那句话上; 手点的 / 礼物 / 说到的, 没在说话就马上单独做一段
        await self.send({"type": "motion", "key": key, "text": phrase, "seconds": 3, "next": auto and key == "wave"})
        log.info("发动作(%s): %s -> %s", "自动" if auto else "手动", key or "free", phrase[:60])
        a = ACT.get(key)
        self.note("motion", ("自动 · " if auto else "") + "动作: " + (f"{a['emoji']} {a['label']}" if a else label))
        return True

    async def speak(self, text: str) -> None:
        if self.brain is None or self.closed:
            return
        self.mic_waiting = False  # 主动搭话、弹幕和照读不触发麦克风补点。
        self.mute_command = False
        self.mic_reply_audio.clear()
        self.done.clear()
        self.txt, self.pcm, self.first_audio = "", 0, 0.0
        try:
            await asyncio.wait_for(self.brain.connected.wait(), timeout=8)
            await self.brain.ask(text)
        except (asyncio.TimeoutError, OSError, ConnectionClosed):
            self.note("sys", "语音连接恢复中，画面继续播放")
            self.last_active = time.time()
            return
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self.done.wait(), timeout=60)
        # 大模型出声比实时快, 显卡按实时播, 还要等整句才开始画: 等她在画面里说完再做下一件事
        left = self.pcm / IN_BPS - (time.time() - self.first_audio if self.first_audio else 0)
        await asyncio.sleep(max(0.0, min(left, 60.0)) + 0.4 + self.lag)

    async def sing(self, title: str, *, voice=False) -> None:
        data = self.app["s"].songs.get(title)
        if isinstance(data, pathlib.Path):
            data = await asyncio.to_thread(decode_song, data)
        if self.closed or (voice and self.voice_request != title):
            return
        if voice:
            self.voice_request = ""
        if not data:
            self.note("sys", f"《{title}》加载失败，请换一首歌")
            return
        self.singing = title
        self.note("song", f"开始唱《{title}》 {len(data) / IN_BPS:.0f} 秒")
        # 显卡先收到一整段歌，避免逐小包实时喂入时反复切成 1 秒短句、段间补静音。
        # 后续保持固定提前量，云端仍按实时发送。切歌时也要清掉已排队的画面。
        lead = 8 if self.renderer == "gpu" else 0
        hold = lead and getattr(self, "music_ok", False)
        step, sent, t0 = IN_BPS // 10, 0, time.monotonic()
        try:
            if hold:
                await self.send({"type": "music_hold", "session": self.sid, "on": True})
            if lead:
                sent = min(len(data), lead * IN_BPS)
                await self.send(data[:sent])
            while sent < len(data) and not self.closed and self.singing:
                chunk = data[sent:sent + step]
                await self.send(chunk)
                sent += len(chunk)
                ahead = sent / IN_BPS - lead - (time.monotonic() - t0)
                if ahead > 0:
                    await asyncio.sleep(ahead)
            if not self.closed and self.singing:
                await self.send({"type": "flush"})
            elif not self.closed and self.cloud is not None:
                await self.cloud.interrupt()
            while lead and self.singing and not self.closed:
                left = sent / IN_BPS - (time.monotonic() - t0)
                if left <= 0:
                    break
                await asyncio.sleep(min(left, 0.1))
            if lead and not self.singing and not self.closed:
                await self.send({"type": "interrupt"})
        finally:
            self.singing = ""
            if hold and not self.closed:
                await self.send({"type": "music_hold", "session": self.sid, "on": False})
        await asyncio.sleep(self.lag + 1)

    async def _play_voice_request(self):
        # 等本轮自动回复结束，超时则取消，避免与歌曲交叠。
        while self.voice_request and not self.closed:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.voice_reply_done.wait(), timeout=1.2)
            if not self.voice_request or self.closed:
                return
            if not self.voice_reply_done.is_set() and self.brain:
                await self.brain.cancel()
            await self.sing(self.voice_request, voice=True)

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
            elif self.can_sing:
                lines.append("（有人点了一首你还不会的歌。抱歉地说这首还没学会，告诉大家发「点歌」加歌名可以点你会的。）")
                song = ""
            else:
                lines.append("（有人想听你唱歌，可你不会唱。笑着说今天先不唱，聊点别的。）")
                song = ""
        if comments:
            lines.append("（公屏上的新弹幕：" + "；".join(f"{c['user'] or '观众'}说「{c['text'][:80]}」" for c in comments[-4:]) + "）")
        if say and not lines:
            return MIC_WRAP.format(say[:300]), ""
        return "\n".join(lines), song

    async def _loop(self) -> None:
        try:
            await self.act("wave", auto=True, from_reply=True)  # 打招呼那句挥挥手 (只有 H3 才会生效)
            await self.speak(GREETING.format(sing=GREETING_SING if self.can_sing else ""))
            while not self.closed:
                try:
                    first = await asyncio.wait_for(self.queue.get(), timeout=5)
                except asyncio.TimeoutError:
                    if time.time() - self.last_active >= IDLE_S:
                        said = "".join(f"「{x[:60]}」" for x in self.idle_said[-3:])
                        await self.speak(IDLE_PROMPT.format(sing=IDLE_SING if self.can_sing else "")
                                         + (f"（你冷场时已经说过：{said}。这次换一个完全不同的话题，别再说这些。）" if said else ""))
                        if self.last_said:
                            self.idle_said.append(self.last_said)
                    continue
                self.last_active = time.time()
                events = [first]
                if first["kind"] == "comment":
                    await asyncio.sleep(BATCH_S)
                while not self.queue.empty() and len(events) < 40:
                    events.append(self.queue.get_nowait())
                if any(e["kind"] == "voice_song" for e in events):
                    await self._play_voice_request()
                    events = [e for e in events if e["kind"] != "voice_song"]
                    if not events:
                        continue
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
        if self.renderer in ("vidu", "realita") or self.motion_ok:   # 动作马上发 (Vidu 约 4 秒做出来, 显卡用在下一段), 回话照常排队
            k = detect_action(item["text"]) if kind == "comment" else GIFT_ACT.get(item["gift"], "heart") if kind == "gift" else ""
            if k:
                asyncio.create_task(self.act(k, auto=True))
        self.note(kind, " ".join(x for x in (item["user"], item["gift"] and f"送 {item['gift']}×{item['count']}", item["text"]) if x))
        return True

    # 显卡机发来的
    def on_worker_json(self, j: dict) -> None:
        t = j.get("type")
        if t == "ready":
            if j.get("engine") in ENGINE_NAMES:
                self.engine = j["engine"]
            self.motion_ok = bool(j.get("motion"))
            self.scenes_ok = bool(j.get("scenes"))
            self.music_ok = bool(j.get("music_ok"))
            self.music = j.get("music", "off")
            self.scene = j.get("scene", "off") if self.scenes_ok else "off"
            self.ready.set()
        elif t == "music" and j.get("name") in MUSIC:
            self.music, self.volume = j["name"], j["volume"]
            ack = self.music_ack.get(j.get("request"))
            if ack and not ack.done():
                ack.set_result((self.music, self.volume))
        elif t == "scene" and j.get("name") in SCENES:
            self.scene = j["name"]
            if j.get("error"):
                self.note("sys", "背景合成失败，已恢复原画")
            ack = self.scene_ack.get(j.get("request"))
            if ack and not ack.done():
                ack.set_result(self.scene)
        elif t == "stat":
            self.stat = {k: j.get(k) for k in ("queued_s", "speaking", "holds", "rtmp_errors", "dropped", "live_dropped")}
        elif t == "ended":
            self.why = str(j.get("why") or "worker_ended")
            self.ready.set()
            asyncio.create_task(self.stop(self.why))

    async def _relay(self) -> None:
        """Vidu 推到收流口的那一路拉回来给网页。Vidu 建好会话后几秒才开始推, 之前拉不到就每秒重试。"""
        loop, n, t0 = asyncio.get_running_loop(), 0, time.time()
        got = {"init": False}

        def on_init(b: bytes) -> None:
            if not got["init"]:
                got["init"] = True
                log.info("转流接上了: 建会话后 %.1f 秒", time.time() - t0)
            loop.call_soon_threadsafe(self.on_worker_bytes, b"\x02" + b)

        def on_frag(b: bytes) -> None:
            loop.call_soon_threadsafe(self.on_worker_bytes, b"\x01" + b)

        def on_level(t: float, rms: float) -> None:
            loop.call_soon_threadsafe(self._relay_level, t, rms)

        while not self.closed:
            why = await asyncio.to_thread(relay_pull, self.relay_pull, self.relay_stop, on_init, on_frag, on_level)
            n += 1
            if self.closed:
                break
            if got["init"] or n % 20 == 1:
                log.info("转流: %s (第 %d 次)", why, n)
            await asyncio.sleep(1)

    def _relay_level(self, t: float, rms: float) -> None:
        """转流里她的声音从静到响 = 她在画面上开口了。跟我们把这句话的声音交给 Vidu 的时刻一比, 就是 Vidu 出画 + 转流一共晚多少。"""
        if rms < 0.01:
            self.quiet_since = self.quiet_since or t
            return
        if rms < 0.03:
            return
        was_quiet = self.quiet_since and t - self.quiet_since >= 0.5
        self.quiet_since = 0.0
        if was_quiet and self.said_at and 0 < t - self.said_at < 10:
            self.relay_delay = t - self.said_at
            log.info("Vidu 转流: 交给 Vidu 声音 → 开播台收到她开口的画面 %.1f 秒", self.relay_delay)
            self.said_at = 0.0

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
        since = self.t0 if self.renderer in ("vidu", "realita") else self.started
        return {"on": not self.closed, "name": self.name, "voice": self.voice, "why": self.why, "pushing": bool(self.rtmp),
                "relay": bool(self.relay_pull),
                "renderer": self.renderer, "engine": self.engine, "viewer": self.cloud.viewer if self.cloud is not None and not self.closed else {},
                "left_s": max(0, int(self.max_s - (time.time() - since))) if self.started and not self.closed else 0,
                "singing": self.singing, "queued": self.queue.qsize(), "gpu": self.stat, "log": self.log[-40:],
                "scenes": self.scenes_ok, "scene": self.scene,
                "music_ok": self.music_ok, "music": self.music, "volume": self.volume,
                "motion": (self.motion_ok and self.renderer == "gpu") or self.renderer in ("vidu", "realita"), "mic": bool(self.brain and self.brain.mic)}


# ── 网页 / 接口 ─────────────────────────────────────────────────────────────


LOGIN_DAYS = 30


def _login_sig(ts: str) -> str:
    return hmac.new(env("STUDIO_TOKEN").encode(), b"studio-login:" + ts.encode(), hashlib.sha256).hexdigest()[:32]


def authed(request: web.Request) -> bool:
    """登录凭证 = 签发时间 + 用口令签的名, 不存在内存里: 开播台重启不用重新登录 (12-18 一天重启好几次, 他「口令我总忘」);
    30 天过期, 换口令全部作废。"""
    ts, _, sig = (request.cookies.get("studio") or "").partition(".")
    if not ts.isdigit() or time.time() - int(ts) > LOGIN_DAYS * 86400:
        return False
    return hmac.compare_digest(sig, _login_sig(ts))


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
    # 同一个地址按登录态给两张页: 不能用 FileResponse —— 它带 Last-Modified, 登录后刷新时浏览器拿登录页的缓存时间来问,
    # 回 304 就一直停在登录页 (口令其实对了)。所以每次给全文, 不让缓存。
    name = "index.html" if authed(request) else "login.html"
    return web.Response(body=(HERE / "static" / name).read_bytes(), content_type="text/html", charset="utf-8",
                        headers={"Cache-Control": "no-store"})


async def login(request: web.Request):
    body = await request.json()
    if not hmac.compare_digest(str(body.get("token") or ""), env("STUDIO_TOKEN")):
        raise web.HTTPForbidden(text="口令不对")
    ts = str(int(time.time()))
    resp = web.json_response({"ok": True})
    resp.set_cookie("studio", f"{ts}.{_login_sig(ts)}", httponly=True, samesite="Strict", max_age=LOGIN_DAYS * 86400)
    return resp


@need_auth
async def state(request: web.Request):
    app, r = request.app, request.app["s"].room
    w = app["s"].worker
    return web.json_response({"worker": {"online": w is not None, "name": w.name if w else "", "enabled": bool(env("AVATAR_SECRET")),
                                         "engine": w.engine if w else "", "engines": w.engines if w else []},
                              "engine_names": ENGINE_NAMES,
                              "vidu": bool(vidu_keys()), "realita": all(credentials()),
                              "room": r.state() if r is not None else {"on": False},
                              "ingest_key": r.key if r is not None and not r.closed else "",
                              "voices": presets()["voices"] or VOICES, "songs": sorted(app["s"].songs),
                              "presets": [{k: p[k] for k in ("id", "name", "voice", "who", "prompt", "v")} for p in presets()["people"]],
                              "actions": list(ACT.values()),
                              "default_preset": presets()["default"],
                              "motions": [{"key": k, "label": v[0]} for k, v in MOTIONS.items()]})


@need_auth
async def start(request: web.Request):
    app = request.app
    if live_room(app):
        raise web.HTTPConflict(text="已经在播了")
    form = await request.post()
    img = form.get("image")
    if img is not None and hasattr(img, "file"):
        image = img.file.read()
    elif (p := preset(str(form.get("preset") or ""))) is not None:
        image = pathlib.Path(p["image"]).read_bytes()
    else:
        raise web.HTTPBadRequest(text="选一个预设形象, 或者传一张形象图")
    if len(image) > 12_000_000 or not (image[:3] == b"\xff\xd8\xff" or image[:8] == b"\x89PNG\r\n\x1a\n"):
        raise web.HTTPBadRequest(text="形象图要 JPG / PNG, 12MB 以内")
    rtmp = str(form.get("rtmp") or "").strip()
    if rtmp and not _RTMP.fullmatch(rtmp):
        raise web.HTTPBadRequest(text="推流地址要 rtmp:// 开头 (服务器地址 + 串流密钥拼成一条)")
    minutes = min(240, max(1, int(str(form.get("minutes") or "30") or 30)))
    max_s = min(minutes * 60, int(env("STUDIO_MAX_SECONDS") or 4 * 3600))
    renderer = str(form.get("renderer") or ("vidu" if vidu_keys() and app["s"].worker is None else "gpu"))
    if renderer == "realita":
        if not all(credentials()):
            raise web.HTTPServiceUnavailable(text="商汤 Realita 尚未配置")
        max_s = min(max_s, 900)
    if renderer not in ("gpu", "vidu", "realita"):
        raise web.HTTPBadRequest(text="renderer 只能是 gpu、vidu 或 realita")
    room = Room(app, image=image, name=str(form.get("name") or "小主播")[:20], who=str(form.get("who") or "")[:2000],
                voice=str(form.get("voice") or "Serena")[:40], rtmp=[rtmp] if rtmp else [], max_s=max_s,
                prompt=str(form.get("prompt") or "")[:2000], renderer=renderer)
    if renderer == "gpu":
        room.engine = str(form.get("engine") or "")
    if not hasattr(img, "file"):
        room.scene_preset = p["id"]
    if renderer == "gpu" and form.get("scene") in SCENES:
        room.scene = form["scene"]
    if renderer == "gpu" and form.get("music") in MUSIC:
        room.music = form["music"]
        volume = str(form.get("volume", "25"))
        if not re.fullmatch(r"[0-9]{1,3}", volume) or int(volume) > 100:
            raise web.HTTPBadRequest(text="音量应在 0 到 100 之间")
        room.volume = int(volume)
    if live_room(app):  # Another upload may have completed while awaiting request.post().
        raise web.HTTPConflict(text="已经在播了")
    app["s"].room = room
    try:
        await room.start()
    except (Exception, asyncio.CancelledError):
        if renderer == "realita":
            await room.stop("realita_failed")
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
    body = await request.json()
    if body.get("type") == "clientlog":                     # 网页报上来的画面状态 (看 Vidu 画面卡在哪一步)
        log.info("网页 · %s", str(body.get("text") or "")[:300])
        return web.json_response({"ok": True})
    r = live_room(request.app)
    if r is None:
        raise web.HTTPConflict(text="还没开播")
    return web.json_response({"ok": r.push(body)})


@need_auth
async def motion(request: web.Request):
    r = live_room(request.app)
    if r is None:
        raise web.HTTPConflict(text="还没开播")
    body = await request.json()
    ok = await r.act(str(body.get("key") or ""), str(body.get("text") or ""))
    if not ok:
        raise web.HTTPConflict(text="这一场换不了动作 (Vidu 云端可以; 显卡机要跑 SenseNova-Realita / H3)")
    return web.json_response({"ok": True})


@need_auth
async def scene_image(request: web.Request):
    name = request.match_info["name"]
    if name not in SCENES[1:]:
        raise web.HTTPNotFound()
    path = HERE / "static" / (name + ".jpg")
    if not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})


@need_auth
async def scene(request: web.Request):
    r = live_room(request.app)
    if r is None or not r.scenes_ok or r.renderer != "gpu":
        raise web.HTTPConflict(text="当前场次无法切换背景")
    name = (await request.json()).get("name")
    if name not in SCENES:
        raise web.HTTPBadRequest(text="未知背景")
    rid = secrets.token_hex(8)
    ack = r.scene_ack[rid] = asyncio.get_running_loop().create_future()
    try:
        await r.send({"type": "scene", "session": r.sid, "name": name, "request": rid})
        active = await asyncio.wait_for(ack, 5)
        return web.json_response({"scene": active})
    except asyncio.TimeoutError:
        raise web.HTTPGatewayTimeout(text="未收到显卡确认，请重试")
    finally:
        r.scene_ack.pop(rid, None)


@need_auth
async def music(request: web.Request):
    r = live_room(request.app)
    if r is None or not r.music_ok or r.renderer != "gpu":
        raise web.HTTPConflict(text="当前场次不支持背景音乐")
    body = await request.json()
    name, volume = body.get("name"), body.get("volume")
    if name not in MUSIC or type(volume) is not int or not 0 <= volume <= 100:
        raise web.HTTPBadRequest(text="请选择音乐和音量")
    rid = secrets.token_hex(8)
    ack = r.music_ack[rid] = asyncio.get_running_loop().create_future()
    try:
        await r.send({"type": "music", "session": r.sid, "name": name, "volume": volume, "request": rid})
        if await asyncio.wait_for(ack, 5) != (name, volume):
            raise web.HTTPBadGateway(text="背景音乐加载失败")
        return web.json_response({"music": name, "volume": volume})
    except asyncio.TimeoutError:
        raise web.HTTPGatewayTimeout(text="未收到显卡确认，请重试")
    finally:
        r.music_ack.pop(rid, None)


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
async def preset_image(request: web.Request):
    p = preset(request.match_info["pid"])
    if p is None:
        raise web.HTTPNotFound()
    data = pathlib.Path(p["image"]).read_bytes()
    return web.Response(body=data, content_type="image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})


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
            if q.qsize() > LIVE_BACKLOG:          # 网慢、攒下了 (12-18 他「点了没反应」= 看到的画面落后十几秒): 扔旧的, 只发最新一片
                while not q.empty() and data is not None:
                    data = q.get_nowait()
                if data is None:
                    break
            await ws.send_bytes(data)
    finally:
        r.viewers.discard(q)
        await ws.close()
    return ws


async def mic_ws(request: web.Request):
    """开麦: 网页把麦克风 24kHz 单声道 16 位 PCM 一小包一小包发来 (约 40 毫秒一包), 直接喂给大模型听。"""
    if not authed(request):
        raise web.HTTPUnauthorized()
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1 << 20)
    await ws.prepare(request)
    r = live_room(request.app)
    try:
        async for msg in ws:
            if msg.type != WSMsgType.BINARY:
                continue
            r = live_room(request.app)
            if r is None:
                break
            await r.mic(msg.data)
    finally:
        if r is not None and not r.closed:
            await r.mic_off()
    return ws


async def worker_image(request: web.Request):
    """显卡机取这一场的形象图 (带 X-GPU-Ticket)。只给正在开的那一场。"""
    if not ticket_ok(request.headers.get("X-GPU-Ticket", "")):
        raise web.HTTPForbidden()
    r = request.app["s"].room
    if r is None or r.closed or r.sid != request.match_info["sid"]:
        raise web.HTTPNotFound()
    img = getattr(r, "gpu_image", None) or r.image
    ct = "image/png" if img[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    # worker 按 32KB 一段分着取 (Range): 大一点的回包经 Cloudflare 往国内下行会卡住, 小段各自超时重试
    rng = re.fullmatch(r"bytes=(\d+)-(\d*)", request.headers.get("Range", "").strip())
    if rng:
        a, b = int(rng[1]), min(int(rng[2]) if rng[2] else len(img) - 1, len(img) - 1)
        if a >= len(img) or a > b:
            raise web.HTTPRequestRangeNotSatisfiable(headers={"Content-Range": f"bytes */{len(img)}"})
        return web.Response(status=206, body=img[a:b + 1], content_type=ct,
                            headers={"Content-Range": f"bytes {a}-{b}/{len(img)}", "Cache-Control": "no-store"})
    return web.Response(body=img, content_type=ct, headers={"Cache-Control": "no-store"})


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
    me = Worker(ws, str(hello.get("gpu") or hello.get("name") or "gpu"), int(hello.get("v") or 1),
                str(hello.get("engine") or ""), hello.get("engines"))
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
        self.songs = song_files()


async def on_shutdown(app) -> None:
    """进程退出 (Ctrl-C) 时把还在播的那一场停掉 —— Vidu 云端按秒计费, 不挂断会一直扣。"""
    r = live_room(app)
    if r is not None:
        await r.stop("shutdown")


def make_app() -> web.Application:
    for k in ("STUDIO_TOKEN", "REALTIME_API_KEY"):
        if not env(k):
            raise SystemExit(f"要配环境变量 {k} (见 studio.py 开头)")
    if not env("AVATAR_SECRET") and not vidu_keys() and not all(credentials()):
        raise SystemExit("请配置自建显卡、Vidu 云端或商汤 Realita 云端中的一种")
    app = web.Application(client_max_size=16 << 20)
    app["s"] = State()
    app.on_shutdown.append(on_shutdown)
    app.router.add_get("/", page)
    app.router.add_post("/api/login", login)
    app.router.add_get("/api/state", state)
    app.router.add_post("/api/start", start)
    app.router.add_post("/api/stop", stop)
    app.router.add_post("/api/event", event)
    app.router.add_post("/api/motion", motion)
    app.router.add_post("/api/scene", scene)
    app.router.add_post("/api/music", music)
    app.router.add_get("/scene/{name}.jpg", scene_image)
    app.router.add_post("/api/ingest", ingest)
    app.router.add_get("/api/preview", preview)
    app.router.add_get("/api/preset/{pid}", preset_image)
    app.router.add_get("/ws/stream", stream)
    app.router.add_get("/ws/mic", mic_ws)
    app.router.add_get("/worker", worker_ws)
    app.router.add_get("/worker/image/{sid}", worker_image)
    app.router.add_get("/gongping_reader.user.js", lambda r: web.FileResponse(HERE / "gongping_reader.user.js"))
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    web.run_app(make_app(), host=env("HOST", "0.0.0.0"), port=int(env("PORT", "8080")))


if __name__ == "__main__":
    main()
