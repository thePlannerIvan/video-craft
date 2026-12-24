# <img src="assets/planners-desk.svg" width="32" height="32" alt="" /> Video Craft

[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-2563eb)](LICENSE)
[![Node](https://img.shields.io/badge/node-%3E%3D22-339933)](https://nodejs.org)
[![Python](https://img.shields.io/badge/python-%3E%3D3.9-3776ab)](https://www.python.org)
[![FFmpeg](https://img.shields.io/badge/ffmpeg-required-007808)](https://ffmpeg.org)

**把原始口播录音、实拍素材、录屏与思维模型动画，做成可在浏览器逐字删改、逐画面审阅与严格交付的视频工程——每轮先给你一个可点播、可锁时批注的交互审阅工作台，等你明确拍板后再经过严格核验输出高清成片与独立分轨素材。**

> [Planner’s Desk](https://demyth.info/skills/) · 作者：阿祖不看 TVC（小红书同名）· [demyth.info](https://demyth.info) · [Lawyif@163.com](mailto:Lawyif@163.com)

---

<p align="center">
  <a href="https://demyth.info/skills/#video-craft" title="点击观看 1080p 有声完整产品演示">
    <img src="https://demyth.info/skills/media/video-craft-preview-v1.webp?v=2" alt="Video Craft 产品交互演示：像改文档一样，剪口播视频" width="100%" />
  </a>
</p>

<p align="center">
  <em>像改文档一样，剪口播视频：删字即剪片，点帧即微调 · <a href="https://demyth.info/skills/#video-craft">观看 1080p 有声完整演示 ↗</a></em>
</p>

<p align="center">
  <img src="assets/showcase/visual-review.png" alt="Video Craft 逐画面审阅工作台：左侧横竖屏自适应分屏索引、中央实时预览与安全区框、右侧锁时批注流" width="100%" />
</p>

<p align="center">
  <em>逐画面审阅工作台：分屏缩略图与时间轴实时联动，点击输入框自动静默暂停并锁定当前秒数</em>
</p>

<p align="center">
  <img src="assets/showcase/cut-workbench.png" alt="Video Craft 逐字剪辑工作台：像改文档一样连续拖选删除口癖与废句，实时预览并一键应用剪辑" width="100%" />
</p>

## 一句话看懂：它帮你做什么

普通视频工具往往只管其中一截：文字剪辑软件不懂动效帧率和安全区，通用大模型算不准口播时间，动效渲染又容易和人声节奏错位半拍。

**Video Craft** 用“先定文字剪点、再定画面时间、浏览器双工作台实时审阅、确认后再严格出片”串起整条链路：

```text
原始口播录音/视频 + 可选实拍素材 / 录屏 / 动效思路 / 定稿文案
  → 1. 在线词级转写（毫秒级字词时间），打开「逐字剪辑」工作台像改文档一样拖选删词与调停顿
  → 2. 自动人声润色（衰减重吸气声与 -14 LUFS 响度对齐）并生成语义断句字幕
  → 3. 在统一时间轴上按需叠加实拍切片（footage）、思维模型动效（motion）或实机录屏（screen-demo），配双轨起伏声景
  → 4. 打开「逐画面审阅」工作台：自适应横竖屏实时预览、人声/声景试听、精准锁时批注，点头后再导出分轨三件套
```

- **口播底座 × 按需叠加画面模块 × 独立画框**：无论只剪口播、做全动画讲解，还是口播加录屏混剪，都跑在`统一时间轴`和统一分镜上；横屏与竖屏`画框`独立设定，舞台安全区与字幕位置全链自动避让。
- **审阅批注与导出授权分离**：`edit/_engineering/` 下的工程预览随时可重做；工作台里的修改批注只用于收件返修，只有在你点下「确认可导出」或在对话中明确指令出片并通过核验后，才写入 `成品/`，默认交付`分轨三件套（人物成片 / 画面成片 / 字幕）`（独立声景 WAV 可按需额外导出）。
- **确定性门禁与多模态视觉自检**：所有时间切点与字幕来自真实语音识别结果（缺凭据时直接停下询问，不用通用大模型猜测时间戳）；导出前程序拦截编译错误、帧同步偏差、缺字子集字体、黑帧与音画不同步，并自动输出叠画安全区辅助线的联系表供`视觉自检（Visual QA）`。

---

## 什么时候选我 vs 选别的 Skill

| 你的当下需求 | 用哪个 Skill | 分工 |
| --- | --- | --- |
| 已有录音、视频、录屏或成片想法，要词级剪口播、加动效/字幕、审阅并交付成片 | **本 Skill (`video-craft`)** | 专注`统一时间轴`、双工作台剪辑/审阅、视觉声景制作与严格成品核验 |
| 要做独立单页商业信息图、多页提案画布，或导出一套可编辑 PPT / PDF | [`planners-board`](https://github.com/thePlannerIvan/planners-board) | 专注独立矢量商业视觉画布与多页提案排版 |
| 想先用所见即所得编辑器逐句打磨 Markdown 口播文稿并做红绿修订 | [`planners-note`](https://github.com/thePlannerIvan/planners-note) | 专注纯净 `.md` 协同改稿与内联批注 |
| 想把一段零散事实先聊成有冲突感和讲故事张力的表达结构 | [`storytelling`](https://github.com/thePlannerIvan/storytelling) | 专注叙事结构设计与演讲张力打磨 |
| 只想让一份现成 HTML 报告或页面加上框选批注功能 | [`planners-review-core`](https://github.com/thePlannerIvan/planners-review-core) | 轻量化静态 HTML 审阅宿主与跨平台通信桥 |

---

## 30 秒上手与安装

### 方式一：通用 Agent 平台（Claude Code / Codex / Antigravity / Cursor，零插件本地浏览器即用）

**安装提示词（直接发给你的 Agent）**：

```text
请帮我安装 video-craft Skill 及它的审阅底座：使用 npx skills add 安装 planners-review-core 和 video-craft，并按 video-craft 目录内的 install.md 帮我检查 ffmpeg、Node.js 22+、Python 依赖以及我的语音转写 API Key（豆包 SeedASR 2.0 或 ElevenLabs Scribe）。
```

或自己在终端依次运行：

```bash
# 1. 安装公共审阅底座与本 Skill
npx skills add https://github.com/thePlannerIvan/planners-review-core --skill planners-review-core -y
npx skills add https://github.com/thePlannerIvan/video-craft --skill video-craft -y

# 2. 按安装手册配好 ffmpeg、Python 依赖（pip install -e）、Node 22+ / ws 与 .env 转写凭据
# 详情请见本目录内的 install.md（仓库本身不随带任何 API 密钥）
```

### 方式二：DSH（DeepSeek Harness 桌面端）用户（可选增强：原生右侧栏体验）

如果你使用 DeepSeek Harness（DSH），可以通过一键安装器 [Planners Form](https://github.com/thePlannerIvan/planners-form) 在设置页勾选安装 `video-craft`（会自动带齐配套审阅底座），并配合 [DSH Review Dock](https://github.com/thePlannerIvan/dsh-review-dock) 在软件右侧栏直接剪词与看片；本机依赖与转写密钥仍按 [install.md](install.md) 一次性配好即可。没有 DSH 也不影响任何功能，所有工作台会自动在本地浏览器打开。

### 装完怎么对 AI 开口？（直接复制）

```text
请用 video-craft 接手我当前目录的口播视频和素材：先帮我做词级转写，并打开逐字剪辑工作台让我删掉废话和停顿。
```

或者带定稿文案制作思维模型动画：

```text
请用 video-craft 按当前目录的 script.md 和录音做竖屏讲解视频：先定好分镜和样镜风格，做出可带字幕与音效试听的逐画面审阅面给我看，等我确认后再导出成品。
```

---

<details>
<summary>开发者说明：公开 CLI、共享 Remotion 运行环境、目录结构与测试（普通用户可忽略）</summary>

### 核心机制与共享 Remotion 运行环境

- **只读公共模组解析**：`helpers/_internal/lib/planners_modules.py` 按 `$PLANNERS_MODULES_HOME`、兄弟目录或用户运行时目录（`~/.planners-modules` / `~/.codex/skills` / `~/.claude/skills`）只读解析 `planners-review-core`（缺失时提示 `npx skills add` 安装命令）。
- **共享 Remotion 运行环境**：所有 `motion` 动效依赖通过 `helpers/remotion_runtime.py` 安装到项目目录与云盘之外的 `$VIDEO_CRAFT_REMOTION_HOME`（默认 `~/.cache/video-craft/remotion-runtime/`），视频项目文件夹保持零 `node_modules`；默认自动复用本机 Chrome/Chromium（需按需单独下载 headless-shell 可传 `--download-browser`）。
- **审阅批注与导出授权分离**：`review-submissions.json` 中的普通批注永远只驱动返修；网页顶栏「确认可导出」写入独立顶层 `approval` 字段，由 `review_inbox.py` 抽离写入 `review/approvals.json`，与对话 `--approve-in-chat --approval-note` 平等生效。

```bash
# 自检公共模组与共享 Remotion 运行环境
python3 helpers/_internal/lib/planners_modules.py --check
python3 helpers/remotion_runtime.py setup
python3 helpers/remotion_runtime.py doctor
```

### 公开 CLI 入口（12 个核心入口，完整参数见 [tools.md](references/tools.md)）

- `helpers/frame.py resolve`：声明式画框预设（`assets/frames/*.json`）、安全区、人物孔位与 `bgColor` 唯一几何真源
- `helpers/stage_cut.py`（`prepare` / `review` / `apply`）：转录、打开逐字剪辑工作台与应用剪点
- `helpers/audio_mix.py` / `helpers/sound_design.py`：`人声润色`（含两步气口听审压低）与数据驱动`画面声景`（`helpers/audio_fix.py` 为兼容保留）
- `helpers/srt_export.py` / `helpers/timeline_derive.py` / `helpers/_internal/import_srt_timeline.py`：语义断句字幕与`统一时间轴`
- `helpers/remotion_runtime.py` / `helpers/film.py` / `helpers/check_visual.py`：`共享 Remotion 运行环境`、统一执行分镜、薄内核确定性画面体检（含字体字形全覆盖）与安全区联系表`视觉自检（Visual QA）`
- `helpers/review.py` / `helpers/review_inbox.py`：构建并打开逐画面审阅面、收件抽取授权与反馈定位
- `helpers/deliver.py`：按段分流渲染（混剪按镜局部渲染缓存）、默认`分轨三件套（人物成片 / 画面成片 / 字幕）`交付、8 帧交付联系表与物理严格核验

### 目录结构

```text
video-craft/
├── SKILL.md                 路由入口、能力组合矩阵与阶段判据
├── GLOSSARY.md              领域术语词汇表
├── install.md               首次安装 FFmpeg / Python / Node / 转写凭据手册
├── assets/                  Showcase 配图、声明式画框预设（frames/）、CC0 声景库（sfx/）与工作台令牌（workbench-tokens.css）
├── visual/assets/           逐字剪辑与逐画面审阅 Bento Studio 前端模板
├── helpers/                 12 个核心公开 CLI（另含兼容入口 audio_fix.py）与 _internal/ 底层模块
├── references/              阶段契约、音视频/字幕、Remotion、审阅与交付参考手册
├── docs/                    架构决策记录（docs/adr/）与迭代规格（docs/specs/）
├── tests/                   Fast（纯逻辑/属性测试/形式化证明 <3s）与 Slow 分层测试
└── evals/                   路线覆盖矩阵校验 run_evals.py
```

### 测试与静态校验

```bash
# 1. 运行 Fast 纯逻辑、属性测试（10 组）与形式化证明（5 条，<3s）
env -u PYTHONPATH python3 tests/run_tests.py --fast --json

# 2. 运行 Slow 媒体（FFmpeg）、Remotion 与 Playwright 浏览器交互测试
env -u PYTHONPATH python3 tests/run_tests.py --slow --workers 4 --json

# 3. 门禁自测（注入缺陷验证拦截）、规则 lint 与 evals 矩阵检查
python3 helpers/_internal/check_review_template.py --prove
python3 helpers/_internal/spec_lint.py
python3 evals/run_evals.py
```

</details>

---

## 品牌边界、开源协议与商业合作

- **许可协议**：本项目原创代码、工作台界面与文档以 [AGPL-3.0-only](LICENSE) 发布，可商业使用；若分发修改版或通过网络对外提供服务，须公开对应源码。上游起源于 MIT 许可的 `browser-use/video-use` 与 `ConardLi/garden-skills`，完整第三方版权声明与 MIT 原文见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- **署名与商标**：请保留 [NOTICE](NOTICE) 中的作者与来源信息；品牌与源码识别保留在 Skill 与工程审阅工作台，默认不写入最终成片或客户交付视频。修改或衍生版本请标注 fork 且不得暗示官方背书，详见 [TRADEMARK.md](TRADEMARK.md)，安全说明见 [SECURITY.md](SECURITY.md)。
- **商业支持**：企业定制视觉风格包、私有化语音/渲染工作流集成或闭源商业授权，请联系 `Lawyif@163.com` 或访问 [demyth.info](https://demyth.info)，详见 [COMMERCIAL.md](COMMERCIAL.md)。

## 相关项目

- [Planners Board](https://github.com/thePlannerIvan/planners-board) —— 通用矢量视觉画布、图表插槽与可编辑 PPTX 导出工作台
- [Planners Note](https://github.com/thePlannerIvan/planners-note) —— 协议无关的纯净 Markdown 所见即所得点选修订编辑器
- [Storytelling](https://github.com/thePlannerIvan/storytelling) —— 从静态事实到叙事推动力的结构打磨工作台
- [Planners Review Core](https://github.com/thePlannerIvan/planners-review-core) —— 双宿主审阅通信桥与静态 HTML 网页批注底座

## English Summary

Video Craft is a conversation-driven video production workflow that connects word-level speech cutting, audio polishing, footage/motion/screen-demo assembly, and final verification on one unified timeline. Every round stops at interactive browser Bento Studio workbenches (Word-Level Cut & Frame-Level Visual Review powered by a Remotion 4 live preview bridge and safe-zone overlays), exporting clean separated deliverables (`人物成片.mp4`, `画面成片.mp4`, `字幕.srt`) only after explicit human approval.
