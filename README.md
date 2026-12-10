# 🎞️ FCPXML → DaVinci Resolve Native OTIO

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](./LICENSE)
![Platform](https://img.shields.io/badge/macOS-13.0%2B%20Universal-black)
![Python](https://img.shields.io/badge/Python-3.9%2B%20(Stdlib)-yellow)
[![GitHub Pages](https://img.shields.io/badge/Web%20App-GitHub%20Pages-22c55e)](https://yinguanzhi88-cmd.github.io/fcpxml-to-resolve-otio/)
[![Hugging Face Space](https://img.shields.io/badge/%F0%9F%A4%97%20Try%20Online-Hugging%20Face%20Space-blue)](https://huggingface.co/spaces/hcmyh/fcpxml-to-resolve-otio)
[![Support on Ko-fi](https://img.shields.io/badge/Support%20on-Ko--fi-FF5E5B?logo=ko-fi&logoColor=white)](https://ko-fi.com/skymusiclee)

> **"If I see ONE MORE speed-ramped multicam packed into a Compound Clip in DaVinci Resolve, I'm going back to painting on cave walls."**
>
> — *Every DI Colorist & Conform Artist, 3:00 AM, staring at Episode 24 of 30.*

[English Story & Docs](#-why-this-exists-blood-sweat-and-1-frame-tears) · [中文血泪自述](#中文血泪史为什么会有这个工具) · [GitHub Pages Web App (国内可用/直连网页版)](https://yinguanzhi88-cmd.github.io/fcpxml-to-resolve-otio/) · [Hugging Face Mirror](https://huggingface.co/spaces/hcmyh/fcpxml-to-resolve-otio)

---

## 😭 Why This Exists (Blood, Sweat, and 1-Frame Tears)

If you grade or conform **Final Cut Pro** edits inside **DaVinci Resolve** (especially **Remote Grading**), you probably know this exact emotional rollercoaster:

1. **Stage 1 — Denial**: The editor sends a shiny `.fcpxmld`. You import it into Resolve.
2. **Stage 2 — Despair**: Every `<mc-clip>` multicam and `<timeMap>` speed ramp gets locked inside a Resolve **Compound Clip (`Stack.1`)**. Your Remote Grading links scream, Timeline clips refuse to expose source reels directly, and opening 400 compound clips one by one feels like a slow-motion hostage situation.
3. **Stage 3 — Madness**: You try XML / XMEML / generic converters. At first glance it looks fine… until the editor messages: *"Hey, why is shot #19 fine, shot #21 one frame early, that 50fps shot one frame fast, 29.97 one frame off, and where did the Optical Flow Smooth Cut and first-shot Fade-In corner handle go?!"*
4. **Stage 4 — Enlightenment**: We spent **days** diffing Resolve's internal OTIO exports frame-by-frame against FCPXML fractions, hunting down `25/12800s` sub-tick jitter, reverse-engineering Apple/Resolve's parametric `smooth2` Cubic Bezier (`P0=A, P1=P, P2=P, P3=B`), cracking Resolve `TimeEffect.1` seconds coordinates, mapping Apple Optical Flow / ML `optical-flow-frc` to Resolve Speed Warp, and restoring native `Video Faders` fade handles.

**Result?** Drag, drop, import `.otio` into DaVinci Resolve, grab a coffee, and go home before sunrise. Zero compound clips. Zero 1-frame surprises.

---

## ✨ What It Actually Does

- **Zero Compound Clips (`0` `Stack.1`)**:
  - Flattens `<mc-clip>` multicam clips straight to the active video angle with shifted timecodes, keyframes, and source `Reel Number`.
  - Unwraps `<clip><video>` / `<sync-clip>` / `<ref-clip>` containers into clean Resolve `Clip.2` items — ready for **Remote Grading** out of the box.
- **Frame-Accurate Speed, Ramps & Reverse**:
  - Constant speeds use `LinearTimeWarp.1` only when landing cleanly on both native & timeline grids; off-grid speeds, `0%` freeze frames, and `< 0%` reverse speeds emit exact seconds-based `TimeEffect.1` curves.
  - Multi-segment `<timept interp="smooth2">` ramps are evaluated via exact parametric Cubic Bezier `(P0=A, P1=P, P2=P, P3=B)` with strict sub-tick jitter compensation (`25/12800s`).
- **Optical Flow & FCP Machine Learning Retime Mapping**:
  - Maps FCPXML `frameSampling` (`nearest-neighbor`, `frame-blending`, `optical-flow-classic`, `optical-flow`, and Final Cut Pro ML `optical-flow-frc`) directly to Resolve `Retime and Scaling` (`RETIME_NEAREST`, `RETIME_FRAME_BLEND`, `RETIME_OPTICAL_FLOW` + `MOTION_EST_ENHANCED_BETTER` / `MOTION_EST_SPEED_WARP_BETTER`).
- **Native Visual Effects, Fades & Smooth Cut**:
  - Transforms (`scale`, `position`, `rotation` + keyframes), Fades (`Video Faders` `Type: 36` timeline corner handles + `Composite` opacity), Solid Color generators (`GeneratorReference.1`), Cross Dissolves, and **FCP Flow / `HEFlowTransition` → Resolve Smooth Cut** (`Morph Dissolve`, `Type: 39`, including nested `<video>` storylines).
- **Subtitles / Titles & Audio Switches (Video Positions 100% Untouched)**:
  - Toggle `<title>` conversion to Resolve `Rich Text` (`GeneratorReference.1`) on matching lanes.
  - Toggle audio track removal (`--strip-audio` default for clean DI grading vs `--keep-audio`), guaranteed never to shift a single video clip.
- **Mixed Frame Rates & Drop-Frame Support**:
  - Handles `23.976`, `24`, `25`, `29.97`, `50`, `59.94`, `60` timelines & mixed-fps clips, SMPTE Drop-Frame (`;`) timecode calculation, and optional `ffprobe` header calibration via `--media-root`.

---

## 中文血泪史：为什么会有这个工具？

每一个接过 **Final Cut Pro 剪辑 → 达芬奇（DaVinci Resolve）套底 / 远程调色** 的 DI 和调色师，大概都经历过下面这几个凌晨三点的崩溃瞬间：

- **第一阶段·窒息**：FCPXML 直接拖进达芬奇——好家伙，所有多机位、所有变速镜头全被塞进了**复合片段（Compound Clip）**里！远程调色直接抓瞎，卷号套底隔着一层壳，难道我要把全剧 30 集几百个镜头一个个右键「在时间线上分解」吗？！
- **第二阶段·破防**：好不容易用别的法子把复合片段拆了，刚松一口气，剪辑师发来微信：**「第 19 个镜头对了，第 21 个镜头开头早 1 帧！」「50 帧的快了 1 帧！」「这个变速拐点对不上！」「1 分 17 秒两个叠化怎么没了！」「第一个镜头的淡入呢？」「怎么平滑剪接（光流转场）丢了 3 个？！」**
- **第三阶段·头发掉光**：为了不再肉眼一帧帧对完 30 集短剧才敢交片，我们硬生生把达芬奇内部 `.otio` 的秒级时间曲线、苹果 `smooth2` 三次贝塞尔拐点公式、12800 tick 微秒抖动、`Video Faders` 淡入角标、`Smooth Cut` 与 `Optical Flow / 机器学习流畅慢动作` 全部逐帧实机扒了出来……

终于熬出了这个开源小工具。**从今以后，拖进去、点转换、导入 `.otio`、下班睡觉。**

### 核心能力一览
- **0 复合片段**：自动扁平化多机位（`<mc-clip>`）并解包复合/同步容器，保留 `Reel Number`，直接开**远程调色**。
- **逐帧锁死变速与混帧率**：支持恒速、多段 `smooth2` 曲线变速、定格、倒放，以及 `23.976 / 24 / 25 / 29.97 / 50 / 59.94 / 60` 混剪帧率与丢帧时间码（`;`）。
- **FCP 光流 / 机器学习变速直通达芬奇**：精准映射 `optical-flow-classic` / `optical-flow` / `optical-flow-frc`（机器学习流畅慢动作）到达芬奇光流与 `Speed Warp`。
- **转场、角标与字幕音频开关**：`光流` 转场直转 `Smooth Cut`（含次级 `<spine>` 内转场）；淡入淡出保留时间线原生白色角标（`Video Faders`）；界面支持自由勾选 **「包含字幕/标题 (Rich Text)」** 与 **「删除音频轨道」**，并严格保证视频轨位置一帧不动。

---

## 🚀 Usage (使用方式)

### 1. macOS Desktop App (`FCPXML2OTIO.app`)
1. Download `FCPXML2OTIO-macOS-Universal.zip` from [Releases](../../releases) (supports both **Apple Silicon M-series** & **Intel** Macs), or build from source.
   > **macOS Gatekeeper Note (首次打开提示修复)**：由于是纯个人免费开源项目，未购买每年 \$99 的 Apple 付费开发者公证签名，首次从网上下载解压后如果 macOS 提示“无法验证开发者/已损坏”，在终端执行一行解除隔离属性即可放心打开：
   > ```bash
   > xattr -cr /Applications/FCPXML2OTIO.app
   > ```
2. Drag and drop `.fcpxmld` bundles or `.fcpxml` files into the window (batch multi-file drop supported).
3. *(Optional)* Drop your original camera media folder into Box 2 to relink paths locally and verify true fps / timecode via `ffprobe`.
4. In DaVinci Resolve: **File → Import → Timeline...** and select the generated `*_扁平化.otio`.

### 2. Command Line (`Resources/fcpxml_to_otio.py`)
Pure Python 3.9+ standard library (`ffprobe` optional):

```bash
python3 Resources/fcpxml_to_otio.py \
  "/path/to/Timeline.fcpxmld" \
  "/path/to/Timeline_扁平化.otio" \
  --include-titles \
  --strip-audio
```

Flags:
- `--media-root "/path/to/CameraOriginals"` — Relink local originals & calibrate fps/TC via `ffprobe`.
- `--include-titles` / `--no-titles` — Convert `<title>` items to Resolve `Rich Text` (default: `--include-titles`).
- `--strip-audio` / `--keep-audio` — Video-only vs keep Audio tracks (default: `--strip-audio`).
- `--json-report` — Print structured JSON conversion report.

### 3. Build macOS Universal App from Source
Requires Xcode / Swift toolchain on macOS 13+:
```bash
chmod +x build.sh
bash build.sh
```
Outputs Universal Binary (`arm64` + `x86_64`) at `dist/FCPXML2OTIO.app`.

---

## ☕ Support This Poor Colorist's Hairline (打赏回血)

This tool is **100% free and open-source** under **GNU GPL v3.0**.

如果它帮你救回了一条快炸掉的短剧时间线、省下了几个通宵一帧帧对首尾帧的时间、或者让你成功保住了最后几根头发——
欢迎给仓库点个 **Star ⭐**，或者通过 **Ko-fi** 请作者喝杯续命咖啡（支持 PayPal，哪怕 1 杯咖啡也是莫大的精神续命 ❤️）：

[![Support on Ko-fi](https://img.shields.io/badge/Ko--fi-Buy%20Me%20a%20Survival%20Coffee-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/skymusiclee)

👉 **[https://ko-fi.com/skymusiclee](https://ko-fi.com/skymusiclee)**

---

## License

Licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see [`LICENSE`](./LICENSE).
