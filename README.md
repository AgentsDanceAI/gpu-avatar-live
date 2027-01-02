<h1 align="center">gpu-avatar-live</h1>

<p align="center">
  <b>实时数字人直播，支持单卡部署和云端 API</b><br>
  用一张照片开播，支持实时语音对话、弹幕互动、动作控制和 RTMP 推流。<br>
  本地可运行 Vidu S3 Avatar Mini 或商汤 SenseNova-Realita，也可接入 <a href="#商汤-realita-云端">商汤 Realita 云端 API</a> 或 Vidu 云端。
</p>

<p align="center">
  <b>简体中文</b> · <a href="README.en.md">English</a> · <a href="https://dshcloud.online/blog/">官网技术博客</a> · <a href="#数字人微信交流群">微信交流群</a>
</p>

- [**RTX 5090 单卡实测**](https://dshcloud.online/blog/rtx-5090-vidu-vs-realita.html)　用同一张照片和 10 秒语音生成整段视频，Vidu S3 用了 **5.09 秒**，商汤 Realita 用了 **9.56 秒**。只计渲染耗时，取预热后三次的中位数。
- [**千问 Omni 语音打断**](https://dshcloud.online/blog/omni-interrupt.html)　开麦对话时，直接插话就能打断数字人。开播台收到 `speech_started` 就取消当前回复并清空暂存音频，无需等待转写。

<p align="center">
  <a href="#-快速开始"><img src="https://img.shields.io/badge/快速开始-跑起来-06B6D4?style=for-the-badge" alt="快速开始"></a>
  <a href="#-为什么做这个"><img src="https://img.shields.io/badge/先看-背景-F59E0B?style=for-the-badge" alt="先看背景"></a>
  <a href="#-实测"><img src="https://img.shields.io/badge/RTX_PRO_6000-45_fps-8B5CF6?style=for-the-badge" alt="RTX PRO 6000 实测 45 fps"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-22C55E?style=for-the-badge" alt="MIT"></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/CUDA-12.8_·_sm__120a-76B900?logo=nvidia&logoColor=white" alt="CUDA 12.8 · sm_120a">
  <img src="https://img.shields.io/badge/GPU-RTX_5090_·_PRO_6000-76B900?logo=nvidia&logoColor=white" alt="RTX 5090 · RTX PRO 6000">
  <img src="https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/输出-RTMP_·_fMP4_·_WebSocket-111111" alt="RTMP · fMP4 · WebSocket">
  <a href="https://github.com/AgentsDanceAI/gpu-avatar-live/discussions"><img src="https://img.shields.io/badge/Discussions-讨论区-24292F?logo=github&logoColor=white" alt="Discussions"></a>
  <a href="https://x.com/AgentsDanceAI"><img src="https://img.shields.io/badge/X-@AgentsDanceAI-000000?logo=x&logoColor=white" alt="X"></a>
</p>

<p align="center">
  <img src="img/09-studio-qinghe.png" alt="数字人开播台：弹幕、点歌、礼物、背景、音乐、麦克风和动作控制" width="860">
</p>

> **⚠️ 先读许可**：本仓库代码是 MIT，但它驱动的 locavatar 引擎和模型权重各有许可。Vidu S3 社区许可和 MiniMax H3 许可（SenseNova-Realita 的权重）都**不覆盖美国、英国、欧盟、韩国**；商用要在界面上标注「Vidu S3」或「MiniMax H3」；年收入分别超过 100 万美元、2000 万美元要另拿授权。详见 [许可与合规](#️-许可与合规)。

---

## 🤔 为什么做这个

云端的实时数字人 API 按秒计费。以 Vidu 国内站 2026 年 12 月的公开价为例：「实时交互数字人组件版」0.03 元/秒，约合 **108 元/小时**；「实时交互数字人」0.09 元/2 秒，约合 **162 元/小时**。一天播 24 小时，就是两三千元。

Vidu S3 开源了 Avatar Mini 的权重，商汤开源了 SenseNova-Realita（基于 MiniMax H3），[locavatar](https://github.com/locraftapp/locavatar) 又把这两个模型都做成了单卡 C++/CUDA 实现，一张 RTX 5090 出画面就比实时还快。但 locavatar 是「给一段音频，出一段视频」的离线工具，要拿来直播还缺一层：

- 声音是一句一句流式来的，要切成引擎能吃的段，**切在哪里决定了说话卡不卡**；
- 没人说话时屏幕不能停，要有待机画面，说话和待机之间**不能看出接缝**；
- 画面要同时**推 RTMP** 给直播平台，还要**回传给网页**实时看；
- 显卡机多半是租的，常常**开不了对外端口**。

gpu-avatar-live 补的就是这一层，外加一个能直接开播的网页开播台。

| 方案 | 每小时成本（人民币） | 说明 |
|---|---:|---|
| Vidu 云端实时数字人 API | 108–162 元 | Vidu 国内站公开价，按秒计费 |
| **单卡自建（本项目）** | **约 8.4 元** | AutoDL 按量租一张 RTX PRO 6000 的价格（2026-12）；自有显卡只花电费 |

<sub>价格以各平台官网为准。自建这边还要另付大模型（Realtime 语音）的调用费。</sub>

## ✨ 特点

- **单卡实时**：RTX PRO 6000 上 NVFP4 模式输出 768×1280 达到 **45 fps**，直播只要 24 fps。
- **两种本地模型，一个环境变量切换**：Vidu S3 Avatar Mini（默认，最快）或 SenseNova-Realita H3（首帧更快、脸更贴近原照片），`LOCAVATAR_ENGINE=h3` 就换，其余流程一模一样。
- **换动作（H3，实验性）**：开播台上点「挥手」「比心」「作揖感谢」…或者自己写一句，把动作提示词交给 H3；开场打招呼自动挥手，谢礼物自动比心。RTX PRO 6000 实测截帧里还看不出明显的动作，模型不一定照做。
- **显卡机主动连出去**：显卡机不用开端口、不用公网 IP，断线自动重连。很多算力平台开对外端口要额外认证，比如 AutoDL 开自定义服务要实名。
- **说话不卡**：一句话整句交给引擎；必须在句中切时，只切在 0.5 秒整数倍里最安静的那个点；按「屏上还能放多久」提前开画。实测连说 38 秒只停住 1 帧。
- **看不出接缝**：没人说话时放待机画面（两段 3 秒安静片段首尾相接，循环播放）；说话和待机之间、段和段之间都做 5 帧交叉淡化。
- **一份画面，三路输出**：RTMP 推直播平台；分片 MP4 回传网页，用 MediaSource 直接播，比直播画面晚约 1 秒；每秒 4 张 JPEG 预览给不支持 MediaSource 的浏览器兜底。
- **换场不卡死**：引擎在独立的进程组里跑，停播时连子进程一起结束；收尾的每一步都有超时，开播、停播不会堵住消息接收。
- **自带开播台**：大模型直接出声音，能接弹幕、谢礼物、点歌、没人说话时自己找话；附带读抖音公屏的浏览器脚本。
- **没有显卡也能播**。选择[商汤 Realita 云端 API](#商汤-realita-云端)或 [Vidu 云端](#️-接入-vidu-云端)，无需下载模型或运行 GPU worker。
- **合规角标**：画面右下角默认带「AI 生成 · Powered by Vidu S3」，用 H3 时自动换成「AI 生成 · Powered by MiniMax H3」。

## 📰 最新动态

- **2026-12-28** 新增[商汤 Realita 云端 API](#商汤-realita-云端)。支持语音打断和动作控制。留空推流地址可在网页预览，填写地址后由商汤直接推流到直播平台。

- **2026-12-18** **RTX 5090 实测跑通直播；改正下载命令**：默认 384×576 在 5090（NVFP4）上直播实测是实时的 1.7–1.9 倍；原先的 `--exclude "*_int4.safetensors"` 会把文本编码器一起排除，引擎还会检查 INT4/INT8 两个大文件在不在，见「下载模型」。
- **2026-12-17** **大尺寸底图不再卡**：worker 按底图尺寸估引擎速度，S3 开播后改按实测速度切段（底图 480×800 在 RTX 5090 上只比实时快 1.12 倍，原先按 384×576 的 1.8 倍算，说话时画面会停住）；推流码率随画面大小放大；开播台可用 `STUDIO_SIZE` 设底图尺寸。
- **2026-12-17** **H3 真卡跑通直播**：RTX PRO 6000、768×1152，推流 24 fps 0 停帧 0 丢帧，开播到能说话 18–26 秒，第一包声音到开口约 4.5 秒；H3 改成「引擎空了再取」切段，25 秒长句按 1 倍实时送进来多停约 1.5 秒（等声音时淡回待机，不定格）。注意：直播时要先攒约 2.5 秒声音再交给 H3，开口反而比 S3（约 2.75 秒）慢。
- **2026-12-17** **开播台换动作（实验性）**：用 H3 出画面时，开播台多了一排动作按钮和自定义动作；正在说话就用在下一句上，没说话就单独画一段 3 秒的。实测截帧里动作还不明显。
- **2026-12-17** **支持 SenseNova-Realita（H3）**：`LOCAVATAR_ENGINE=h3` 换成 H3 出画面，RTX PRO 6000 上 768×1152 实测 35 fps、首帧约 1.5 秒，详见 [换成 SenseNova-Realita（H3）](#5-换成-sensenova-realitah3)。
- **2026-12-15** **开播台接入 Vidu 云端**：「出画方式」可以选 Vidu 实时交互数字人组件版，没有显卡也能开播，详见 [接入 Vidu 云端](#️-接入-vidu-云端)。
- **2026-12-14** 🎉 **首次开源**：显卡机推流程序 `worker.py`、命令行示例 `demo_server.py`、网页开播台 `studio/`。同一天合进两项改进：句中切段防卡顿；换场时引擎卡死的问题。

## 📊 实测

测法和 RTX 5090 的公开跑分相同：用 `--benchmark`、项目自带的示例图、音频和提示词，时长 5 秒，取 `warm_generation_fps`。我们用的是 NVFP4 模式（`--cache-backbone-nvfp4 --cache-refiner-nvfp4 --sage-attention all`）。

| 底图 | 放大 | 输出 | RTX PRO 6000（NVFP4） | RTX 5090（MXFP8） |
|---|:---:|---|---:|---:|
| 384×640 | 2× | 768×1280 | **45.1 fps** | 40.66 fps |
| 480×800 | 2× | 960×1600 | **31.7 fps** | 26.99 fps |
| 512×864 | 2× | 1024×1728 | **27.0 fps** | 22.90 fps |
| 768×1280 | 1× | 768×1280 | 13.6 fps | 11.45 fps |

> 表里是单独跑 5 秒片段的出帧速度。直播固定推 24 fps，要看的是「比实时快几倍」：底图 480×800 在 RTX PRO 6000 上是 1.32 倍，RTX 5090 上只有 1.12 倍，余量很小；默认的 384×576 约 2 倍（我们在 RTX 5090 上直播实测 1.7–1.9 倍）。worker 开播时按底图尺寸估速度；S3 画完开头两段待机画面后，改按实测速度切段；推流码率也按画面大小放大（`PUSH_KBPS` / `PREVIEW_KBPS` 可以直接指定）。开播台用大尺寸设 `STUDIO_SIZE=480x800`，形象图最好也裁成和底图一样的比例。

接进直播以后（RTX PRO 6000，底图 384×576，2× 放大到 768×1152）：

| 指标 | 实测 |
|---|---|
| 显卡机收到开播到可以说话 | 约 13 秒（加载模型、先画两段待机画面） |
| 推流 | 24 fps，0 丢帧 |
| 第一包声音到开口 | 约 2.75 秒（屏上空着、声音按 2 倍实时送进来） |
| 连说两句（8 秒 + 30 秒） | 声音按 2 倍实时和 1 倍实时送进来，都只停住 1 帧 |
| 网页看到的画面 | 768×1152、24 fps，比推流晚约 1 秒 |

<p align="center">
  <img src="img/04-demo-frames.jpg" alt="出画面示例" width="49%">
  <img src="img/06-seams.jpg" alt="接缝前后 6 帧：看不出切换" width="49%">
</p>

### SenseNova-Realita（H3）

用 worker 同款的 live-worker 协议直接压引擎：RTX PRO 6000，同一张形象图配 8 秒中文语音，取第 2、3 次请求的均值（第一次含约 20 秒预热）。「实时倍数」是语音时长除以总耗时（含首帧），**大于 1 才能直播不卡**。

| 底图 | 放大 | 输出 | VAE | 出帧 | 实时倍数 | 首帧 |
|---|:---:|---|:---:|---:|---:|---:|
| 480×640 | 1× | 480×640 | fast8 | 41.4 fps | 1.33 | 1.4 秒 |
| 480×640 | 1× | 480×640 | sol24 | 38.4 fps | 1.24 | 1.5 秒 |
| **384×576** | **2×** | **768×1152** | **fast8** | **35.5 fps** | **1.15** | **1.5 秒** |
| 384×576 | 2× | 768×1152 | sol24 | 34.2 fps | 1.12 | 1.5 秒 |
| 480×640 | 2× | 960×1280 | fast8 | 32.7 fps | 1.06 | 1.7 秒 |
| 480×640 | 2× | 960×1280 | sol24 | 30.7 fps | 0.99 | 1.8 秒 |
| 416×640 | 2× | 832×1280 | fast8 | 30.0 fps | 0.99 | 1.7 秒 |
| 448×672 | 2× | 896×1344 | fast8 | 27.0 fps | 0.89 | 1.9 秒 |

同尺寸（768×1152）下，Vidu S3 约 49 fps，H3 约 35 fps。首帧：locavatar 公开的 RTX 5090 数据里 S3 是 2.3 秒、H3 是 1.25 秒；我们在 RTX PRO 6000 上测到 H3 是 1.4–1.9 秒。**要清晰度和余量选 S3，要脸更像原照片选 H3**（H3 引擎首帧快，但直播里要先攒声音，实测开口约 4.5 秒，比 S3 慢）；H3 想直播不卡，输出别超过 960×1280。显存占用约 24 GiB。

<p align="center">
  <img src="img/08-s3-vs-h3.jpg" alt="同一张形象图：左 Vidu S3，右 SenseNova-Realita H3，都是 768×1152" width="70%">
</p>

## 🚀 快速开始

已有商汤密钥？直接看[商汤 Realita 云端 API 接入步骤](#商汤-realita-云端)。使用 [Vidu 云端](#️-接入-vidu-云端)也可以跳过下面的显卡配置和模型下载。

### 0. 准备

| 需要 | 说明 |
|---|---|
| 显卡 | Blackwell 架构（sm_120）。RTX 5090 和 RTX PRO 6000 我们都实测过，别的卡没测 |
| 环境 | Linux、CUDA 12.8、PyTorch 2.8.0（cu128）、gcc 11+。AutoDL 上直接选「PyTorch 2.8.0 / Python 3.12 / CUDA 12.8」镜像 |
| 磁盘 | 模型全量 52 GiB，只下 NVFP4 要用的文件约 21 GiB |
| 时间 | 最费时间的是下模型：国内走 hf-mirror 只有 2–7 MB/s，21 GiB 要 1–3 小时 |

### 1. 编译 locavatar

```bash
git clone https://github.com/locraftapp/locavatar.git && cd locavatar
apt-get install -y libssl-dev                # 编译要 OpenSSL 头文件（精简版系统镜像里没有）
pip install cmake ninja                      # 系统自带的 cmake 3.22 不够，要 3.25+
# 分词器是 Rust 写的，Cargo.lock v4 要 cargo ≥ 1.78（Ubuntu 22.04 apt 装的 1.75 不行）。国内用 rsproxy：
export RUSTUP_DIST_SERVER=https://rsproxy.cn RUSTUP_UPDATE_ROOT=https://rsproxy.cn/rustup
curl -sSf https://rsproxy.cn/rustup-init.sh | sh -s -- -y --profile minimal && source ~/.cargo/env
torch_root=$(python -c 'import torch,pathlib;print(pathlib.Path(torch.__file__).parent)')
cmake -S . -B build-sm120 -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_COMPILER=/usr/local/cuda-12.8/bin/nvcc \
  -DCMAKE_CUDA_ARCHITECTURES=120a \
  -DLOCAVATAR_BUILD_VIDU_S3=ON -DLOCAVATAR_BUILD_H3=OFF \
  -DLOCAVATAR_LIBTORCH_ROOT=$torch_root -DLOCAVATAR_CUDNN_ROOT=$torch_root/../nvidia/cudnn
cmake --build build-sm120 --target vidu_generate vidu_validate -j $(nproc)
```

> **架构一定要写 `120a`，不能写 `120`。** CUDA 12.8 下用 `120` 编，FP4 打包指令 `cvt.rn.satfinite.e2m1x2` 会报 `not supported on sm_120`。它是 Blackwell 的架构专属指令，只有 `sm_120a` 这个目标才放行。

<details>
<summary>编译报错截图</summary>

![ptxas 报错](img/02-ptxas-error.png)

</details>

### 2. 下载模型

```bash
# 国内先 export HF_ENDPOINT=https://hf-mirror.com
# NVFP4 模式只读 *_nvfp4.safetensors，INT4 主干和 INT8 精修两个大文件可以不下（约省 31.6 GiB）。
# 文本编码器 vidu_s3_t5gemma_9b_int4.safetensors 要下 —— 别用 "*_int4.safetensors" 这种宽匹配把它也排除了
huggingface-cli download locraftapp/vidu-s3-avatar-mini-int4 --local-dir models/avatar-mini-int4 \
  --exclude "*backbone_int4.safetensors" "*refiner_int8.safetensors"
# 引擎启动时会检查这两个文件在不在（只检查、不读），放两个空文件占位
touch models/avatar-mini-int4/diffusion_models/vidu_s3_avatar_mini_backbone_int4.safetensors \
      models/avatar-mini-int4/diffusion_models/vidu_s3_avatar_refiner_int8.safetensors
```

太慢的话，可以拿到文件列表后用 `aria2c -x 16 -s 16 -j 4` 多连接下。

### 3. 跑通命令行示例

一张形象图加一段音频，开一场直播，把回传的画面存成 `out/live.mp4`。worker 和示例服务端可以在同一台显卡机上跑。

```bash
git clone https://github.com/AgentsDanceAI/gpu-avatar-live.git && cd gpu-avatar-live
pip install -r requirements.txt
apt-get install -y fonts-wqy-microhei        # 角标里的中文要用

# 终端 1：示例服务端
python demo_server.py --secret s3cret --image portrait.png --audio speech.wav
# 可选：--rtmp "rtmp://推流地址"  同时推到直播平台
#       --prompt "2D anime style …"  二次元形象要写明画风，不写就按写实直播出

# 终端 2：worker
AVATAR_SERVER_URL=ws://127.0.0.1:8765 AVATAR_SECRET=s3cret \
LOCAVATAR_BIN=../locavatar/build-sm120/bin/vidu_generate \
LOCAVATAR_MODELS=../locavatar/models/avatar-mini-int4 \
python worker.py
```

跑完以后，`out/live.mp4` 就是 worker 回传的画面，24 fps，带声音。

### 4. 开网页开播台

```bash
# 开播台：任意一台机器都行，只要显卡机连得到
STUDIO_TOKEN=网页登录口令 AVATAR_SECRET=和显卡机共用的密钥 REALTIME_API_KEY=百炼或 OpenAI 的 Key \
python studio/studio.py                       # 默认监听 0.0.0.0:8080

# 显卡机：把 worker 指向开播台
AVATAR_SERVER_URL=wss://开播台域名/worker AVATAR_SECRET=同上 \
LOCAVATAR_BIN=… LOCAVATAR_MODELS=… python worker.py
```

浏览器打开开播台，输入口令，上传形象图，点「开播」。显卡机大约 13 秒起好引擎，然后她会先跟大家打个招呼。

两台开播台共用一张显卡时，给同一个 worker 额外设置 `AVATAR_SECONDARY_URL=wss://第二台域名/worker`。两台须使用同一个 `AVATAR_SECRET`，只填写可信且指向不同开播台的地址。两条连接独立重连，先开播的一方占用显卡，另一方会收到占用提示。停播清理完成后可重新申请，未成功的请求不会排队自动开播。只配原来的地址时保留单台换场行为。

云端模式可以用[商汤 Realita](#商汤-realita-云端)或 [Vidu](#️-接入-vidu-云端)。下面以 Vidu 为例。

```bash
STUDIO_TOKEN=网页登录口令 REALTIME_API_KEY=百炼的 Key VIDU_API_KEY=Vidu 开放平台的 Key \
STUDIO_MAX_SECONDS=30 python studio/studio.py        # 先试 30 秒; 正式开播去掉这一项
```

> `STUDIO_TOKEN`、`REALTIME_API_KEY` 必填；`AVATAR_SECRET`（自建显卡）、`VIDU_API_KEY`（Vidu 云端）、`REALITA_AK` + `REALITA_SK`（商汤云端）至少配一组，缺了开播台会拒绝启动。放到公网时，请挂在 HTTPS 反向代理（Caddy / Nginx）后面，worker 用 `wss://` 连。

### 5. 换成 SenseNova-Realita（H3）

H3 和 S3 用同一个 locavatar 仓库，编译时打开 H3 就行（不需要 LibTorch）；模型另下，约 37 GiB。

```bash
cd locavatar
cmake -S . -B build-sm120a-h3 -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_COMPILER=/usr/local/cuda-12.8/bin/nvcc -DCUDAToolkit_ROOT=/usr/local/cuda-12.8 \
  -DCMAKE_CUDA_ARCHITECTURES=120a \
  -DLOCAVATAR_BUILD_VIDU_S3=OFF -DLOCAVATAR_BUILD_H3=ON -DLOCAVATAR_BUILD_TESTS=OFF
cmake --build build-sm120a-h3 --target h3_stream_daemon h3_generate h3_decode -j $(nproc)

# h3_live_worker.py 要 torch（NanoVSR 放大）和 tokenizers 0.22.2 —— 1.0 改了接口，会报 'token_to_id'
pip install "tokenizers==0.22.2"

# 模型：跳过 25 GiB 的旧版 INT8 文本编码器；只要 RTX PRO 6000 / 5090 用得到的文件，约 37 GiB
huggingface-cli download locraftapp/h3-realtime --local-dir models/h3-realtime \
  --include "LICENSE" "README.md" "tokenizer/*" "upscale_models/*" "vae/*" \
  "diffusion_models/minimax_h3_sensenova_realita_v1_pruned_svdquant_nvfp4.safetensors" \
  "text_encoders/qwen3vl_32b_minimax_h3_nvfp4_convrot.safetensors"
```

worker 换个引擎就行，开播台、demo_server 都不用改：

```bash
AVATAR_SERVER_URL=… AVATAR_SECRET=… \
LOCAVATAR_ENGINE=h3 \
LOCAVATAR_SRC=../locavatar \
LOCAVATAR_BIN=../locavatar/build-sm120a-h3/bin/h3_stream_daemon \
LOCAVATAR_MODELS=../locavatar/models/h3-realtime \
H3_VAE=fast8 \
python worker.py
```

- 底图宽高都要是 **32 的倍数**（384×576、480×640 可以，480×720 不行）。
- `H3_VAE=sol24` 画面更清楚，慢 4–7%；`fast8` 最快。
- H3 固定用 SenseNova-Realita 官方的结构化提示词，开播时传的 `prompt` 不起作用；动作用开播台的「让她做个动作」换（见下）。
- 换动作要改 locavatar 的 `h3_live_worker.py` 一行（让每段请求能带动作提示词）。worker 开播时在显卡机本地抄一份改好用，不动原文件；上游那行变了就自动退回原版，只是换不了动作。
- 开播要多等一会儿：H3 第一次出画面要预热约 20 秒，RTX PRO 6000 实测开播到能说话 18–26 秒（S3 约 13 秒）；第一包声音到开口约 4.5 秒（S3 约 2.75 秒）。

遇到问题先看 [常见问题](#-常见问题)。

### 6. 在同一张卡上切换 S3 和 H3

先安装两套引擎和权重，保留现有 S3 的启动配置。在同一个 worker 进程的环境中增加以下变量，路径改成自己的安装目录。

```bash
export LOCAVATAR_SRC=/path/to/locavatar
export LOCAVATAR_H3_BIN="$LOCAVATAR_SRC/build-sm120a-h3/bin/h3_stream_daemon"
export LOCAVATAR_H3_MODELS="$LOCAVATAR_SRC/models/h3-realtime"
```

重启 worker 后，在开播台选择「自建显卡」和「数字人模型」。同一时间只加载一个引擎，停播后切换模型再开播即可对比。默认引擎仍由 `LOCAVATAR_ENGINE` 决定。若以 H3 为默认引擎，可设置 `LOCAVATAR_S3_BIN` 和 `LOCAVATAR_S3_MODELS` 增加 S3。附加模型的程序和权重路径需要同时配置。编译器找不到 cuDNN 时，将 `LOCAVATAR_CUDNN_ROOT` 传给 CMake，并把该目录下的 `include` 加入编译环境的 `CPATH`。

## 🎛️ 网页开播台

`studio/` 是一个 Python 单文件服务加两个静态页面，开播用到的环节都在里面：

- **出画方式**。选择「自建显卡」「商汤 Realita 云端」或「Vidu 云端」。在自己的机器上跑 SenseNova-Realita 时，先选「自建显卡」，再选模型。
- **开播**：上传形象图，写名字和人设，选嗓子，填抖音推流地址，不填就只在网页里看，再点「开播」。每场最长 4 小时。
- **大模型**：用 OpenAI Realtime 协议的语音模型直接出 24 kHz 的声音，不用另外接 TTS。默认接阿里百炼的 Qwen-Omni-Realtime；要接 OpenAI，设 `REALTIME_URL` 和 `REALTIME_OPENAI=1`。
- **弹幕和礼物**：弹幕攒 1 秒一起回，一次最多回最近 4 条；收到礼物马上道谢；配了 `SONGS_DIR` 时发「点歌 歌名」会唱同名的歌（没配歌她不会提点歌）；30 秒没人说话，她会自己找话聊。
- **开麦对话**：点「开麦跟她说话」，浏览器麦克风直接送给大模型。停顿 0.5 秒算说完，她马上接话；她说话时你一开口她就停。实测（Vidu 云端）说完到大模型出声 0.74 秒。戴耳机，不然她会听到自己的声音。
- **照着说**：你输入一句话，她原样念出来。
- **换动作**：Vidu 云端按文字做（平台约 4 秒做出来），弹幕和你说的话里有「举右手、挥手、比心、点头……」也会自动做；显卡机跑 S3 时要给 locavatar 改一处（`--live-worker` 开播时多编码几条动作提示词、每段请求按 `action` 下标选；worker 读环境变量 `LOCAVATAR_LIVE_ACTIONS` 时就会用上，二进制里没有这个名字就当没有动作），实测举手、大爱心、比心、点赞、飞吻、敬礼等大的手臂动作都做得出来，胸前的小手势要写成「举到脸旁」这种大动作才出得来；H3（实验性：实测截帧里动作还不明显）。H3 的用法：挥手、比心、作揖感谢、点头、开心笑、惊讶、思考、点赞，或者自己写一句（英文更准）。她正在说话，动作用在下一句上；没在说话，就单独做一个约 3 秒的动作再回到待机。开场打招呼自动挥手，谢礼物自动比心。
- **网页预览**。自建显卡可以边推流边预览，Vidu 云端通过托管的 RTC 房间预览。商汤云端每场只能选一种输出，填写推流地址后请在收流端查看。
- **读抖音公屏**：开播用的电脑上，Chrome 装 Tampermonkey 和 `studio/gongping_reader.user.js`（开播台页面上有安装链接）。打开自己的抖音直播间网页，在脚本菜单里点「填上报地址」，粘贴开播台给的地址就行。脚本只读页面上已经显示出来的公屏，不调抖音接口，不抓包，也不登录任何账号。

> **抖音规范**：虚拟人直播需要真人实时驱动，还要标注 AI 生成。开播时请在抖音那边打开「内容由 AI 生成」。开播台不往人设里加任何规矩，需要的（比如被问到就说自己是 AI 虚拟主播）自己写进人设。

### 固定背景与换景（自建显卡）

配置多种形象后，在左栏选择角色，再点全身、半身、托腮或桌前直播。开播前切换角色会优先保留当前构图，同一角色更换构图会保留编辑过的名字、人设和嗓子。角色名用「·半身」「·托腮」「·桌前直播」后缀分组，不带后缀的版本默认为全身。

开播前和停播后，中间显示当前选中的角色形象或自己上传的图片。选好形象后，点顶部的「开播」，同一位置会变成「停播」。直播中在预览旁打开「背景」可以固定原背景，或点缩略图切换动态场景，关闭后回到模型原画。桌前预设可按各自的桌沿保留桌面和物件。大幅转身、手指、二次元配饰和发丝边缘可能有残影。

合成在显卡端完成，网页预览和直推共用同一帧。启用此功能需要在 worker 环境安装支持 CUDA 的 PyTorch 和 OpenCV，并在 `models/scenes/`（可用 `AVATAR_SCENES_DIR` 指定）放入以下文件。

- `matte.ts` 使用 [Robust Video Matting 官方发布的 MobileNetV3 FP16 TorchScript 模型](https://github.com/PeterL1n/RobustVideoMatting/releases)，校验值见 `scenes.py` 的 `MODEL_SHA`。模型单独安装，请遵守上游许可。
- `volcano.mp4` 来自 [USGS / M. Zoeller 的基拉韦厄火山实拍](https://www.usgs.gov/media/videos/january-22-2025-kilauea-episode-5-lava-fountain-high-resolution-video)，`wild.mp4` 来自 [Mixkit 林间日光](https://mixkit.co/free-stock-video/sunlight-crossing-the-branches-of-trees-1709/)。
- 新增的 Mixkit 场景包括[海边日落](https://mixkit.co/free-stock-video/sunset-from-a-peaceful-beach-44496/)、[山间瀑布](https://mixkit.co/free-stock-video/waterfall-landscape-572/)、[都市夜景](https://mixkit.co/free-stock-video/city-seen-from-the-heights-at-night-5011/)、[雨天窗景](https://mixkit.co/free-stock-video/window-on-a-rainy-day-2846/)、[暖冬壁炉](https://mixkit.co/free-stock-video/a-fireplace-lit-at-christmas-time-2707/)、[珊瑚海底](https://mixkit.co/free-stock-video/multicolored-coral-shot-with-fish-projections-4020/)。舞台和极光为程序生成。每个场景使用同名的 JPG 和 MP4，视频规格为 576×864 或 384×576、24 fps、288 帧。选择时先显示静帧，再异步加载视频，最多缓存最近 3 段循环。替换视频后需重启 worker。
- `volcano.jpg` 和 `wild.jpg` 是解码失败时回退用的 [火山](https://unsplash.com/photos/a-volcano-erupts-lava-as-it-erupts-into-the-night-sky-cZvdFHd2mVQ) 和 [山林](https://unsplash.com/photos/lush-green-valley-with-pine-trees-and-mountains-FIOGKSi6lgA) 竖版照片。网页缩略图放在 `studio/static/`。

首次开播会多花几秒预热模型。缺少模型或加载失败时，继续使用原画，开播后隐藏切换控件。此功能仅支持自建显卡。

场景图、缩略图和音视频请自行准备。桌前形象的 ID 可用 `-desk` 结尾。可选的 `models/scenes/desk.json` 用 300×450 参考图坐标标记桌沿高度和需要保护的区域，例如 `{"edges":{"host":370},"interiors":{"host":[[110,100],[190,100],[210,360],[90,360]]}}` 对应 `host-desk`。

### 背景音乐和点歌

「音乐」默认关闭。自建显卡开播后在预览旁点曲名、调音量，人物说话时降低音乐音量，点歌时暂停，歌曲缓冲播完再恢复。音乐只混入最终输出，不驱动口型。将 `cafe.wav`、`piano.wav`、`silk.wav`、`lofi.wav`、`pop.wav`、`dance.wav` 放入场景目录下的 `music/`，使用 24 kHz 单声道 16 位 PCM。

开播后，从左侧「歌单」下拉列表中选中歌名，再点「点歌」。观众可发「点歌 甜蜜蜜」或「切歌」。开麦后可说「唱一首后来吧」「切到夜曲」。说「切歌」「停止」「别唱了」可停止当前歌曲，直播和麦克风保持开启。右侧会记录点歌、开唱和语音停歌。麦克风转写缺失时，仅根据本轮明确的播放或停歌确认补执行，歌曲须在歌单中。

将歌曲放入 `SONGS_DIR`（默认 `PRESETS_DIR/songs`），按歌名命名，开播台服务启动时索引文件，点歌时才解码。点歌播放文件原声并驱动口型。

## 商汤 Realita 云端

使用[商汤 Realita 云端 API](https://www.sensetime.com/cn/products/realita)时，只需要运行开播台。无需安装 CUDA、下载模型或启动 `worker.py`。如果要在本机跑模型，请看[单卡部署 SenseNova-Realita](#5-换成-sensenova-realitah3)。

使用 Python 3.10 或更高版本，在 Bash 中运行下面的命令，按提示依次输入自定的网页登录口令、实时语音模型的 API Key，以及商汤的 AK 和 SK。输入时不会显示字符。已有项目和 Python 环境可从 `for key` 开始。

```bash
git clone https://github.com/AgentsDanceAI/gpu-avatar-live.git
cd gpu-avatar-live
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt 'websockets>=14'

for key in STUDIO_TOKEN REALTIME_API_KEY REALITA_AK REALITA_SK; do
  read -rsp "$key: " value </dev/tty
  echo
  export "$key=$value"
done
unset value
HOST=127.0.0.1 STUDIO_MAX_SECONDS=30 python studio/studio.py
```

打开 [http://127.0.0.1:8080](http://127.0.0.1:8080)，用刚才设置的口令登录。示例限制每场最多 30 秒，预览也会消耗额度。

1. 在「出画方式」选择「商汤 Realita 云端」，上传已获授权的照片。外观描述、动作、照片及主播的 24 kHz 单声道音频会发给商汤。账号密钥留在服务端，勿将带 JWT 的连接地址写入日志。
2. **网页预览**。留空推流地址，点击「开播」。浏览器通过声网 Web SDK 4.24.0 订阅音视频。开麦对话时可以打断主播，也可以点击「比心」测试动作。
3. **直接推流**。先停播，填入直播平台的 RTMP 或 RTMPS 地址再开播。商汤会直接推流到目标地址，网页不再订阅画面。请在收流端检查声音和画面。
4. **结束测试**。点击「停播」，关闭标签页不会停播。移除示例中的 `STUDIO_MAX_SECONDS=30` 后，首次选择商汤云端默认 1 分钟，单场最多 15 分钟。连接失败不会自动切到其他付费服务。

运行 `python -m unittest test_realita` 可在本地模拟预览、直推、动作、打断和停播，无需账号。测试不能代替实际验收。

## ☁️ 接入 Vidu 云端

没有显卡、或者想先试效果的话，开播台可以直接用 Vidu 开放平台的「实时交互数字人组件版」出画面。大模型、弹幕、礼物这些逻辑还在你自己的开播台里，Vidu 只负责把声音渲成会动嘴的人，再从平台托管的房间直推抖音。

1. 在 [Vidu 开放平台](https://platform.vidu.cn) 创建 API Key，设成环境变量 `VIDU_API_KEY`；
2. 开播台网页「出画方式」选「Vidu 云端」，其余照常；
3. 开播后，网页用阿里云 RTC 的网页 SDK 进平台托管的房间看画面，只收不发。

| 做什么 | 接口 |
|---|---|
| 建一场 | `POST /live/s_avatar/component`：`model`（默认 `vidu-s3`）· `resolution`（默认 `720p`）· `image_uri`（形象图 data URI）· `persona` · `managed_rtc: {provider: artc}` · `rtmp_urls`（推流地址） |
| 送声音 | `WSS /live/v1/external-lives/{id}/stream`：先发 `conn_init`（type=1），收到成功的回执（type=2）后，发 24 kHz 单声道 16 位 PCM 二进制帧，100 毫秒一包 |
| 她说的字 | type=10，平台据此配动作 |
| 挂断 | 我们发 type=5；对方挂断时收到 type=6 |

**按秒计费，挂断要靠自己。** 组件版按秒计费（1 积分/秒），平台又没有 HTTP 挂断接口，只能在会话的 WebSocket 上发挂断。开播台为此加了几道保险：

- 停播、到时长上限、进程退出（Ctrl-C）都会先发挂断；
- 建好会话却连不上 WebSocket 时，另开一条连接把它挂掉；
- 时长上限从建会话那一刻算起，试用时可以设 `STUDIO_MAX_SECONDS=30`；
- 进程被强杀的话，WebSocket 断开后平台会自己收尾。

## ⚙️ 配置

### worker.py（显卡机）

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `AVATAR_SERVER_URL` | 必填 | 服务器的 WebSocket 地址，比如 `wss://你的域名/worker` |
| `AVATAR_SECRET` | 必填 | 报到密钥，和服务器那边一样 |
| `LOCAVATAR_ENGINE` | `s3` | 用哪个模型出画面：`s3` = Vidu S3 Avatar Mini；`h3` = SenseNova-Realita（MiniMax H3） |
| `LOCAVATAR_BIN` | S3：`locavatar/build-sm120/bin/vidu_generate`<br>H3：`locavatar/build-sm120a-h3/bin/h3_stream_daemon` | 编好的引擎 |
| `LOCAVATAR_MODELS` | S3：`models/avatar-mini-int4`<br>H3：`models/h3-realtime` | 模型目录 |
| `LOCAVATAR_SRC` | `locavatar` | 只有 H3 用：locavatar 源码目录，要用里面的 `h3_live_worker.py` |
| `H3_VAE` | `fast8` | 只有 H3 用：`fast8`（最快）/ `sol24`（更清楚）/ `full` |
| `LOCAVATAR_PYTHON` | 跑 worker 的 Python | 只有 H3 用：跑 `h3_live_worker.py` 的 Python，要装 torch 和 `tokenizers==0.22.2` |
| `GPU_WORK` | 系统临时目录 | 工作目录，每场在下面单独建一个子目录 |
| `PUSH_KBPS` / `PREVIEW_KBPS` | 按画面大小算 | 推流 / 网页预览的视频码率（kbps）。不设时 768×1152 是 3000 / 2000，像素多了按比例加，最高 8000 / 5000 |

### studio/studio.py（开播台）

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `STUDIO_TOKEN` | 必填 | 网页登录口令 |
| `REALTIME_API_KEY` | 必填 | 百炼或 OpenAI 的 Key |
| `AVATAR_SECRET` | 三选一 | 自建显卡：和显卡机共用的报到密钥 |
| `VIDU_API_KEY` | 三选一 | Vidu 云端：Vidu 开放平台的 API Key |
| `REALITA_AK` + `REALITA_SK` | 三选一 | 商汤云端，需同时提供 |
| `VIDU_API_KEYS` | 空 | 有好几个 Vidu 号时用：`名字=key,名字=key`。每次开播先问各号的积分包，挑最早到期、余额不少于 `VIDU_MIN_CREDITS`（默认 45，Vidu 平台自己的下限）的号先用，快过期的积分先花掉；这一场最长播到这个号的积分用完（1 积分/秒），下一场自动换下一个号 |
| `VIDU_API_URL` | `https://api.vidu.cn` | Vidu 接口地址（国内站） |
| `VIDU_MODEL` / `VIDU_RESOLUTION` | `vidu-s3` / `720p` | Vidu 云端用的模型和清晰度 |
| `STUDIO_MAX_SECONDS` | 空 | 每场最长多少秒，盖过网页上填的分钟数；Vidu 云端从建会话起算 |
| `STUDIO_SIZE` / `STUDIO_UPSCALE` | `384x576` / `2` | 自建显卡的底图尺寸（宽高都是 32 的倍数）和放大倍数 |
| `REALTIME_URL` | 百炼 `qwen3.8-omni-flash-realtime` | 任何 OpenAI Realtime 协议的地址 |
| `REALTIME_OPENAI` | 空 | 设成 `1` 时带上 OpenAI 要的 `OpenAI-Beta` 请求头 |
| `SONGS_DIR` | 空 | 点歌用的歌（wav / mp3 / m4a / flac / ogg），文件名就是歌名 |
| `PRESETS_DIR` | 空 | 预设形象：目录里放 `presets.json` 和形象图，网页上点一下就填好图、名字、人设、画风、嗓子。格式：`{"default": "a", "people": [{"id": "a", "name": "小雨", "image": "a.jpg", "voice": "Serena", "who": "人设", "prompt": "画风，可空"}], "voices": [{"id": "Serena", "name": "下拉框里的字"}]}`，`voices` 可省；改完不用重启 |
| `HOST` / `PORT` | `0.0.0.0` / `8080` | 监听地址 |

### demo_server.py（命令行示例）

| 参数 | 默认 | 说明 |
|---|---|---|
| `--secret` | 必填 | 和 worker 的 `AVATAR_SECRET` 一样 |
| `--image` | 必填 | 形象图，竖图，最好 2:3 |
| `--audio` | 必填 | 她要说的话，任意格式，会转成 24 kHz 单声道 |
| `--rtmp` | 空 | 推流地址 |
| `--size W H` | `384 576` | 引擎底图宽高，要是 32 的倍数 |
| `--upscale` | `2` | 1 或 2 |
| `--prompt` | 空 | 外观描述。二次元形象要写明画风，留空就按引擎默认的写实直播风格出 |
| `--listen` / `--out` | `0.0.0.0:8765` / `out` | 监听地址 / 输出目录 |

## 🏗️ 架构

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/AgentsDanceAI/gpu-avatar-live/main/docs/architecture-zh-dark.svg">
  <img alt="架构：开播台网页和抖音直播间网页连到 studio.py；studio.py 和大模型交换文字和语音，把 PCM 发给显卡机 worker.py；worker.py 驱动 locavatar 引擎（Vidu S3 或 SenseNova-Realita H3），推 RTMP 到直播平台，并把分片 MP4 回传" src="https://raw.githubusercontent.com/AgentsDanceAI/gpu-avatar-live/main/docs/architecture-zh-light.svg">
</picture>

- **worker.py** 只认一套很小的协议（见下）：收形象图和 PCM，回分片 MP4、预览和状态。它不关心声音是谁生成的，也不关心画面是哪个模型出的：S3 的 `vidu_generate --live-worker` 和 H3 的 `h3_live_worker.py` 在标准输入输出上说的是同一套话。
- **studio.py** 是这套协议的一种用法：大模型负责说什么，它负责把声音喂给显卡机、把画面转给网页。接自己的服务端时，照 `demo_server.py`（约 130 行）写一份就行。
- **商汤云端**由 [studio/realita.py](studio/realita.py) 通过 WebSocket 发送音频和动作。配置会话时，网页预览用 `managed_webrtc`，直接推流用 `rtmps_urls`。
- **Vidu 云端**走同一套「声音进、画面出」的思路：开播台把同一份 24k PCM 交给 Vidu 组件版，画面由平台渲染、推流。
- **大模型的 Key 只放在开播台**。显卡机上只有一个报到密钥，租来的机器上不放任何别的 Key。

## 📡 协议

WebSocket 由 worker 主动连到服务器。报到时带请求头 `X-GPU-Ticket: <到期秒>.<HMAC-SHA256(密钥, 到期秒) 的前 32 位>`，5 分钟内有效。文字帧都是 JSON。

**服务器 → worker**

| 消息 `type` | 字段 | 说明 |
|---|---|---|
| `start` | `session` · `image` · `size` · `upscale` · `rtmp` · `prompt` · `overlay` · `max_s` | 开一场。`image` 是 base64 的 JPG / PNG，`size` 是 `[宽, 高]`，`rtmp` 是推流地址列表 |
| 二进制帧 | — | 24 kHz 单声道 16 位 PCM，是数字人要说的话 |
| `flush` | — | 一句说完了，把攒着的声音马上拿去画。流式 TTS 或大模型在 `response.done` 这类事件上发 |
| `interrupt` | — | 打断，没播的全部丢掉 |
| `motion` | `text` · `seconds` · `next` | 换动作，只有 `ready` 里 `motion` 为真时才支持（H3）。`text` 是一句英文动作描述；正在说话就用在下一段上，没在说话就单独画 `seconds` 秒（1.5–6，默认 3）；`next` 为真表示只挂到接下来那句话上、不单独画 |
| `stop` | `session` | 停播 |

**worker → 服务器**

| 消息 `type` | 字段 | 说明 |
|---|---|---|
| `hello` | `name` · `engine` · `v` | 连上就报到。`name` 是「显卡名 · 模型名」，`engine` 是 `s3` 或 `h3` |
| `ready` | `session` · `width` · `height` · `pushing` · `motion` | 引擎起好、待机画面备好，可以说话了。`motion` 表示能不能换动作 |
| `stat` | `session` · `queued_s` · `speaking` · `rtmp_errors` · `dropped` · `live_dropped` · `holds` | 每 2 秒一次。`holds` 是累计停帧数，也就是「卡」了几帧 |
| `ended` | `session` · `why` | 这一场结束（停播 / 出错 / 到时长上限） |
| 二进制 `0x02` | — | 后面是分片 MP4 的初始化段（H.264 High@4.0 + AAC） |
| 二进制 `0x01` | — | 后面是一个分片，0.5 秒一片，每片从关键帧开始 |
| 二进制 `0xFF` | — | 后面是预览 JPEG，每秒 4 张 |

网页用 `MediaSource` 播放，codecs 写 `avc1.640028,mp4a.40.2`。新打开的网页先收初始化段，再收最近一片，就能接上直播。

## 🔬 设计要点

<details>
<summary><b>声音怎么切，说话才不卡</b></summary>

引擎一次吃一个 1–12 秒的音频文件（0.5 秒一档），所以不能边收边画。S3 整段先过主干再一窗一窗出画面，段越长第一窗越晚；H3 按 17 帧一块流式出，首帧稳定在 1.5 秒左右，但只比实时快 1.15 倍。worker 按引擎估「交出去多久出第一窗」和「画得多快」，据此决定什么时候切。

- 收到 `flush`，或者 1.2 秒没有新声音，就算这句说完了，整句交给引擎，只在这一段末尾补静音。
- 必须在句子中间切的时候（攒到 8 秒、屏上快播空了、空着等了 2.5 秒），只切在 0.5 秒整数倍里最安静的点，不补静音。补了静音，听起来就是话说到一半停一下。
- 屏上还能放多久 = 已经排上的 + 正在画的 − 还要画多久。不够下一段出第一窗的，就先把攒到的拿去画，不让画面停住干等。

</details>

<details>
<summary><b>待机画面和接缝</b></summary>

开播时用两个种子各生成一段 3 秒的安静片段，首尾交叉淡化接成一圈循环。说话片段和待机之间、段和段之间都做 5 帧交叉淡化，时间线按 24 fps 推进，网页和推流拿到的是同一份帧。

</details>

<details>
<summary><b>为什么让显卡机主动连出去</b></summary>

租来的显卡机多半在 NAT 后面，开对外端口要么要钱，要么要实名。反过来让显卡机主动连服务器，一个端口都不用开；机器重启后脚本自己重连。服务器那边用 HMAC 票校验，票 5 分钟过期，不怕被重放。

</details>

<details>
<summary><b>换场为什么不会卡死</b></summary>

引擎跑在独立的进程组里，停播时整组结束，最多等 5 秒。收尾的每一步都有超时；每条消息最多发 10 秒，发不出去就主动断开重连。开播和停播放在独立任务里执行，不会堵住接收；切换形象时先停旧场，再开新场。每场用单独的工作目录。

</details>

## ❓ 常见问题

- **S3 和 H3 选哪个**：要高清、要余量选 S3（768×1152 约 49 fps；960×1600 出帧够实时，但只快 1.1–1.3 倍，余量小）；要脸更像原照片选 H3（引擎首帧比 S3 快约 1 秒，但直播里要先攒声音，实测开口约 4.5 秒、比 S3 慢；768×1152 只有 35 fps，输出别超过 960×1280）。两个的许可都不覆盖美国、英国、欧盟、韩国。
- **编译报 `cvt.rn.satfinite.e2m1x2 not supported on sm_120`**：`CMAKE_CUDA_ARCHITECTURES` 写 `120a`，不能写 `120`。
- **编译 H3 报 `CMake 3.25 or higher is required`**：系统自带的 cmake 太旧，`pip install cmake ninja` 后用 pip 装的那个。
- **H3 报 `'Tokenizer' object has no attribute 'token_to_id'`**：`pip install "tokenizers==0.22.2"`，1.0 改了接口。
- **H3 报 `avatar size must be divisible by 32`**：底图宽高都改成 32 的倍数。
- **编译报 `lock file version 4 requires -Znext-lockfile-bump`**：cargo 太旧，用上面的 rustup 装新版，然后 `source ~/.cargo/env`。
- **worker 连不上，服务器返回 403**：先查两边的 `AVATAR_SECRET` 是否一致；再查两台机器的时间，相差超过 5 分钟票就会失效，装上 `chrony` 或 `ntpdate` 对一下时。
- **角标里的中文显示成方块**：装中文字体，`apt-get install -y fonts-wqy-microhei`。
- **网页只有一秒几张的截图，没有视频**：浏览器不支持 MediaSource，比如较老的 iOS Safari，会自动退回预览图。换桌面版 Chrome / Edge 看。
- **二次元形象出来变成真人**：引擎默认按写实直播风格出，要在 `--prompt`（开播台里是「外观描述」）写明画风，比如 `2D cel-shaded anime style`。
- **推流失败**：`stat` 里的 `rtmp_errors` 会一直涨。多半是推流地址填错或已经失效，回直播平台重新复制一份。
- **Vidu 云端报「建会话超时」**：平台偶尔会卡在建会话这一步，这时还没拿到会话号、也没开始渲染，过一会儿再试就行。

## 🛡️ 安全须知

- 开播台缺 `STUDIO_TOKEN`、或者 `AVATAR_SECRET` 、Vidu 和商汤云端均未配置，会拒绝启动；口令和密钥都用足够长的随机字符串，别提交进仓库。
- 开播台放公网时挂在 HTTPS 反向代理后面，worker 用 `wss://` 连。
- 推流地址等于直播间的钥匙，别截图外发，日志里也别打出来。
- 显卡机上只放 `AVATAR_SECRET`；大模型、商汤和 Vidu 的密钥只放在开播台，网页只拿到看房间用的一次性凭证。
- 读公屏脚本只读页面上已经显示出来的内容，不调抖音接口，也不碰账号。

## ⚖️ 许可与合规

- **本仓库代码**：[MIT](LICENSE)。
- **locavatar 引擎和模型权重**：不在 MIT 范围内，各有各的许可。要点如下，以原文为准。
- **Vidu S3 社区许可**：
  - 美国、英国、欧盟、韩国**不在授权范围内**；
  - 商用要在界面上显著标注「**Vidu S3**」，本项目推出去的画面默认带「AI 生成 · Powered by Vidu S3」角标；
  - 年收入超过 100 万美元，要先找授权方另签。
- **MiniMax H3 许可**（SenseNova-Realita 的权重用的就是它）：
  - 同样排除欧盟、英国、韩国、美国；
  - 产品上要写「Powered by MiniMax H3」，界面上显著显示「**MiniMax H3**」，选 H3 时角标默认就是「AI 生成 · Powered by MiniMax H3」；
  - 年收入超过 2000 万美元，要先拿 MiniMax 的书面授权；
  - 对外发布的生成内容要清楚标明是机器生成。
- **直播平台规范**：虚拟人直播请按平台要求标注 AI 生成，并保证有真人实时驱动。

本项目和 Vidu / 生数科技、商汤、MiniMax 都没有关联，也没有得到他们的背书。

## 💬 交流

### 数字人微信交流群

用微信扫码进群，聊聊显卡选型、模型部署、口型同步和直播延迟。

<img src="img/wechat-group.png" width="220" alt="用微信扫码加入 gpu-avatar-live 数字人交流群">

### 其他联系方式

- 用得不顺、发现 bug：提 [Issue](https://github.com/AgentsDanceAI/gpu-avatar-live/issues)
- 玩法、部署经验、想法：到 [Discussions](https://github.com/AgentsDanceAI/gpu-avatar-live/discussions) 聊
- 商务合作请加微信 `ldg859`，备注 GitHub
- 关注更新：X [@AgentsDanceAI](https://x.com/AgentsDanceAI)

## 🤝 参与贡献

欢迎 Issue 和 PR。改协议时请同时改 `worker.py`、`demo_server.py`、`studio/studio.py` 三处；涉及出画面或切段的改动，请在 PR 里附上实测数据，包括显卡、帧率和 `stat` 里的 `holds`（停帧数）。

## 🙏 致谢

- [locavatar](https://github.com/locraftapp/locavatar)：Vidu S3 Avatar Mini 和 SenseNova-Realita H3 的单卡 C++/CUDA 实现，本项目的引擎。
- Vidu S3 Avatar Mini：开源的数字人模型权重。
- [SenseNova-Realita](https://github.com/OpenSenseNova/SenseNova-Realita)：基于 [MiniMax H3](https://huggingface.co/MiniMaxAI/MiniMax-H3) 的实时数字人模型。
- [PyAV](https://github.com/PyAV-Org/PyAV)、[aiohttp](https://github.com/aio-libs/aiohttp)、[websockets](https://github.com/python-websockets/websockets)。

## ⭐ Star History

<a href="https://star-history.com/#AgentsDanceAI/gpu-avatar-live&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=AgentsDanceAI/gpu-avatar-live&type=Date&theme=dark" />
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=AgentsDanceAI/gpu-avatar-live&type=Date" />
    <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=AgentsDanceAI/gpu-avatar-live&type=Date" width="600" />
  </picture>
</a>

觉得有用的话，点个 ⭐ Star 支持一下。
