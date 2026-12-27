# Video Craft 技术说明

[返回使用指南](README.md)

## 核心机制与共享 Remotion 运行环境

- **只读公共模组解析**：`helpers/_internal/lib/planners_modules.py` 按 `$PLANNERS_MODULES_HOME`、兄弟目录或用户运行时目录（`~/.planners-modules` / `~/.codex/skills` / `~/.claude/skills`）只读解析 `planners-review-core`（缺失时提示 `npx skills add` 安装命令）。
- **共享 Remotion 运行环境**：所有 `motion` 动效依赖通过 `helpers/remotion_runtime.py` 安装到项目目录与云盘之外的 `$VIDEO_CRAFT_REMOTION_HOME`（默认 `~/.cache/video-craft/remotion-runtime/`），视频项目文件夹保持零 `node_modules`；默认自动复用本机 Chrome/Chromium（需按需单独下载 headless-shell 可传 `--download-browser`）。
- **审阅批注与导出授权分离**：`review-submissions.json` 中的普通批注永远只驱动返修；网页顶栏「确认可导出」写入独立顶层 `approval` 字段，由 `review_inbox.py` 抽离写入 `review/approvals.json`，与对话 `--approve-in-chat --approval-note` 平等生效。

```bash
# 自检公共模组与共享 Remotion 运行环境
python3 helpers/_internal/lib/planners_modules.py --check
python3 helpers/remotion_runtime.py setup
python3 helpers/remotion_runtime.py doctor
```

## 公开 CLI 入口（12 个核心入口，完整参数见 [tools.md](references/tools.md)）

- `helpers/frame.py resolve`：声明式画框预设（`assets/frames/*.json`）、安全区、人物孔位与 `bgColor` 唯一几何真源
- `helpers/stage_cut.py`（`prepare` / `review` / `apply`）：转录、打开逐字剪辑工作台与应用剪点
- `helpers/audio_mix.py` / `helpers/sound_design.py`：`人声润色`（含两步气口听审压低）与数据驱动`画面声景`（`helpers/audio_fix.py` 为兼容保留）
- `helpers/srt_export.py` / `helpers/timeline_derive.py` / `helpers/_internal/import_srt_timeline.py`：语义断句字幕与`统一时间轴`
- `helpers/remotion_runtime.py` / `helpers/film.py` / `helpers/check_visual.py`：`共享 Remotion 运行环境`、统一执行分镜、薄内核确定性画面体检（含字体字形全覆盖）与安全区联系表`视觉自检（Visual QA）`
- `helpers/review.py` / `helpers/review_inbox.py`：构建并打开逐画面审阅面、收件抽取授权与反馈定位
- `helpers/deliver.py`：按段分流渲染（混剪按镜局部渲染缓存）、默认`分轨三件套（人物成片 / 画面成片 / 字幕）`交付、8 帧交付联系表与物理严格核验

## 目录结构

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

## 测试与静态校验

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

## English Summary

Video Craft is a conversation-driven video production workflow that connects word-level speech cutting, audio polishing, footage/motion/screen-demo assembly, and final verification on one unified timeline. Every round stops at interactive browser Bento Studio workbenches (Word-Level Cut & Frame-Level Visual Review powered by a Remotion 4 live preview bridge and safe-zone overlays), exporting clean separated deliverables (`人物成片.mp4`, `画面成片.mp4`, `字幕.srt`) only after explicit human approval.
