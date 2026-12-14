# 制作阶段契约（`stages.md`）

> `能力组合`总览见 [SKILL.md](../SKILL.md)；命令语法见 [tools.md](tools.md)（参数细则以 `<命令> --help` 为准）；审批与分轨交付规则见 [review-and-delivery.md](review-and-delivery.md)。本页定义 10 个制作阶段的顺序、完成标准与回退条件。

## 固定底座 + 按能力按段分流

```text
[1–2 接入与画框] → [3–4 转写、剪辑与 Voice Polish (stage_cut / audio_mix)] → [5–6 字幕与统一时间轴 (srt_export / timeline_derive)]
                                                                                     │
         ┌───────────────────────────────────────────────────────────────────────────┴───────────────────────────────────┐
         ▼ 仅底座（无附加画面模块）                                                                                   ▼ 叠加 footage / motion / screen-demo
   [直进工程审阅/交付]                                           [7 执行分镜 storyboard.json (film.py) → 画面与 sound_design 声景 → check_visual 与联系表视觉自检]
         └───────────────────────────────────────────────────────────────────────────┬───────────────────────────────────┘
                                                                                     ▼
                                                [8–9 工程审阅与收件返修 (review / review_inbox，含声景与底噪开关)]
                                                                                     ▼ 作者明确出片指令
                                                [10 按段分流核验与分轨三件套交付 (deliver)]
```

| 阶段 | 步骤 | 模型负责 | 核心公开入口（`helpers/`） | 完成后去哪里 |
|---|---|---|---|---|
| 接入 | 1–2 | 版本取舍、缺口、`capabilities` 与 `frame` 确认 | `_internal/resolve_vault.py`、`frame.py` | 原始媒体去剪辑；未录音留 `planned`；外部 SRT 去导入 |
| 剪辑与人声 | 3–4 | 留哪句、气口取舍、错字与 Voice Polish | `stage_cut.py`、`audio_mix.py`（兼容：`audio_fix.py`） | 剪点确认后去时间与字幕 |
| 时间与字幕 | 5–6 | 语义断句、视觉分组；区分时间证据等级 | `srt_export.py`、`timeline_derive.py` | 无附加画面模块直进第 8 步；否则进第 7 步 |
| 分镜、画面与声景 | 7 | `storyboard.json`、`motion` / `footage` / `screen-demo`、联系表`视觉自检（Visual QA）`与 Visual Soundscape | `film.py`、`sound_design.py`、`check_visual.py` | 去审阅 |
| 审阅与返修 | 8–9 | 解释反馈、改源、局部返修并重建快照 | `review.py`、`review_inbox.py` | 默认终点停在第 8 步工程审阅；作者出片才进第 10 步 |
| 交付与收尾 | 10 | 按段分流拼合、声景封装、严格核验与来源指纹 | `deliver.py` | 实际文件核验通过后交付 |

> 检查与环境诊断属于各阶段内部自检动作，不另立制作阶段。时间来源证据等级定义见 [visual-timeline.md](visual-timeline.md)；每轮默认终点为可播审阅面，审阅与交付分界见 [review-and-delivery.md](review-and-delivery.md)「3. 按段分流交付、分轨三件套与导出授权」。

## 1. 接手与版本核对

**先读**：[intake-and-frames.md](intake-and-frames.md)、[preferences.md](preferences.md)、上游 `handoff-context.md`（或 `_idea/brief.md`）、`edit/project.md`、`production-plan.md` 与 `feedback/`。调用 `_internal/resolve_vault.py --style <style_id>` 解析全局视觉/口播底线（[author-spec.md](author-spec.md)）与`风格卡（Style Card）`（未挂载私有库时自动回退开源基准 [style-spec.md](style-spec.md)）。

**完成标准**：`edit/project.md` 明确本轮版本、输入绝对路径、`style_id`、`capabilities`、`frame` 与职责边界。

## 2. 确定制作方案

在 `production-plan.md` 写明：`能力组合`（底座 `剪口播` + 可选 `footage` / `motion` / `screen-demo`）、风格、声音来源与预设、画幅与版式（`helpers/frame.py resolve` 解析，见 [intake-and-frames.md](intake-and-frames.md)）、画面过程（开启 `motion` / `screen-demo` 读 [visual-grammar.md](visual-grammar.md)；开启 `footage` 读 [montage-route.md](montage-route.md)）、字幕交付形态（[captions-and-audio.md](captions-and-audio.md)）与时间证据等级。

