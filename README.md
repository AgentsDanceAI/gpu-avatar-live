# gpu-avatar-live

**单卡实时数字人直播**：把 [locavatar](https://github.com/locraftapp/locavatar)（Vidu S3 Avatar Mini 的单卡 C++ 实现）接成一个能直播的服务。服务器只管发「数字人要说的话」（PCM），显卡机负责出画面，直接推 RTMP 到直播平台，同时把画面回传给网页播放。

*Turn [locavatar](https://github.com/locraftapp/locavatar) (single-GPU Vidu S3 Avatar Mini) into a live-streaming digital human: your server sends speech PCM over WebSocket; the GPU box renders, pushes RTMP, and streams fragmented MP4 back for in-browser playback.*

- 在 **RTX PRO 6000** 上实测：768×1280 输出 **45 fps**；768×1152 输出约 49 fps。直播只要 24 fps，余量很大。
- 显卡机**主动连**服务器，不用开端口。很多算力平台开对外端口要额外认证，比如 AutoDL 的自定义服务要实名。
- 没人说话时放待机画面，说话片段和待机之间做交叉淡化，看不出接缝。
- 画面右下角默认带「AI 生成 · Powered by Vidu S3」角标（许可要求，见文末）。

```
你的服务器 ──WS (PCM / 指令)──▶ worker.py ──stdin──▶ vidu_generate --live-worker
                                   │◀──stdout (RGB 帧 + 48k 声音)──┘
                                   ├── RTMP ──▶ 抖音 / B 站 / 视频号 …
                                   └── 分片 MP4 / 预览 JPEG ──WS──▶ 你的服务器 ──▶ 网页 (MediaSource)
```

![接缝前后 6 帧](img/06-seams.jpg)

## 目录

| 文件 | 作用 |
|---|---|
| `worker.py` | 跑在显卡机上：连服务器、驱动 locavatar、切段、待机圈和交叉淡化、推 RTMP、回传分片 MP4 和预览 |
| `studio/` | **网页开播台**：大模型负责说话、接弹幕、谢礼物，显卡出画面，推流到抖音；网页直接看真画面；附带读抖音公屏的脚本（见第 5 节） |
| `demo_server.py` | 最小命令行示例：用一张图加一段音频开一场，把回传的画面存成 `out/live.mp4`。也是接自己服务端时的协议参考 |

## 1. 装 locavatar（以 RTX 5090 / PRO 6000 为例，sm_120）

环境：CUDA 12.8，PyTorch 2.8.0（cu128），gcc 11+。AutoDL 的「PyTorch 2.8.0 / Python 3.12 / CUDA 12.8」基础镜像可以直接用。

![nvidia-smi](img/01-nvidia-smi.png)

```bash
git clone https://github.com/locraftapp/locavatar.git && cd locavatar
pip install cmake ninja                      # 系统 cmake 3.22 不够, 要 3.25+
# 分词器是 Rust 写的, Cargo.lock v4 要 cargo ≥ 1.78 (Ubuntu 22.04 apt 的 1.75 不行)。国内用 rsproxy:
export RUSTUP_DIST_SERVER=https://rsproxy.cn RUSTUP_UPDATE_ROOT=https://rsproxy.cn/rustup
curl -sSf https://rsproxy.cn/rustup-init.sh | sh -s -- -y --profile minimal
torch_root=$(python -c 'import torch,pathlib;print(pathlib.Path(torch.__file__).parent)')
cmake -S . -B build-sm120 -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_COMPILER=/usr/local/cuda-12.8/bin/nvcc \
  -DCMAKE_CUDA_ARCHITECTURES=120a \
  -DLOCAVATAR_BUILD_VIDU_S3=ON -DLOCAVATAR_BUILD_H3=OFF \
  -DLOCAVATAR_LIBTORCH_ROOT=$torch_root -DLOCAVATAR_CUDNN_ROOT=$torch_root/../nvidia/cudnn
cmake --build build-sm120 --target vidu_generate vidu_validate -j $(nproc)
```

**注意架构要写 `120a`，不是 `120`。** CUDA 12.8 下用 `120` 编，会在 FP4 打包指令上报错：

![ptxas error](img/02-ptxas-error.png)

`cvt.rn.satfinite.e2m1x2` 是 Blackwell 的架构专属指令，只有 `sm_120a` 目标才放行。

**模型（52 GiB）**：`huggingface-cli download locraftapp/vidu-s3-avatar-mini-int4 --local-dir models/avatar-mini-int4`

在国内走 hf-mirror 很慢，只有 2–7 MB/s，有两个办法：
- **先只下 NVFP4 要用的文件**：NVFP4 模式只读预导出的 `*_nvfp4.safetensors`，可以先排除 `*_int4.safetensors` 和 `*_int8.safetensors` 这两个大文件，约 31.6G。
- **用 aria2 多连接下**：`aria2c -x 16 -s 16 -j 4`。

## 2. 实测

测法和 locavatar 作者测 5090 时相同：`--benchmark`，用作者的示例图、音频和提示词，时长 5 秒，取 `warm_generation_fps`。我们跑的是 NVFP4 模式（`--cache-backbone-nvfp4 --cache-refiner-nvfp4 --sage-attention all`）。

![build and benchmark](img/03-build-and-bench.png)

| 底图 | 放大 | 输出 | RTX PRO 6000（NVFP4） | 作者 RTX 5090（MXFP8） |
|---|---|---|---:|---:|
| 384×640 | 2× | 768×1280 | **45.1 fps** | 40.66 |
| 480×800 | 2× | 960×1600 | **31.7** | 26.99 |
| 512×864 | 2× | 1024×1728 | **27.0** | 22.90 |
| 768×1280 | 1× | 768×1280 | 13.6 | 11.45 |

![demo frames](img/04-demo-frames.jpg)

接进直播之后的数据：
- 显卡机报到后约 13 秒能开口，这段时间在加载模型、先画两段待机画面。
- 推流 24 fps、0 丢帧。
- 屏上空着时，从第一包声音到开口约 2.75 秒（声音按 2 倍实时送进来）。

## 3. 跑起来

```bash
pip install -r requirements.txt
apt-get install -y fonts-wqy-microhei            # 中文角标用

# 终端 1: 示例服务端 (和 worker 同一台机器也行)
python demo_server.py --secret s3cret --image portrait.png --audio speech.wav \
  [--rtmp "rtmp://推流地址"] [--prompt "二次元形象要写明画风"]

# 终端 2: worker
AVATAR_SERVER_URL=ws://127.0.0.1:8765 AVATAR_SECRET=s3cret \
LOCAVATAR_BIN=locavatar/build-sm120/bin/vidu_generate \
LOCAVATAR_MODELS=locavatar/models/avatar-mini-int4 \
python worker.py
```

跑完以后 `out/live.mp4` 就是 worker 回传的画面：24 帧，带声音。填了 `--rtmp` 的话，同一份画面会同时推到直播平台。

## 4. 接自己的服务端

协议细节看 `worker.py` 开头的注释，要点：

- **报到鉴权**：worker 连上来时带请求头 `X-GPU-Ticket: <到期秒>.<HMAC-SHA256(密钥, 到期秒) 前 32 位>`，5 分钟内有效。
- **开一场**：服务器发 `{"type":"start","session",...,"image":base64,"size":[384,576],"upscale":2,"rtmp":[...]}`，等 worker 回 `ready`。
- **说话**：服务器发二进制 24kHz 单声道 16 位 PCM。一句说完发 `{"type":"flush"}`，worker 收到后马上开始画。如果你的 TTS 或大模型是流式出声，在 `response.done` 这类事件上发 flush。
- **打断**：`{"type":"interrupt"}`。**停**：`{"type":"stop"}`。
- **回传**：
  - 二进制帧第一个字节是 `0x02` 时，后面是分片 MP4 的初始化段；`0x01` 是一片，每片都从关键帧开始，0.5 秒一片。网页用 `MediaSource` 播，codecs 写 `avc1.640028,mp4a.40.2`。新打开的网页先给初始化段，再给最近一片，就能接上。
  - `0xFF` 开头的是预览 JPEG，每秒 4 张。

## 5. 网页开播台（studio/）

![网页开播台](img/07-studio.png)

一个 Python 服务就能把整条直播链路串起来：

```
浏览器 (开播台网页) ──▶ studio.py ──Realtime WS──▶ 大模型 (直接出声音)
                          │  ▲
               PCM / 指令 ─┘  └─ 分片 MP4 / 预览
                          ▼
                     worker.py (显卡机) ──RTMP──▶ 抖音推流地址
抖音直播间网页 + 读公屏脚本 ──POST /api/ingest──▶ studio.py (弹幕 / 礼物进队列)
```

- **开播**：在网页上传形象图，写名字、人设，选嗓子，填抖音推流地址（不填就只在网页里看），点「开播」。显卡机起引擎大约 13 秒，之后她会先打个招呼。
- **大模型**：用 OpenAI Realtime 协议的语音模型，直接出 24k 声音，省掉单独的 TTS。默认接阿里百炼的 Qwen-Omni-Realtime；也能接 OpenAI 的 realtime 模型，设 `REALTIME_URL` 和 `REALTIME_OPENAI=1`。
- **弹幕**：攒 4 秒一起回，一次最多回最近 4 条。礼物马上道谢。「点歌 歌名」会唱 `SONGS_DIR` 里的歌。30 秒没人说话，她会自己找话。
- **让她照着说**：原样念出你给的一句话。
- **网页直接看**：右边播的就是推出去的画面，24 帧带声音，大约晚 1 秒。点「只留画面」可以给直播伴侣抓窗口。
- **读公屏**：开播电脑的 Chrome 装 Tampermonkey，再装 `studio/gongping_reader.user.js`，开播台页面上有安装链接。然后打开自己的抖音直播间网页，在脚本菜单里点「填上报地址」，粘贴开播台给的地址。脚本只读这个页面上已经显示出来的公屏，不调抖音接口，不抓包，也不登录任何账号。

```bash
pip install -r requirements.txt
# 开播台 (任意一台机器, 显卡机能连到就行)
STUDIO_TOKEN=网页登录口令 AVATAR_SECRET=和显卡机共用的密钥 REALTIME_API_KEY=百炼或 OpenAI 的 Key \
  [REALTIME_URL=…] [SONGS_DIR=./songs] python studio/studio.py          # 默认 0.0.0.0:8080
# 显卡机
AVATAR_SERVER_URL=ws://开播台地址:8080/worker AVATAR_SECRET=同上 \
LOCAVATAR_BIN=… LOCAVATAR_MODELS=… python worker.py
```

开播台对公网开放时，请放在 HTTPS 反向代理后面（Caddy / Nginx），worker 连接时用 `wss://`。

⚠️ **抖音规范**：虚拟人直播要真人实时驱动，还要标注 AI 生成。开播时在抖音那边打开「内容由 AI 生成」；内置人设里已经写了「被问到就说自己是 AI 虚拟主播」。

## 6. 许可

- **本仓库代码**：MIT。
- **locavatar 引擎和 Vidu S3 权重**：不在 MIT 范围内，各有各的许可。Vidu S3 社区许可的要点（以原文为准）：
  - 美国、英国、欧盟、韩国**不在授权范围**；
  - 商用要在界面上显著标注「**Vidu S3**」；
  - 年收入超过 100 万美元，要先找授权方另签。

本项目和 Vidu / 生数科技没有关联，也没有得到他们的背书。

## 交流

有问题或改进建议，欢迎提 Issue 或在 Discussions 里讨论。

交流 / 合作：ldg859（加好友请注明 GitHub 或 CSDN）
