---
name: video-craft
description: 视频剪辑与工程制作：词级粗剪与语义字幕、定稿未录音做制作预演、外部音频建时间轴、叠加实拍/Remotion 动效/录屏与双轨声景、审阅返修及确认后导出成片。
---

# Video Craft

把已定内容做成可播放、可审阅、可返修的视频工程；作者明确指令出片后，再交付经严格核验的真实视频。核心词表见 [GLOSSARY.md](GLOSSARY.md)。

## OKR 与职责边界

- **核心目标（O）**：完成声音处理、逐字粗剪、实测`统一时间轴`、语义字幕、实拍/动效/录屏同轨制作、交互审阅返修与交付核验。核心顺序是**先定剪点、再定画面时间**，剪点变动后立即重派生时间轴、字幕与审阅快照。
- **上游与宿主边界**：上游口播定稿与可选风格包（`script.md`、`visual-brief.md`、`handoff-context.md` 与`风格卡（Style Card）`）提供内容与审美起点（改核心主张或重录回上游口播阶段）；本 Skill 与静态幻灯片画布正交解耦（零跨仓静态 SVG 导入，动效统一由 Remotion 4 原生构建）；[`planners-review-core`](https://github.com/thePlannerIvan/planners-review-core) 提供双宿主`审阅接缝（Review Seam）`。
- **审阅批注与导出授权分离**：每轮默认终点是可播放的工程`审阅面（Review Surface）`（`edit/_engineering/**` 为可重渲审阅素材）；写入 `成品/**` 必须经创作者明确指令导出并通过导出授权门禁，完整规则见 [review-and-delivery.md](references/review-and-delivery.md)「3. 按段分流交付、分轨三件套与导出授权」。

## 常见来料起点与重入路由

| 常见来料起点 | 直接跳到 | 首选公开入口与动作 | 本轮终点与可交付证据 |
|---|---|---|---|
| **已定稿，尚未录音** | 第 1–2 步 | `helpers/frame.py resolve` + 风格解析（见下文） | `edit/project.md`、`production-plan.md` 与 `planned` 预演 |
| **原始录音 / 口播视频** | 第 3–4 步 | `helpers/stage_cut.py prepare` → `review` → `apply` | 在线词级转写 + 逐字剪辑审阅面；应用选择后重建 |
| **已确认剪点或外部 SRT** | 第 5–8 步 | `helpers/srt_export.py` + `helpers/timeline_derive.py` → `helpers/review.py` | 语义字幕、`统一时间轴`与通过可播性核验的绿灯审阅面 |
| **返修或恢复项目** | 第 9 步 | `helpers/review_inbox.py` → 只改受影响源 → `helpers/review.py`（偏好沉淀见 [preferences.md](references/preferences.md)） | 收件回执 → 改源（不动未波及轨）→ 重建新快照交审 |
| **作者明确出片** | 第 10 步 | `helpers/deliver.py --render`（自动过导出授权门禁） | 真实媒体文件、严格核验报告与交付指纹落盘 `成品/**` |

## 启动工作台与接收意见

逐字用 `stage_cut.py review --project "<project>" --surface-only`，逐画面用 `review.py "<project>" --no-open`。在 Codex 原对话执行 `node "<core>/scripts/review-host.mjs" open "<surface>" --bind-origin --no-open`，立即在可见内置浏览器复用当前绑定的同址标签或新建标签。核对画面及播放，支持时进入并核验侧栏全屏，否则说明可手动展开。不另挂等待者。按 [review-and-delivery.md](references/review-and-delivery.md) 第 2 节处理每批快照与回执。修改意见无权启动交付。

## 能力组合、独立画框与阶段总览

第 1–2 步运行 `python3 "<craft>/helpers/_internal/resolve_vault.py" --style <style_id>` 解析`风格卡（Style Card）`（读取 `style.md`、`palette`、`anchors`、`patterns`、可选画框建议与全局视觉/口播底线；未挂载私有库时自动回退开源基准 [author-spec.md](references/author-spec.md) 与 [style-spec.md](references/style-spec.md)）。作者偏好记录、增量返修与规则沉淀统一遵循 [preferences.md](references/preferences.md)。**`风格`只定审美与`风格领词（Style Leading Words）`，与`能力组合`及`画框`彼此独立**。

工程采用 **固定底座 `剪口播` × 可选画面模块 `footage` / `motion` / `screen-demo`（0–3 项） × 独立`画框`（`frame.py`）**，由 12 个核心公开入口（另留兼容入口 `audio_fix.py`，见 [tools.md](references/tools.md)）驱动 10 步阶段契约（[stages.md](references/stages.md)）：

| 层次与阶段 | 核心公开入口与产物 | 产出与关键机制 | 进入时先读 |
|---|---|---|---|
| **固定底座 · 剪口播（第 3–6 步）** | `stage_cut.py`、`audio_mix.py`、`srt_export.py`、`timeline_derive.py` | 词级剪辑、逐字剪辑台、**Voice Polish**（`podcast-warm` 保守 `--debreath` + 可选 `--sniff-audit` / `--duck-windows` 气口听审压低）、语义字幕与`统一时间轴` | [stages.md](references/stages.md)、[captions-and-audio.md](references/captions-and-audio.md) |
| **独立画框（第 1–2 步）** | `frame.py`（`resolve`） | 声明式画框预设（`assets/frames/*.json`）解析画布、人物孔位、字幕安全区、舞台留白与 `bgColor` 唯一几何真源，独立于风格与画面模块 | [intake-and-frames.md](references/intake-and-frames.md) |
| **可选模块 · `footage`（第 7 步）** | `film.py`、`storyboard.json`、`check_visual.py` | 素材清单扫描、5 秒复用防重与分镜切片；审阅挂轻代理、交付直切原片 | [montage-route.md](references/montage-route.md)、[visual-checks.md](references/visual-checks.md) |
| **可选模块 · `motion`（第 7 步）** | `remotion_runtime.py`、`film.py`、`check_visual.py` | 唯一主动效引擎 **Remotion 4**（`共享 Remotion 运行环境`）；确定性体检（含字形覆盖）与安全区联系表`视觉自检（Visual QA）`，混剪交付按镜局部渲染缓存 | [remotion-engine.md](references/remotion-engine.md)、[visual-grammar.md](references/visual-grammar.md)、[visual-checks.md](references/visual-checks.md) |
| **可选模块 · `screen-demo`（第 7 步）** | `film.py proxy`、`check_visual.py`、`deliver.py` | 审阅挂轻代理，交付直切高清原录屏（开清晰文字保护）并守卫静态资产区 | [visual-grammar.md](references/visual-grammar.md)、[visual-checks.md](references/visual-checks.md) |
| **可选声景 · 声景双轨（第 7 步）** | `sound_design.py`（`build` / `verify`） | 消费 `storyboard.json` 与声明式 `assets/sfx/manifest.json` 生成 **Visual Soundscape** 起伏声景与闪避底噪 | [captions-and-audio.md](references/captions-and-audio.md) |
| **审阅与交付（第 8–10 步）** | `review.py`、`review_inbox.py`、`deliver.py` | 双工作台`实时预览桥`与`审阅批注与导出授权分离`；获准后默认输出`分轨三件套（人物成片 / 画面成片 / 字幕）`并自动产出交付联系表供`视觉自检（Visual QA）` | [review-and-delivery.md](references/review-and-delivery.md)、[visual-timeline.md](references/visual-timeline.md)、[visual-checks.md](references/visual-checks.md)、[preferences.md](references/preferences.md) |

全部 **12 个核心公开入口**（另留兼容入口 `helpers/audio_fix.py`）见 [tools.md](references/tools.md)；模块边界与失效链见 [architecture.md](references/architecture.md)。

## 环境与转写前置

- **优先用在线转录服务**：`helpers/stage_cut.py prepare` 默认首选 **SeedASR** 2.0（底层 `helpers/_internal/transcribe_seedasr.py`），备选为显式 `scribe`（交叉核对）或离线兜底 `mlx`；通用多模态大模型不参与词级转写，缺凭据时如实停下询问，严禁伪造词级时间（详见 [captions-and-audio.md](references/captions-and-audio.md)）。
- **凭据位置**：只放在本 Skill 仓库根的 `.env`（含 `DOUBAO_APP_ID` / `DOUBAO_ACCESS_TOKEN`，可选 `ELEVENLABS_API_KEY` 交叉核对），绝不写入用户素材目录或提交；首次配置见 [install.md](install.md)。
- **环境体检与运行依赖**：运行 `python3 "<craft>/helpers/_internal/probe_env.py"` 核对本机 `ffmpeg`、Python 3.9+、Node 22+ 与 `ws`（缺 `ws` 时在运行副本目录执行 `npm install ws`），并用 `python3 "<craft>/helpers/remotion_runtime.py" doctor` 检查`共享 Remotion 运行环境`（未就绪时执行 `setup`，项目目录内零 `node_modules`）。