改动内容主张或口播定稿须先在上游确认；动效与信息可视化统一在 `video-craft` 内通过原生 Remotion 4 组件构建（与静态幻灯片画布解耦）。

**完成标准**：`production-plan.md` 已落盘且获创作者拍板，方案未定前不进入剪辑与分镜编码。

## 3. 声音与剪辑

1. **首选在线词级转写**：运行 `helpers/stage_cut.py prepare --project "<project>" --source "<原片>"`（首选 SeedASR 2.0，转写与听辨规则见 [captions-and-audio.md](captions-and-audio.md)）。
2. **音质诊断与 Voice Polish**：按需跑 `_internal/audio_diag.py <媒体> --json`（Welch PSD 秒级诊断），终混、`--ab` 盲听及可选两步气口听审压低（`--sniff-audit` / `--duck-windows`）统一用 `helpers/audio_mix.py` 处理原始干声（细则见 [captions-and-audio.md](captions-and-audio.md)）。
3. **建剪辑决定（EDL）**：取舍写入 `edl.json` 保护原母版；用 `_internal/edl_from_keep.py` 吸附实测静音，用 `_internal/check_edl.py` 查边界与停顿。

**完成标准**：EDL 通过检查，`transcripts/<source>.json` 为真实词级 token（粗粒度先跑 `_internal/refine_transcript.py`），未将预览渲染当作正式底片。

## 4. 逐字剪辑审阅

唯一协调入口：`helpers/stage_cut.py review --project "<project>"`（DSH 侧栏加 `--surface-only`，无插件或大文件不加则自动拉起本地浏览器宿主）。人审提交写入 `edit/selections.json` 后，运行 `helpers/stage_cut.py apply --project "<project>"` 并重建逐字预览。

**完成标准**：`edit/selections.json` 已由人审保存，`stage_cut.py apply` 通过且更新后的 `edl.json` 经 `_internal/check_edl.py` 绿灯、逐字预览已重建；未收到人审提交前停在审阅态。

## 5. 工程时间与字幕

**先读**：[captions-and-audio.md](captions-and-audio.md)。

**先出工程态**：`_internal/duration_plan.py <edit>` 生成帧量化 `projected` 记录；一旦通过 `_internal/render.py <edit>/edl.json -o <edit>/_engineering/cut.mp4 --preview --no-subtitles` 渲染出工程底片（不占用正式名 `edit/cut.mp4`），立即按 `--time-source measured` 升级字幕与 `timeline/timeline.json`（保留已审 `captions_article.txt` 与 `semantic_lines.txt`），使审阅、声景卡点与交付共用同一实测`统一时间轴`。

**Article-First 语义字幕流程**：
1. `helpers/srt_export.py <edit> --prepare` → 校对 `captions_article.txt`（可选写 `caption_corrections.json`）→ 切分 `semantic_lines.txt`（10–18 字，上限 20 字，不跨段）；
2. `helpers/srt_export.py <edit> --lock` → `--build` → `--check`。

**完成标准**：`edit/segment_durations.json` 对齐当前 EDL（已出 `cut.mp4` 时已切至 `measured`，未渲前至少具 `projected`），`edit/subtitles.srt` 通过 `srt_export.py --check`，工程底片仅写入 `edit/_engineering/`。

## 6. 建立统一时间轴

`timeline/timeline.json` 为画面、动效、字幕与审阅共同消费的`统一时间轴`：
- EDL 路径：`helpers/timeline_derive.py <edit> --grouping <project>/timeline/grouping.json [--alignment …] --output-timeline <project>/timeline/timeline.json [--output-durations <project>/remotion/src/data/step-durations.json]`；
- 外部已剪音频 + SRT：`helpers/_internal/import_srt_timeline.py <project> --srt <SRT> --alignment <alignment.json> --media <audio>`（标 `srt-import`）。
- 使用稳定 `unitId`（`visual:<sourcePageKey>` / `speech:<step-id>` / `visual:<tag>`），支持 `speechless: true` 无口播视觉槽；时间轴或 EDL 变动后须重建 `review.py`。

**完成标准**：`<project>/timeline/timeline.json` 已写入并标明时间证据等级（`measured` / `projected` / `srt-import`），全部 `unitId` 绑定有效；无附加画面模块直进第 8 步，开启 `footage` / `motion` / `screen-demo` 时进第 7 步。

## 7. 执行分镜、画面制作与画面声景

