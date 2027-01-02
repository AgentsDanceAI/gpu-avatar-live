<h1 align="center">gpu-avatar-live</h1>

<p align="center">
  <b>Live avatars on a single GPU or via cloud APIs</b><br>
  Go live with one photo, real-time voice conversations, audience chat, gesture controls and RTMP streaming.<br>
  Run Vidu S3 Avatar Mini or SenseTime SenseNova-Realita on your GPU, or use the <a href="#sensetime-realita-cloud">SenseTime Realita cloud API</a> or Vidu cloud.
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <b>English</b> · <a href="https://dshcloud.online/blog/">Official engineering blog (in Chinese)</a> · <a href="#wechat-group">WeChat group</a>
</p>

- [**Single RTX 5090 benchmark**](https://dshcloud.online/blog/rtx-5090-vidu-vs-realita.html) — Given the same photo and 10 seconds of speech, Vidu S3 rendered the full clip in **5.09 s** and SenseTime Realita in **9.56 s**. These are median render times across three runs after warm-up.
- [**Voice barge-in with Qwen Omni**](https://dshcloud.online/blog/omni-interrupt.html) — You can interrupt the avatar mid-sentence. When Qwen sends `speech_started`, the studio cancels the reply and clears queued audio without waiting for a transcript.

<p align="center">
  <a href="#-quick-start"><img src="https://img.shields.io/badge/Quick_start-run_it-06B6D4?style=for-the-badge" alt="Quick start"></a>
  <a href="#-why"><img src="https://img.shields.io/badge/Read-why-F59E0B?style=for-the-badge" alt="Why"></a>
  <a href="#-benchmarks"><img src="https://img.shields.io/badge/RTX_PRO_6000-45_fps-8B5CF6?style=for-the-badge" alt="45 fps on RTX PRO 6000"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-22C55E?style=for-the-badge" alt="MIT"></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/CUDA-12.8_·_sm__120a-76B900?logo=nvidia&logoColor=white" alt="CUDA 12.8 · sm_120a">
  <img src="https://img.shields.io/badge/GPU-RTX_5090_·_PRO_6000-76B900?logo=nvidia&logoColor=white" alt="RTX 5090 · RTX PRO 6000">
  <img src="https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/Output-RTMP_·_fMP4_·_WebSocket-111111" alt="RTMP · fMP4 · WebSocket">
  <a href="https://github.com/AgentsDanceAI/gpu-avatar-live/discussions"><img src="https://img.shields.io/badge/Discussions-Q%26A-24292F?logo=github&logoColor=white" alt="Discussions"></a>
  <a href="https://x.com/AgentsDanceAI"><img src="https://img.shields.io/badge/X-@AgentsDanceAI-000000?logo=x&logoColor=white" alt="X"></a>
</p>

<p align="center">
  <img src="img/09-studio-qinghe.png" alt="Studio with chat, song requests, gifts, backgrounds, music, microphone and gesture controls" width="860">
</p>

> **⚠️ Read the licenses first.** The code in this repo is MIT, but the locavatar engine and the model weights it drives have their own licenses. Neither the Vidu S3 Community License nor the MiniMax H3 license (which covers the SenseNova-Realita weights) **covers the United States, the United Kingdom, the European Union or South Korea**; commercial use must show "Vidu S3" or "MiniMax H3" in the UI; above US$1M (Vidu S3) or US$20M (MiniMax H3) in annual revenue you need separate authorization. See [Licenses & compliance](#️-licenses--compliance).

---

## 🤔 Why

Cloud real-time digital-human APIs bill by the second. Vidu's China site (public prices, December 2026) charges CNY 0.03/s for its real-time avatar component (about **CNY 108/hour**) and CNY 0.09 per 2 s for its full real-time avatar (about **CNY 162/hour**). Streaming around the clock costs a few thousand CNY a day.

Vidu S3 open-sourced the Avatar Mini weights, SenseTime open-sourced SenseNova-Realita (built on MiniMax H3), and [locavatar](https://github.com/locraftapp/locavatar) turned both into single-GPU C++/CUDA engines that render faster than real time on one RTX 5090. But locavatar is an offline tool: audio clip in, video clip out. Going live needs another layer:

- Speech arrives as a stream and has to be cut into clips the engine accepts. **Where you cut decides whether the avatar stutters.**
- The picture can never stop: there has to be an idle loop, and the switch between talking and idle **must not show a seam**.
- The picture has to be **pushed over RTMP** to the platform and **streamed back to a web page** at the same time.
- GPU boxes are usually rented and often **cannot open inbound ports**.

gpu-avatar-live is that layer, plus a web studio you can go live from.

| Option | Cost per hour (CNY) | Notes |
|---|---:|---|
| Vidu cloud real-time avatar API | 108–162 | Vidu China-site public prices, billed per second |
| **Self-hosted single GPU (this repo)** | **≈ 8.4** | Pay-as-you-go RTX PRO 6000 on AutoDL (Dec 2026); only electricity on your own card |

<sub>Check each provider for current prices. Self-hosting also pays for the LLM (realtime voice) separately.</sub>

## ✨ Highlights

- **One GPU, real time.** 768×1280 at **45 fps** on an RTX PRO 6000 in NVFP4 mode; a live stream needs 24.
- **Two local models, one env var.** Vidu S3 Avatar Mini (default, fastest) or SenseNova-Realita H3 (faster first frame, closer to the source photo): set `LOCAVATAR_ENGINE=h3` and nothing else changes.
- **Actions on demand (H3, experimental).** Press "wave", "heart", "thank"… in the studio, or type your own, and the motion prompt goes to H3; she greets with a wave and thanks gifts with a heart automatically. In our RTX PRO 6000 test the gestures were not clearly visible in sampled frames, so the model may not follow them.
- **The GPU box dials out.** No inbound port and no public IP needed, and it reconnects on its own. Many GPU clouds put extra checks on inbound ports (AutoDL, for example, requires real-name verification for custom services).
- **No stutter.** Whole sentences go to the engine in one piece. When a cut inside a sentence is unavoidable, it lands on the quietest point among 0.5 s boundaries, and rendering starts early based on how much picture is still queued. In testing, 38 s of continuous speech held a single frame once.
- **No seams.** While nobody talks, an idle loop plays (two quiet 3 s clips joined end to end). Talking ↔ idle and clip ↔ clip transitions use a 5-frame crossfade.
- **One picture, three outputs.** RTMP to the platform; fragmented MP4 back to the web page, played with MediaSource about 1 s behind the stream; 4 JPEG previews per second as a fallback for browsers without MediaSource.
- **Switching sessions never hangs.** The engine runs in its own process group and is stopped as a group; every teardown step has a timeout, and start/stop never block message handling.
- **Web studio included.** The LLM speaks directly, answers chat, thanks gifts, sings requested songs and makes small talk when the room is quiet; a userscript reads Douyin's live chat.
- **Cloud rendering**. Use the [SenseTime Realita cloud API](#sensetime-realita-cloud) or [Vidu cloud](#️-vidu-cloud-renderer) without downloading weights or running a GPU worker.
- **Compliance badge.** The pushed picture carries "AI 生成 · Powered by Vidu S3" in the bottom-right corner by default, or "AI 生成 · Powered by MiniMax H3" with H3.

## 📰 News

- **2026-12-28** Added the [SenseTime Realita cloud API](#sensetime-realita-cloud) with speech interruption and motion controls. Leave the push URL blank to preview in the browser, or supply a URL for direct streaming.

- **2026-12-18** **Live on an RTX 5090; download command fixed**: the default 384×576 measured 1.7–1.9× real time live on an RTX 5090 (NVFP4). The old `--exclude "*_int4.safetensors"` also dropped the text encoder, and the engine checks that the two big INT4/INT8 files exist; see "Download the weights".
- **2026-12-17** **Large base sizes no longer stall**: the worker estimates engine speed from the base size and, for S3, cuts speech by the speed it measures once live (a 480×800 base is only 1.12× real time on an RTX 5090; the old fixed 1.8× from 384×576 froze the picture mid-speech). The push bitrate scales with frame size, and the studio takes `STUDIO_SIZE`.
- **2026-12-17** **H3 runs live on a real card**: RTX PRO 6000 at 768×1152, 24 fps with 0 held and 0 dropped frames, 18–26 s from start to first words, about 4.5 s from first audio to lips moving. H3 now takes speech when the engine frees up; a 25 s sentence fed at 1× real time ran about 1.5 s long (it fades to idle while waiting, no frozen frames). Note that live, the worker buffers about 2.5 s of speech before handing it to H3, so lips start later than with S3 (about 2.75 s).
- **2026-12-17** **Actions in the studio (experimental)**: with H3, the studio gets a row of action buttons plus a free-text action; while she talks the action applies to the next sentence, otherwise a 3 s clip is rendered. Gestures were not clearly visible in our test frames yet.
- **2026-12-17** **SenseNova-Realita (H3) support**: set `LOCAVATAR_ENGINE=h3` to render with H3; 768×1152 runs at 35 fps on an RTX PRO 6000 with a first frame in about 1.5 s. See [Switch to SenseNova-Realita (H3)](#5-switch-to-sensenova-realita-h3).
- **2026-12-15** **Vidu cloud renderer**: the studio can now render with Vidu's real-time avatar component, no GPU required. See [Vidu cloud renderer](#️-vidu-cloud-renderer).
- **2026-12-14** 🎉 **First open-source release**: GPU-side worker `worker.py`, CLI demo `demo_server.py`, web studio `studio/`. The same day brought two fixes: no stutter when cutting inside a sentence, and no hang when switching sessions.

## 📊 Benchmarks

Measured the same way as the public RTX 5090 benchmark: `--benchmark`, the project's sample image, audio and prompt, 5 s clips, reporting `warm_generation_fps`. We ran NVFP4 mode (`--cache-backbone-nvfp4 --cache-refiner-nvfp4 --sage-attention all`).

| Base | Upscale | Output | RTX PRO 6000 (NVFP4) | RTX 5090 (MXFP8) |
|---|:---:|---|---:|---:|
| 384×640 | 2× | 768×1280 | **45.1 fps** | 40.66 fps |
| 480×800 | 2× | 960×1600 | **31.7 fps** | 26.99 fps |
| 512×864 | 2× | 1024×1728 | **27.0 fps** | 22.90 fps |
| 768×1280 | 1× | 768×1280 | 13.6 fps | 11.45 fps |

> These are frame rates for a standalone 5 s clip. A live stream is always 24 fps, so what matters is how much faster than real time the engine is: a 480×800 base is 1.32× on the RTX PRO 6000 and only 1.12× on the RTX 5090, which leaves little headroom; the default 384×576 is about 2× (1.7–1.9× measured live on an RTX 5090). The worker estimates speed from the base size at start, then, for S3, once the two idle clips it renders at start are done, cuts speech by the speed it actually measured; the push bitrate also scales with frame size (`PUSH_KBPS` / `PREVIEW_KBPS` override it). For a larger size in the studio set `STUDIO_SIZE=480x800`, and crop the portrait to the same aspect ratio as the base.

In a live session (RTX PRO 6000, base 384×576 upscaled 2× to 768×1152):

| Metric | Measured |
|---|---|
| From "start" to ready to talk | about 13 s (loading the model, rendering two idle clips) |
| RTMP push | 24 fps, 0 dropped frames |
| First audio packet to first lip movement | about 2.75 s (empty screen, audio arriving at 2× real time) |
| Two sentences back to back (8 s + 30 s) | 1 held frame, with audio at 2× and at 1× real time |
| Web view | 768×1152, 24 fps, about 1 s behind the stream |

<p align="center">
  <img src="img/04-demo-frames.jpg" alt="Sample frames" width="49%">
  <img src="img/06-seams.jpg" alt="Six frames around a seam: no visible switch" width="49%">
</p>

### SenseNova-Realita (H3)

Driven through the same live-worker protocol the worker uses: RTX PRO 6000, one portrait with 8 s of Chinese speech, mean of the 2nd and 3rd requests (the 1st includes about 20 s of warm-up). "Real-time factor" is speech length divided by total time including the first frame; **it must stay above 1 for a stutter-free stream**.

| Base | Upscale | Output | VAE | Render | Real-time factor | First frame |
|---|:---:|---|:---:|---:|---:|---:|
| 480×640 | 1× | 480×640 | fast8 | 41.4 fps | 1.33 | 1.4 s |
| 480×640 | 1× | 480×640 | sol24 | 38.4 fps | 1.24 | 1.5 s |
| **384×576** | **2×** | **768×1152** | **fast8** | **35.5 fps** | **1.15** | **1.5 s** |
| 384×576 | 2× | 768×1152 | sol24 | 34.2 fps | 1.12 | 1.5 s |
| 480×640 | 2× | 960×1280 | fast8 | 32.7 fps | 1.06 | 1.7 s |
| 480×640 | 2× | 960×1280 | sol24 | 30.7 fps | 0.99 | 1.8 s |
| 416×640 | 2× | 832×1280 | fast8 | 30.0 fps | 0.99 | 1.7 s |
| 448×672 | 2× | 896×1344 | fast8 | 27.0 fps | 0.89 | 1.9 s |

At the same 768×1152, Vidu S3 runs at about 49 fps and H3 at about 35 fps. First frame: locavatar's published RTX 5090 numbers are 2.3 s for S3 and 1.25 s for H3; we measured 1.4–1.9 s for H3 on the RTX PRO 6000. **Pick S3 for resolution and headroom; pick H3 for a face closer to the source photo** (H3's engine first frame is faster, but live it buffers speech first and measured about 4.5 s to lips, slower than S3). For a stutter-free H3 stream, stay at or below 960×1280 output. H3 uses about 24 GiB of VRAM.

<p align="center">
  <img src="img/08-s3-vs-h3.jpg" alt="Same portrait: Vidu S3 on the left, SenseNova-Realita H3 on the right, both 768×1152" width="70%">
</p>

## 🚀 Quick start

Using the [SenseTime Realita cloud API](#sensetime-realita-cloud) or [Vidu cloud](#️-vidu-cloud-renderer)? Skip GPU setup and model downloads.

### 0. Requirements

| What | Notes |
|---|---|
| GPU | Blackwell (sm_120). We tested the RTX 5090 and the RTX PRO 6000; other cards untested |
| Software | Linux, CUDA 12.8, PyTorch 2.8.0 (cu128), gcc 11+. On AutoDL, pick the "PyTorch 2.8.0 / Python 3.12 / CUDA 12.8" image |
| Disk | 52 GiB for all weights, about 21 GiB for just the NVFP4 files |
| Time | Downloading weights dominates. From mainland China, hf-mirror gives 2–7 MB/s, i.e. 1–3 hours for 21 GiB |

### 1. Build locavatar

```bash
git clone https://github.com/locraftapp/locavatar.git && cd locavatar
apt-get install -y libssl-dev                # the build needs OpenSSL headers (missing from minimal images)
pip install cmake ninja                      # needs cmake 3.25+; Ubuntu 22.04 ships 3.22
# The tokenizer is Rust; Cargo.lock v4 needs cargo >= 1.78 (Ubuntu 22.04 apt has 1.75)
curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal && source ~/.cargo/env
torch_root=$(python -c 'import torch,pathlib;print(pathlib.Path(torch.__file__).parent)')
cmake -S . -B build-sm120 -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_COMPILER=/usr/local/cuda-12.8/bin/nvcc \
  -DCMAKE_CUDA_ARCHITECTURES=120a \
  -DLOCAVATAR_BUILD_VIDU_S3=ON -DLOCAVATAR_BUILD_H3=OFF \
  -DLOCAVATAR_LIBTORCH_ROOT=$torch_root -DLOCAVATAR_CUDNN_ROOT=$torch_root/../nvidia/cudnn
cmake --build build-sm120 --target vidu_generate vidu_validate -j $(nproc)
```

> **Use `120a`, not `120`.** With `120` under CUDA 12.8, the FP4 pack instruction `cvt.rn.satfinite.e2m1x2` fails with `not supported on sm_120`. It is an architecture-specific Blackwell instruction that only the `sm_120a` target allows.

<details>
<summary>Screenshot of the build error</summary>

![ptxas error](img/02-ptxas-error.png)

</details>

### 2. Download the weights

```bash
# NVFP4 mode only reads *_nvfp4.safetensors, so the big INT4 backbone and INT8 refiner can be skipped (~31.6 GiB saved).
# You do need the text encoder vidu_s3_t5gemma_9b_int4.safetensors; a broad "*_int4.safetensors" exclude drops it too
huggingface-cli download locraftapp/vidu-s3-avatar-mini-int4 --local-dir models/avatar-mini-int4 \
  --exclude "*backbone_int4.safetensors" "*refiner_int8.safetensors"
# The engine checks at start that those two files exist (it never reads them), so leave empty placeholders
touch models/avatar-mini-int4/diffusion_models/vidu_s3_avatar_mini_backbone_int4.safetensors \
      models/avatar-mini-int4/diffusion_models/vidu_s3_avatar_refiner_int8.safetensors
```

If it is slow, take the file list and download with `aria2c -x 16 -s 16 -j 4`.

### 3. Run the CLI demo

One portrait plus one audio file starts a session; the picture streamed back is saved as `out/live.mp4`. The worker and the demo server can run on the same GPU box.

```bash
git clone https://github.com/AgentsDanceAI/gpu-avatar-live.git && cd gpu-avatar-live
pip install -r requirements.txt
apt-get install -y fonts-wqy-microhei        # CJK font for the on-screen badge

# Terminal 1: demo server
python demo_server.py --secret s3cret --image portrait.png --audio speech.wav
# optional: --rtmp "rtmp://ingest-url"    also push to a live platform
#           --prompt "2D anime style …"   describe the art style for anime avatars (default: photoreal streamer)

# Terminal 2: worker
AVATAR_SERVER_URL=ws://127.0.0.1:8765 AVATAR_SECRET=s3cret \
LOCAVATAR_BIN=../locavatar/build-sm120/bin/vidu_generate \
LOCAVATAR_MODELS=../locavatar/models/avatar-mini-int4 \
python worker.py
```

When it finishes, `out/live.mp4` is what the worker streamed back: 24 fps with audio.

### 4. Start the web studio

```bash
# Studio: any machine the GPU box can reach
STUDIO_TOKEN=web-login-password AVATAR_SECRET=shared-secret REALTIME_API_KEY=dashscope-or-openai-key \
python studio/studio.py                       # listens on 0.0.0.0:8080 by default

# GPU box: point the worker at the studio
AVATAR_SERVER_URL=wss://studio.example.com/worker AVATAR_SECRET=same-as-above \
LOCAVATAR_BIN=… LOCAVATAR_MODELS=… python worker.py
```

Open the studio, log in, upload a portrait and press "开播" (Go live). The GPU box needs about 13 s to start the engine, then the avatar greets the room.

Cloud options include [SenseTime Realita](#sensetime-realita-cloud) and [Vidu](#️-vidu-cloud-renderer). This example uses Vidu.

```bash
STUDIO_TOKEN=web-login-password REALTIME_API_KEY=dashscope-key VIDU_API_KEY=vidu-open-platform-key \
STUDIO_MAX_SECONDS=30 python studio/studio.py        # 30 s trial; drop it for real streams
```

> `STUDIO_TOKEN` and `REALTIME_API_KEY` are required, plus at least one of `AVATAR_SECRET` (own GPU) or `VIDU_API_KEY` (Vidu cloud) or the Realita key pair. Otherwise the studio refuses to start. On the public internet, put it behind an HTTPS reverse proxy (Caddy / Nginx) and have the worker connect with `wss://`.

### 5. Switch to SenseNova-Realita (H3)

H3 lives in the same locavatar repo; turn it on at build time (no LibTorch needed). The weights are a separate download of about 37 GiB.

```bash
cd locavatar
cmake -S . -B build-sm120a-h3 -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_COMPILER=/usr/local/cuda-12.8/bin/nvcc -DCUDAToolkit_ROOT=/usr/local/cuda-12.8 \
  -DCMAKE_CUDA_ARCHITECTURES=120a \
  -DLOCAVATAR_BUILD_VIDU_S3=OFF -DLOCAVATAR_BUILD_H3=ON -DLOCAVATAR_BUILD_TESTS=OFF
cmake --build build-sm120a-h3 --target h3_stream_daemon h3_generate h3_decode -j $(nproc)

# h3_live_worker.py needs torch (NanoVSR upscaling) and tokenizers 0.22.2 (1.0 changed the API: 'token_to_id' errors)
pip install "tokenizers==0.22.2"

# Weights: skip the 25 GiB legacy INT8 text encoder; only the files an RTX PRO 6000 / 5090 uses, about 37 GiB
huggingface-cli download locraftapp/h3-realtime --local-dir models/h3-realtime \
  --include "LICENSE" "README.md" "tokenizer/*" "upscale_models/*" "vae/*" \
  "diffusion_models/minimax_h3_sensenova_realita_v1_pruned_svdquant_nvfp4.safetensors" \
  "text_encoders/qwen3vl_32b_minimax_h3_nvfp4_convrot.safetensors"
```

Then point the worker at H3. The studio and the demo server need no changes:

```bash
AVATAR_SERVER_URL=… AVATAR_SECRET=… \
LOCAVATAR_ENGINE=h3 \
LOCAVATAR_SRC=../locavatar \
LOCAVATAR_BIN=../locavatar/build-sm120a-h3/bin/h3_stream_daemon \
LOCAVATAR_MODELS=../locavatar/models/h3-realtime \
H3_VAE=fast8 \
python worker.py
```

- Base width and height must both be **multiples of 32** (384×576 and 480×640 work; 480×720 does not).
- `H3_VAE=sol24` is sharper and 4–7% slower; `fast8` is the fastest.
- H3 always uses SenseNova-Realita's official structured prompt; the `prompt` sent at start is ignored. Change actions from the studio instead (see below).
- Actions need a one-line change to locavatar's `h3_live_worker.py` (accept a per-request motion prompt). The worker makes a patched copy on the GPU box at session start and leaves the original alone; if upstream changes that line, it falls back to the original without actions.
- Going live takes longer: H3's first render warms up for about 20 s; on an RTX PRO 6000 we measured 18–26 s from start to first words (S3: about 13 s) and about 4.5 s from first audio to lips moving (S3: about 2.75 s).

Stuck? See the [FAQ](#-faq).

### 6. Compare S3 and H3 on one GPU

Keep the default S3 configuration. Install the H3 binary, dependencies and weights from step 5. Add these variables to the worker environment and restart it.

```bash
export LOCAVATAR_SRC=/path/to/locavatar
export LOCAVATAR_H3_BIN="$LOCAVATAR_SRC/build-sm120a-h3/bin/h3_stream_daemon"
export LOCAVATAR_H3_MODELS="$LOCAVATAR_SRC/models/h3-realtime"
```

Choose the GPU renderer and model before starting. Stop the session before switching models. The studio keeps the selected portrait. With H3 as the default, use `LOCAVATAR_S3_BIN` and `LOCAVATAR_S3_MODELS` for the second engine. If needed, set `AVATAR_SECONDARY_URL` to a second trusted studio using the same shared secret. Only one session can own the GPU at a time.

## 🎛️ Web studio

The studio previews the selected portrait before streaming. During a GPU session, optional background and music controls appear beside the stream. Supply your own assets in `models/scenes/` on the worker, with optional JPG thumbnails in `studio/static/`. See the [scene setup](README.md#固定背景与换景自建显卡) for model and media formats. Background music ducks under speech and pauses during songs. Put authorized recordings in `SONGS_DIR` on the studio host to enable the song picker and Mandarin voice commands. Saying “停止” or “切歌” stops the song and leaves the stream running.


`studio/` is a single-file Python server plus two static pages. It covers everything a stream needs:

- **Renderer**. Choose your own GPU, SenseTime Realita cloud or Vidu cloud. For local SenseNova-Realita, choose your GPU first, then select the model.
- **Go live**: upload a portrait, set a name and persona, pick a voice, optionally paste the platform's RTMP URL (leave it empty to watch only in the browser), and start. Each session runs at most 4 hours.
- **LLM**: any OpenAI Realtime-protocol voice model, producing 24 kHz speech directly, so no separate TTS is needed. Defaults to Alibaba DashScope Qwen-Omni-Realtime; for OpenAI set `REALTIME_URL` and `REALTIME_OPENAI=1`.
- **Chat and gifts**: chat is batched for 1 s, and the avatar answers up to the 4 latest messages; gifts are thanked immediately; with `SONGS_DIR` set, "点歌 <title>" plays the matching song (without songs she never mentions requests); after 30 s of silence the avatar starts small talk.
- **Talk over the mic**: "开麦跟她说话" streams the browser microphone straight to the model. A 0.5 s pause ends your turn and she answers right away; speaking while she talks interrupts her. Measured with Vidu cloud: 0.74 s from the end of your speech to her first audio. Use headphones so she does not hear herself.
- **Say this**: type a line and the avatar reads it out verbatim.
- **Actions**: Vidu cloud performs a text-described gesture (about 4 s later), also triggered automatically when chat or your speech asks for one (raise the right hand, wave, heart, nod…); on your own GPU with S3 after a small locavatar change (`--live-worker` encodes a few extra action prompts at start and picks one per request by an `action` index; the worker uses it when the binary knows `LOCAVATAR_LIVE_ACTIONS`, otherwise there are no actions). Measured: big arm movements (raise a hand, big heart, heart by the cheek, thumbs-up, blown kiss, salute) come through; small gestures in front of the chest only work when described as larger movements. With H3 (experimental, gestures were not clearly visible in our test frames): wave, heart, thank, nod, laugh, surprise, think, thumbs-up, or your own sentence (English works best). While she talks, the action applies to the next sentence; otherwise she performs it in a clip of about 3 s and returns to idle. She waves when greeting and makes a heart when thanking gifts.
- **Live view**. The GPU worker can stream and preview simultaneously. Vidu uses a managed RTC room. Realita cloud supports one output per session. Monitor direct streams at the destination.
- **Douyin chat reader**: on the streaming computer, install Tampermonkey in Chrome and then `studio/gongping_reader.user.js` (the studio page links to it). Open your Douyin live-room page, choose "填上报地址" (set ingest URL) in the script menu and paste the URL the studio shows. The script only reads chat already rendered on the page: no Douyin API calls, no traffic capture, no login.

> **Douyin rules**: virtual-human streams must be driven by a real person in real time and labelled as AI-generated. Turn on "内容由 AI 生成" (AI-generated content) on Douyin when you go live. The studio adds no rules of its own to the persona: put anything you need (such as saying it is an AI streamer when asked) into the persona text.

## SenseTime Realita cloud

The [SenseTime Realita cloud API](https://www.sensetime.com/cn/products/realita) only needs the studio. Skip CUDA, model downloads and `worker.py`. For local inference, see [SenseNova-Realita on a single GPU](#5-switch-to-sensenova-realita-h3).

Use Python 3.10 or newer and run these commands in Bash. Enter a new studio password, the realtime speech API key, then the SenseTime AK and SK. Input is hidden. With the repo and Python environment ready, start at `for key`.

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

Open [http://127.0.0.1:8080](http://127.0.0.1:8080) and sign in with the password you chose. This example caps sessions at 30 seconds. Previews consume quota too.

1. Select **商汤 Realita 云端** under **出画方式**. Upload an authorized portrait. SenseTime receives the image, appearance and motion prompts and 24 kHz mono host audio. Keep keys on the server and signed URLs out of logs.
2. **Preview**. Leave the push URL blank and click 开播. The browser subscribes via Agora Web SDK 4.24.0. Interrupt the host with your mic or try the heart gesture.
3. **Direct streaming**. Stop the preview, enter an RTMP or RTMPS URL and start again. SenseTime pushes directly to that destination. Monitor audio and video there.
4. **Stop**. Click 停播 before closing the tab. Without the 30-second override, the initial selection defaults to one minute and sessions are capped at 15 minutes. A failure never switches to another paid provider automatically.

Run `python -m unittest test_realita` to test the protocol offline without an account.

## ☁️ Vidu cloud renderer

No GPU, or just want to try it first? The studio can render with Vidu's open-platform real-time avatar component instead. The LLM, chat and gift logic stay in your own studio; Vidu only turns the speech into a talking avatar and pushes it from a platform-managed room straight to your RTMP URL.

1. Create an API key on the [Vidu open platform](https://platform.vidu.cn) and set it as `VIDU_API_KEY`;
2. In the studio, choose "Vidu 云端" (Vidu cloud) under "出画方式" (renderer); everything else works the same;
3. Once live, the page joins the managed room with Alibaba Cloud's RTC web SDK, receive-only.

| What | API |
|---|---|
| Start a session | `POST /live/s_avatar/component`: `model` (default `vidu-s3`) · `resolution` (default `720p`) · `image_uri` (portrait as data URI) · `persona` · `managed_rtc: {provider: artc}` · `rtmp_urls` |
| Send speech | `WSS /live/v1/external-lives/{id}/stream`: send `conn_init` (type=1); after a successful ack (type=2), send 24 kHz mono 16-bit PCM as binary frames, 100 ms each |
| Her words | type=10, used by the platform to pick gestures |
| Hang up | we send type=5; type=6 means the platform hung up |

**Billed per second, and hanging up is on you.** The component is billed per second (1 credit/s), and there is no HTTP hang-up endpoint: the only way to end a session is a hang-up message on its WebSocket. The studio therefore:

- hangs up on stop, on the time limit and on process exit (Ctrl-C);
- opens a second connection just to hang up if the session was created but its WebSocket would not connect;
- counts the time limit from session creation; set `STUDIO_MAX_SECONDS=30` while trying it out;
- if the process is killed outright, the platform ends the session on its own once the WebSocket drops.

## ⚙️ Configuration

### worker.py (GPU box)

| Env var | Default | Description |
|---|---|---|
| `AVATAR_SERVER_URL` | required | Server WebSocket URL, e.g. `wss://your.domain/worker` |
| `AVATAR_SECRET` | required | Shared secret, same as on the server |
| `LOCAVATAR_ENGINE` | `s3` | Which model renders: `s3` = Vidu S3 Avatar Mini; `h3` = SenseNova-Realita (MiniMax H3) |
| `LOCAVATAR_BIN` | S3: `locavatar/build-sm120/bin/vidu_generate`<br>H3: `locavatar/build-sm120a-h3/bin/h3_stream_daemon` | The engine binary |
| `LOCAVATAR_MODELS` | S3: `models/avatar-mini-int4`<br>H3: `models/h3-realtime` | Weights directory |
| `LOCAVATAR_SRC` | `locavatar` | H3 only: the locavatar source tree, for `h3_live_worker.py` |
| `H3_VAE` | `fast8` | H3 only: `fast8` (fastest) / `sol24` (sharper) / `full` |
| `LOCAVATAR_PYTHON` | the worker's Python | H3 only: Python that runs `h3_live_worker.py`; needs torch and `tokenizers==0.22.2` |
| `GPU_WORK` | system temp dir | Work directory; each session gets its own subdirectory |
| `PUSH_KBPS` / `PREVIEW_KBPS` | from frame size | Video bitrate (kbps) for the RTMP push / web preview. Unset: 3000 / 2000 at 768×1152, scaled by pixel count, capped at 8000 / 5000 |

### studio/studio.py (web studio)

| Env var | Default | Description |
|---|---|---|
| `STUDIO_TOKEN` | required | Web login password |
| `REALTIME_API_KEY` | required | DashScope or OpenAI key |
| `AVATAR_SECRET` | one of three | Own GPU: secret shared with the GPU box |
| `VIDU_API_KEY` | one of three | Vidu cloud: Vidu open-platform API key |
| `REALITA_AK` + `REALITA_SK` | one of three | Realita cloud key pair |
| `VIDU_API_KEYS` | empty | Several Vidu accounts: `name=key,name=key`. Each start checks every account's credit packages and uses the one whose credits expire first among those with at least `VIDU_MIN_CREDITS` (default 45, Vidu's own minimum), so expiring credits get spent first; the session is capped at that account's balance (1 credit/s) and the next start moves on to the next account |
| `VIDU_API_URL` | `https://api.vidu.cn` | Vidu API base (China site) |
| `VIDU_MODEL` / `VIDU_RESOLUTION` | `vidu-s3` / `720p` | Model and resolution for Vidu cloud |
| `STUDIO_MAX_SECONDS` | empty | Hard cap per session in seconds, overriding the minutes on the page; for Vidu cloud it counts from session creation |
| `STUDIO_SIZE` / `STUDIO_UPSCALE` | `384x576` / `2` | Base size for your own GPU (both sides multiples of 32) and upscale factor |
| `REALTIME_URL` | DashScope `qwen3.8-omni-flash-realtime` | Any OpenAI Realtime-protocol endpoint |
| `REALTIME_OPENAI` | empty | Set to `1` to send the `OpenAI-Beta` header OpenAI requires |
| `SONGS_DIR` | empty | Songs for requests (wav / mp3 / m4a / flac / ogg); the file name is the song title |
| `PRESETS_DIR` | empty | Preset avatars: a folder with `presets.json` and the portraits; one click on the page fills in the image, name, persona, style prompt and voice. Format: `{"default": "a", "people": [{"id": "a", "name": "Rain", "image": "a.jpg", "voice": "Serena", "who": "persona", "prompt": "style, optional"}], "voices": [{"id": "Serena", "name": "dropdown label"}]}`; `voices` is optional; edits apply without a restart |
| `HOST` / `PORT` | `0.0.0.0` / `8080` | Listen address |

### demo_server.py (CLI demo)

| Flag | Default | Description |
|---|---|---|
| `--secret` | required | Same as the worker's `AVATAR_SECRET` |
| `--image` | required | Portrait, vertical, ideally 2:3 |
| `--audio` | required | What the avatar says; any format, converted to 24 kHz mono |
| `--rtmp` | empty | RTMP push URL |
| `--size W H` | `384 576` | Engine base resolution, multiples of 32 |
| `--upscale` | `2` | 1 or 2 |
| `--prompt` | empty | Appearance description. Anime avatars need the art style spelled out; empty means the engine's default photoreal streamer look |
| `--listen` / `--out` | `0.0.0.0:8765` / `out` | Listen address / output directory |

## 🏗️ Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/AgentsDanceAI/gpu-avatar-live/main/docs/architecture-en-dark.svg">
  <img alt="Architecture: the studio page and the Douyin live-room page talk to studio.py; studio.py exchanges text and speech with the LLM and sends PCM to worker.py on the GPU box; worker.py drives a locavatar engine (Vidu S3 or SenseNova-Realita H3), pushes RTMP to the platform and streams fragmented MP4 back" src="https://raw.githubusercontent.com/AgentsDanceAI/gpu-avatar-live/main/docs/architecture-en-light.svg">
</picture>

- **worker.py** speaks one small protocol (below): it takes a portrait and PCM, and returns fragmented MP4, previews and stats. It does not care who produced the speech.
- **studio.py** is one way to use that protocol: the LLM decides what to say; the studio feeds the audio to the GPU box and relays the picture to the browser. To plug in your own backend, follow `demo_server.py` (about 130 lines).
- **Realita cloud** sends audio and gestures over WebSocket via [studio/realita.py](studio/realita.py). The studio selects `managed_webrtc` for preview or `rtmps_urls` for direct streaming.
- **Vidu cloud** follows the same speech-in, picture-out idea: the studio hands the same 24k PCM to Vidu's component, which renders and pushes.
- **LLM keys stay on the studio.** The GPU box only holds the shared secret, so no other key ever lands on a rented machine.

## 📡 Protocol

The worker opens the WebSocket to the server. It authenticates with the header `X-GPU-Ticket: <expiry-seconds>.<first 32 hex chars of HMAC-SHA256(secret, expiry-seconds)>`, valid for 5 minutes. Text frames are JSON.

**Server → worker**

| Message `type` | Fields | Description |
|---|---|---|
| `start` | `session` · `image` · `size` · `upscale` · `rtmp` · `prompt` · `overlay` · `max_s` | Start a session. `image` is a base64 JPG / PNG, `size` is `[w, h]`, `rtmp` is a list of push URLs |
| binary frame | — | 24 kHz mono 16-bit PCM: what the avatar says |
| `flush` | — | End of sentence: render the buffered audio now. With streaming TTS or LLMs, send it on events like `response.done` |
| `interrupt` | — | Interrupt and drop everything not yet played |
| `motion` | `text` · `seconds` · `next` | Change the action; only when `ready` reported `motion` (H3). `text` is one English sentence; while talking it applies to the next segment, otherwise a silent clip of `seconds` (1.5–6, default 3) is rendered; `next` = attach to the upcoming sentence only, no separate clip |
| `stop` | `session` | Stop the session |

**Worker → server**

| Message `type` | Fields | Description |
|---|---|---|
| `hello` | `name` · `engine` · `v` | Sent on connect; `name` is "GPU name · model", `engine` is `s3` or `h3` |
| `ready` | `session` · `width` · `height` · `pushing` · `motion` | Engine and idle loop ready; start talking. `motion` tells whether actions are supported |
| `stat` | `session` · `queued_s` · `speaking` · `rtmp_errors` · `dropped` · `live_dropped` · `holds` | Every 2 s. `holds` is the cumulative number of held frames, i.e. stutter |
| `ended` | `session` · `why` | Session over (stopped / error / time limit) |
| binary `0x02` | — | Followed by the fragmented-MP4 init segment (H.264 High@4.0 + AAC) |
| binary `0x01` | — | Followed by one fragment, 0.5 s each, always starting on a keyframe |
| binary `0xFF` | — | Followed by a preview JPEG, 4 per second |

Browsers play it with `MediaSource` using codecs `avc1.640028,mp4a.40.2`. A newly opened page receives the init segment and then the latest fragment, and joins the live stream from there.

## 🔬 Design notes

<details>
<summary><b>How speech is cut so the avatar does not stutter</b></summary>

The engine takes one 1–12 s audio file at a time (0.5 s steps), so it cannot render while audio is still arriving. S3 runs the backbone over the whole clip before producing frames window by window, so longer clips start later; H3 streams 17-frame chunks with a steady first frame of about 1.5 s, but only renders 1.15× faster than real time. The worker estimates "time to first window" and "render speed" per engine and cuts accordingly.

- On `flush`, or after 1.2 s without new audio, the sentence is complete: it goes to the engine in one piece, with silence padded only at its end.
- When a cut inside a sentence is unavoidable (8 s buffered, the screen about to run dry, or 2.5 s of waiting on an empty screen), it lands on the quietest point among 0.5 s boundaries, with no padding. Padding there would sound like a pause mid-sentence.
- Remaining runway = queued + rendering − time still needed to render. If that is not enough for the next clip's first window, whatever is buffered gets rendered now so the picture never freezes.

</details>

<details>
<summary><b>Idle loop and seams</b></summary>

At session start, two seeds each render a quiet 3 s clip; their ends are crossfaded into one loop. Talking ↔ idle and clip ↔ clip transitions use a 5-frame crossfade. A single 24 fps timeline feeds both the RTMP push and the web stream, so both get identical frames.

</details>

<details>
<summary><b>Why the GPU box dials out</b></summary>

Rented GPU boxes usually sit behind NAT, and opening inbound ports costs money or needs identity verification. Having the GPU box connect to the server needs no inbound port at all, and the worker reconnects after a reboot. The server checks an HMAC ticket that expires in 5 minutes, so replaying a captured ticket does not work for long.

</details>

<details>
<summary><b>Why switching sessions never hangs</b></summary>

The engine runs in its own process group and is stopped as a group, waiting at most 5 s. Every teardown step has a timeout; each outgoing message gets at most 10 s before the worker drops the connection and reconnects. Start and stop run as separate tasks so they never block receiving; switching avatars stops the old session before starting the new one. Each session uses its own work directory.

</details>

## ❓ FAQ

- **S3 or H3?** For resolution and headroom, S3 (about 49 fps at 768×1152; 960×1600 is fast enough but only 1.1–1.3× real time, so headroom is small). For a face closer to the source photo, H3 (engine first frame about 1 s sooner than S3, but live it buffers speech first and measured about 4.5 s to lips, slower than S3; 35 fps at 768×1152, keep output at or below 960×1280). Neither license covers the US, UK, EU or South Korea.
- **Build fails with `cvt.rn.satfinite.e2m1x2 not supported on sm_120`**: set `CMAKE_CUDA_ARCHITECTURES` to `120a`, not `120`.
- **H3 build fails with `CMake 3.25 or higher is required`**: the system cmake is too old; `pip install cmake ninja` and use that one.
- **H3 fails with `'Tokenizer' object has no attribute 'token_to_id'`**: `pip install "tokenizers==0.22.2"`; 1.0 changed the API.
- **H3 fails with `avatar size must be divisible by 32`**: make the base width and height multiples of 32.
- **Build fails with `lock file version 4 requires -Znext-lockfile-bump`**: cargo is too old. Install a newer one with rustup as above, then `source ~/.cargo/env`.
- **The worker cannot connect and the server returns 403**: check that `AVATAR_SECRET` matches on both sides, then check the clocks. Tickets fail when the two machines are more than 5 minutes apart; sync with `chrony` or `ntpdate`.
- **CJK text in the badge shows as boxes**: install a CJK font, `apt-get install -y fonts-wqy-microhei`.
- **The web page shows a few stills per second instead of video**: the browser lacks MediaSource (e.g. older iOS Safari) and fell back to previews. Use desktop Chrome or Edge.
- **An anime avatar comes out photoreal**: the engine defaults to a photoreal streamer look. Describe the art style in `--prompt` (the studio's appearance field), e.g. `2D cel-shaded anime style`.
- **RTMP push fails**: `rtmp_errors` in `stat` keeps climbing. The push URL is usually wrong or expired; copy a fresh one from the platform.
- **Vidu cloud says the session request timed out**: the platform occasionally stalls while creating a session. No session ID was returned and nothing is rendering yet; try again a bit later.

## 🛡️ Security

- The studio refuses to start without `STUDIO_TOKEN`, or without at least one of `AVATAR_SECRET` / `VIDU_API_KEY` / the Realita key pair. Use long random values and keep them out of git.
- On the public internet, put the studio behind an HTTPS reverse proxy and have the worker use `wss://`.
- An RTMP push URL is the key to your live room: do not share screenshots of it or log it.
- Only `AVATAR_SECRET` lives on the GPU box; LLM, SenseTime and Vidu keys stay on the studio, and the page only receives a one-off token for watching the room.
- The chat-reader userscript only reads what the page already shows. It makes no Douyin API calls and never touches the account.

## ⚖️ Licenses & compliance

- **Code in this repo**: [MIT](LICENSE).
- **locavatar engine and model weights**: not covered by MIT; each has its own license. Key points (the original texts prevail):
- **Vidu S3 Community License**:
  - the United States, the United Kingdom, the European Union and South Korea are **excluded**;
  - commercial use must prominently display "**Vidu S3**" in the UI; this project's pushed picture carries "AI 生成 · Powered by Vidu S3" by default;
  - organisations with more than US$1M in annual revenue must obtain a separate license first.
- **MiniMax H3 license** (used by the SenseNova-Realita weights):
  - the European Union, the United Kingdom, South Korea and the United States are likewise **excluded**;
  - products must state "Powered by MiniMax H3" and prominently display "**MiniMax H3**" in the UI; with H3 the badge defaults to "AI 生成 · Powered by MiniMax H3";
  - above US$20M in annual revenue you need prior written authorization from MiniMax;
  - generated content published to the public must be clearly disclosed as machine-generated.
- **Platform rules**: label virtual-human streams as AI-generated and keep a real person driving them in real time, as your platform requires.

This project is not affiliated with or endorsed by Vidu / ShengShu Technology, SenseTime or MiniMax.

## 💬 Community

### WeChat group

Scan with WeChat to join the Chinese-language group for discussions about GPUs, model deployment, lip sync and streaming latency.

<img src="img/wechat-group.png" width="220" alt="Scan with WeChat to join the gpu-avatar-live group">

### Other ways to get in touch

- Bugs and problems: open an [Issue](https://github.com/AgentsDanceAI/gpu-avatar-live/issues)
- Ideas, setups and show-and-tell: [Discussions](https://github.com/AgentsDanceAI/gpu-avatar-live/discussions)
- For business inquiries, add `ldg859` on WeChat and mention GitHub.
- Updates: X [@AgentsDanceAI](https://x.com/AgentsDanceAI)

## 🤝 Contributing

Issues and PRs are welcome. Protocol changes must update `worker.py`, `demo_server.py` and `studio/studio.py` together. For changes to rendering or segmentation, include measurements in the PR: the GPU, fps, and `holds` from `stat`.

## 🙏 Acknowledgements

- [locavatar](https://github.com/locraftapp/locavatar): the single-GPU C++/CUDA implementations of Vidu S3 Avatar Mini and SenseNova-Realita H3 that power this project.
- Vidu S3 Avatar Mini: the open digital-human weights.
- [SenseNova-Realita](https://github.com/OpenSenseNova/SenseNova-Realita): a real-time digital-human model built on [MiniMax H3](https://huggingface.co/MiniMaxAI/MiniMax-H3).
- [PyAV](https://github.com/PyAV-Org/PyAV), [aiohttp](https://github.com/aio-libs/aiohttp), [websockets](https://github.com/python-websockets/websockets).

## ⭐ Star History

<a href="https://star-history.com/#AgentsDanceAI/gpu-avatar-live&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=AgentsDanceAI/gpu-avatar-live&type=Date&theme=dark" />
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=AgentsDanceAI/gpu-avatar-live&type=Date" />
    <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=AgentsDanceAI/gpu-avatar-live&type=Date" width="600" />
  </picture>
</a>

If this project helps you, a ⭐ Star is appreciated.