所有附加画面模块共享唯一机器真源 `storyboard.json`（`helpers/film.py verify` 校验，`film.py summary` 派生人读概览），坐标统一读自 `helpers/frame.py resolve`：
- **开启 `footage`**：按 [montage-route.md](montage-route.md) 完成 `_internal/scan_materials.py` 素材清单与 5 秒防重校验；审阅挂轻代理，交付直切高清母版。
- **开启 `motion` / `screen-demo`**：按 [remotion-engine.md](remotion-engine.md) 与 [visual-grammar.md](visual-grammar.md) 先过 `helpers/remotion_runtime.py doctor` 及 `helpers/film.py init` + `verify`（首次探索全新风格时可先导出单张样帧对齐方向，不设阻塞门禁）；编写原生 `remotion/src/**`（`screen-demo` 审阅挂 `film.py proxy`），跑 `helpers/check_visual.py "<project>"` 过确定性门禁（含 `Q_FONT_GLYPH_COVERAGE`）并通过 `check_visual.py "<project>" --only stills` 生成 `edit/_engineering/stills/contact_sheet.jpg` 完成`视觉自检（Visual QA）`。
- **Visual Soundscape（开启 `motion` 或 `footage` 时）**：调用 `helpers/sound_design.py build "<project>"`（消费声明式 `assets/sfx/manifest.json`）生成声景并过 `sound_design.py verify` 响度门禁（标准见 [captions-and-audio.md](captions-and-audio.md)）。

**完成标准**：`film.py verify`、`check_visual.py`（含安全区联系表`视觉自检（Visual QA）`）与 `sound_design.py verify` 均退出 0；通过后进入第 8 步工程审阅。

## 8. 工程态画面审阅（默认终点）

**唯一构建入口**：`python3 "<craft>/helpers/review.py" "<project>"`（构建规则、实时预览与自适应布局见 [review-and-delivery.md](review-and-delivery.md) 与 [remotion-engine.md](remotion-engine.md)）。

**完成标准**：`helpers/review.py` 构建成功并交付给人审（`review/review_data.json` 含最新 `snapshot` 与 `sourceManifest`，审阅面可播可听声景）；**默认在此停下等待人审**，未获明确导出授权前不进入第 10 步。

## 9. 收件、返修与重建

先跑 `python3 "<craft>/helpers/review_inbox.py" "<project>"` 核查回执（有 `rejected` 先修绑定）：
- 逐字意见 → 更新 `selections.json` → `stage_cut.py apply` → 重建预览与字幕时间轴；
- 画面、素材或声景反馈 → 读 `feedback/*.jsonl` → 只改受影响的 `storyboard.json`、`remotion/src/**` 或 `sound_design.py` → 重跑 **`helpers/review.py`** 重建新快照交审。
- 仅当作者在对话中明确指示微调后直接导出时，按 [review-and-delivery.md](review-and-delivery.md)「3. 按段分流交付、分轨三件套与导出授权」进入第 10 步。

**完成标准**：`review_inbox.py` 无未解决 `rejected`，全部受影响源已修复并重跑 `review.py` 交审（若仅属返修意见，停在重建后的审阅态）。

## 10. 核验与严格交付

仅当作者明确指令出片且满足 [review-and-delivery.md](review-and-delivery.md)「3. 按段分流交付、分轨三件套与导出授权」的授权门禁时执行：
- 渲染前置按 [visual-timeline.md](visual-timeline.md)「渲染前置：时间、画面与审阅」与 [remotion-engine.md](remotion-engine.md)「5. Remotion 四道确定性质量门禁」核对；
- 运行 `python3 "<craft>/helpers/deliver.py" "<project>" --render [...]` 完成混剪按镜局部渲染缓存、按段分流拼合、分轨三件套封装与严格核验，检视自动生成的 8 帧 `edit/_engineering/delivery_contact_sheet.jpg` 完成终版`视觉自检（Visual QA）`，再跑 `state_fingerprint.py capture` 及发送前 `verify`；
- **结论与证据严格一一对应**：汇报核验结果时必须点名执行的命令与该命令直接测量的属性，不拿一项绿灯替另一项背书（`check_edl.py` 证明剪点与 SRT 对齐；`film.py verify` 仅证明 `storyboard.json` 结构合法，不证明 Remotion 编译或画质——后者归 `check_visual.py` / `remotion_gates.py`；`verify_delivery.py` 证明最终交付件本身）。

**完成标准**：`render_gate.py` 放行，`deliver.py` 全部核验绿灯且 `成品/**` 实际文件、`核验报告.json`、`delivery.json` 已落盘，完成 `state_fingerprint.py capture` 与发送前 `verify`；任一红项即停止发送并回退修复。
