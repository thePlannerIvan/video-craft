# 工程审阅、收件返修与交付核验（`review-and-delivery.md`）

> 什么时候读：构建工程审阅面、挂载 DSH/本地宿主、处理提交与 `review_inbox.py` 收件，或作者明确指令出片执行 `deliver.py` 与分轨交付核验时读本页。本文是**审阅批注与导出授权分离**及**分轨三件套交付**的唯一权威规则出处。

> **每轮默认终点**：可播放的工程审阅面 + 本轮待办，而非直接出片。`edit/_engineering/**` 存放可重渲的工程审阅素材；`成品/**` 仅在作者明确指令出片并满足下方第 3 节的导出授权门禁后才写入。

## 1. 两种审阅面与横竖屏自适应构建模式

`video-craft` 提供两套统一采用 **Bento Studio** 设计系统（`assets/workbench-tokens.css`、明暗自适应图标、3 级同心圆角 `12px / 8px / 6px`、5 级语义字阶 `11–16px`、零工程术语）的独立`审阅面（Review Surface）`，共享 `planners-review-core` 的 `review-surface/2.0.0` 宿主协议且互不嵌套：

1. **逐字剪辑工作台（`cut-workbench-template.html`，第 4 步）**：`stage_cut.py review --project "<project>"`（加 `--surface-only` 仅出契约供 DSH 侧栏，不加则自动拉起本地浏览器宿主）。支持跨词拖选标删、单击跳播、停顿秒数调参、改错字与 5 秒即时撤销；顶栏右上角提供非阻塞 **「应用剪辑」** 唤醒键与轻量整段意见入口（不阻塞对话口头指示）。源媒体 >200MB 或可用内存 <8GB 时直接使用本地宿主按 Range 供片。
2. **横竖屏自适应逐画面审阅工作台（`review-page-template.html`，第 8 步）**：唯一构建入口 **`helpers/review.py <project>`**（Remotion 工程先过 [remotion-engine.md](remotion-engine.md)「5. Remotion 四道确定性质量门禁」的前两道并启动`实时预览桥`，再串联构建、宿主登记与 Playwright `check_review_playable` 验证）。页面包含左分屏微缩索引、中「Remotion 4 实时预览 / 成片视频」双态舞台与右单卡片静默暂停锁时批注器（支持中文输入法组合态保护），并提供 `播客音色 vs 纯干声`（Voice Polish）A/B 切换与 `画面底噪:开/关`（Visual Soundscape）实时试听开关。

### 审阅副本硬约定与自适应布局

- **有声、可见保存状态与按轮归档**：审阅副本必须混入人声（有`画面声景`时同步提供声景与底噪切换）以便凭耳核对音画同步；页面常驻保存时间戳并提供手动保存按钮；开启新一轮审阅前将上一轮反馈归档为 `<name>.round-N.json`，避免旧意见混入新轮次。
- **单模板横竖屏自适应**：`build_review.py` 从 `helpers/frame.py resolve` 读取画框宽高与朝向注入审阅数据，按 `data-orientation` 自动布局：
  - **横屏（`landscape`）**：中央宽屏画布配底部播放控制条与时间联动批注区；
  - **竖屏（`portrait`）**：9:16 画布撑满视口高度，微缩索引与单卡片批注器分列左右，窄屏自动折叠索引抽屉。
- **构建模式**：`recompose`（工程态默认，存在 `remotion/src/Root.*` 或 `storyboard.json`）提供实时预览（复用监听端口热重构时自动原子回写最新 `sourceHash`、时长与总帧数）、分屏导航与声景试听；`final-cut`（成片态，显式 `--final-cut` 或仅成片）播放合成成片并标 `media.layersBaked: true`，改源后须重渲并重建审阅。
- **媒体解析与双宿主接入**：`review/media.json` 显式声明 `speakerVideo`、`previewVideo`、`compositeVideo`、`guideAudio`、`soundscape`（`bedOn`）与 `soundscapeSfxOnly`（`bedOff`）。有 DSH `review_open` 时传入 `review-surface.json` 绝对路径；无插件时通过 `helpers/_internal/review_surface.py <project>` 启动本地 HTTP 宿主（始终走 HTTP 宿主，不用 `file://`）。模板内保留唯一裸行 `{{REVIEW_BRIDGE}}` 注入点并由公共宿主内联主题令牌，不写 `!important` 硬编码覆盖色。

### 审阅批注与导出授权分离

- 草稿通过 `review.draft()` 落 `review/review-draft.json`；
- **普通审阅批注**写入 `review/review-submissions.json` 的 `records[]`（附带 `sourceManifest` 与 `snapshot`），仅用于收件返修，绝不解锁成片导出；
- **网页导出确认**：逐画面审阅面右上角非阻塞「确认可导出」按钮在提交载荷中写入独立顶层 `approval` 对象（`kind: "browser-approval"`、`approved: true`、`snapshotHash`、`liveSourceHash`、`note`），由 `review_inbox.py` / `render_gate.py` 抽离写入独立记录 **`review/approvals.json`**，与下述`对话明确授权导出`平等并行。

## 2. 收件与返修闭环（`review_inbox.py`）

桌面启动沿用 Core 的原对话绑定。Codex 用内置浏览器，Antigravity 用相同启动命令去掉 `--no-open`，DSH 直接用 `review_open`。确认工作台可见、桥与播放可用后可结束启动回合，不并行等待。用户收起侧栏后不因回执抢焦点。无绑定时保留本地意见并说明尚未通知。

收到原对话通知后，核对批次号、审阅面与快照。按通知中的命令登记 `processing`，已处理的批次跳过。使用通知指向的不可变数据文件，缺少快照或版本不符时停止核对。

- **逐字选择**用 `python3 "<craft>/helpers/stage_cut.py" apply --project "<project>" --selection-file "<snapshot>" --edl-sha256 "<提交时的 EDL 摘要>"`。只应用本批剪点，重建逐字页。整段意见通过宿主的 `writeSnapshot` 单独存档，读取该批的 `text` 和 `edlVersion`，不读写选择文件。旧宿主缺少该能力时升级宿主并重建审阅面。
- **逐画面反馈或独立确认**用 `python3 "<craft>/helpers/review_inbox.py" "<project>" --batch-id "<submissionId>" --snapshot-file "<snapshot>"`。普通批次只收对应记录。导出确认须与当前独立确认相符，并通过快照和实时源码校验。仅在手工核对未绑定工作台时用不带批次参数的全量收件。
- 检查 `imported`、`skipped`、`rejected` 与 `approval`。核实本批写回后登记 `completed`，明确失败登记 `failed` 并说明原因。向原对话回复本批结果。普通反馈不可代替出片授权。

保存失败时保留原文并按原号再次保存。已保存但送达不明时使用「检查状态」，明确未送达时使用「重试通知」，不重放剪辑或授权操作。

返修步骤如下。

1. 按时间读取 `feedback/*.jsonl`（整片意见在 `overall.jsonl`），对比当前`统一时间轴`与 `snapshot`，旧版意见先重定位再改源；
2. 口播定稿改动回上游重定；局部动效、镜头、画框或声景直接在 `video-craft` 改源（`storyboard.json`、`remotion/src/**`、`frame.json` 或 `sound_design.py` 参数）；
3. 改完源后重跑 **`helpers/review.py`** 重建新快照交审；仅当作者在对话中明确指示改动后直接导出时，按第 3 节走`对话明确授权导出`进入交付。

## 3. 按段分流交付、分轨三件套与导出授权

只有**作者明确要求出片**且**满足 `render_gate.py` 双通道授权之一**（前提是审阅快照 `review/review_data.json` 已存在）时才允许写入 `成品/**`：
- **通道 A · 浏览器确认导出**：`review/approvals.json`（或当前 `snapshot` 零漂移提交）存在合法浏览器确认记录；
- **通道 B · 对话明确授权导出（`--approve-in-chat`）**：仅当作者在当前对话中明确指示导出时传入，且**必须附带 `--approval-note "<作者明确导出原话>"`**（非空且 ≥4 字的真实原话，不用 `ok` / `导出` / `已确认` 等占位符）。`render_gate.py` 核验审阅快照存在且原话凭证合法后，写入含实时源码指纹 `liveSourceHash`、`driftedFromReview`、原话与时间戳的 `chat-approval` 审计记录直接放行。

| 判定类别 | 作者对话典型原话 | 下一步动作 |
|---|---|---|
| **算明确出片授权** | “第3镜改快点，改完直接导出成片” / “字幕调高 20px 后直接出最终三件套，不用再发我审阅” | 确认 `review/review_data.json` 已存在，改完后传 `--approve-in-chat --approval-note "<作者原话>"` 交付 |
| **仅属返修意见** | “第3镜节奏太慢，改快点” / “这段 B-roll 换掉再加转场音效” / “改完发我看一下” | 改完源码后重跑 `helpers/review.py` 重建审阅面等待人审，不触发交付 |

### 交付执行顺序（Step 0–3）

0. 停止旧预览服务释放资源；Remotion 工程先过 [remotion-engine.md](remotion-engine.md)「5. Remotion 四道确定性质量门禁」，重编码原子写盘与防黑帧规范遵循 [visual-checks.md](visual-checks.md)「4. 交付态渲染规范与防黑帧守卫」；
1. **`helpers/deliver.py <project> --render [--visual-audio <soundscape.wav>] [--approve-in-chat --approval-note "<原话>"]`**（或 `--visuals <已有画面>` 加来源证据/`--visuals-confirm-current`）：
   - 先过 `render_gate.py`、`film.py verify` 与 `check_visual.py` 确定性体检（含 `screen-demo` 资产边界与 `Q_FONT_GLYPH_COVERAGE` 字体字形全覆盖）；
   - **实测时间轴 `0.10s` 校验**：第 5 步渲染 `edit/_engineering/cut.mp4` 后应立即升级 `--time-source measured`。若交付时 `timeline.json` 仍为 `projected`：偏差 `≤ 0.10s` 时 `deliver.py` 自动保留已审 `edit/captions_article.txt` 并重跑 `srt_export.py` 与 `timeline_derive.py` 升级为 `measured`；偏差 `> 0.10s` 或缺少实测记录时阻断渲染；
   - 默认人声拾取顺序：`edit/_engineering/voice_polish.wav` → `edit/voice_polish.wav` → `edit/_engineering/review_audio.m4a`；
   - 由 `helpers/frame.py resolve` 读取声明式画框尺寸、人物孔位与 `bgColor`（全路径统一透传填充底色），按 `storyboard.json` 按段分流拼合：`footage` 与 `screen-demo` 由 FFmpeg 直切高清母版（`screen-demo` 保持清晰文字保护）；含实拍直切的混剪项目仅对 `remotion` 镜头区间执行按镜局部渲染并按源码/画框/帧范围指纹落盘缓存复用（纯动效全片直出主组合），再按有理帧格毫秒级拼接；
   - **默认分轨三件套（`--mode split`）**（双轨声音标准见 [captions-and-audio.md](captions-and-audio.md)）：
     1. `<片名>_人物成片.mp4`：流式复用高码率 `edit/cut.mp4` + **Voice Polish** 纯净人声；
     2. `<片名>_画面成片.mp4`：存在 **Visual Soundscape**（`edit/_engineering/soundscape.wav` 或 `--visual-audio`）时通过 `-c:v copy` 无损内封进画面成片；无声景需求时保持零音轨（仅在显式传 `--export-soundscape-wav` 时额外导出 `<片名>_画面音效轨.wav`）；
     3. `<片名>_字幕.srt`：自动调用 `export_deliverables.fix_srt_gaps` 修正导入空隙 `≥30ms`；
   - 需要单视频合流时传 **`--composite`**（按 `personSlot` 等比 cover 居中裁切合成）；纯画面加旁白传 `--no-person`；仅剪口播底座输出单轨人物成片与字幕；`--burn-subtitles` 编码前强制校验 `libass`；
   - **交付范围边界**：交付标准件为上述三件套或合流成片，不生成 `.fcpxml` 或剪映本地草稿文件。
2. `verify_delivery.py`（按路径无关的规范 EDL 指纹匹配 `segment_durations.json`）输出 `<成品>/<片名>_核验报告.json`（含 `delivery_mode` 与 `deliverables` 清单；顶层退出码 0 与 `delivery_verdict.ok=true` 同时成立才算通过）；`deliver.py` 同时从最终交付画面均匀抽取 8 帧生成叠画安全区参考线的 **`edit/_engineering/delivery_contact_sheet.jpg`**，供交付前完成终版`视觉自检（Visual QA）`；
3. **`state_fingerprint.py capture <project>`** 在交付档案固化最终实际源码指纹；发送前再跑 `state_fingerprint.py verify` 确认不过期。

### 成片二次剪：`edit/cut-map.json`（例外路径）

若确需在成片后剪停顿（静音窗复用 `_silence.py` 判据），必须声明 `edit/cut-map.json`（`version`、`masterDuration`、`cuts`、`srt`），由 `helpers/_internal/_cutmap.py::remap_cue()` 按单调分段函数 `t' = t - 已剪时长(t)` 整体重算字幕（防止逐条累加导致数秒偏移）；`verify_delivery.py` 按 ±20ms 逐条对齐核验，缺声明且时长缩减 >0.5s 时拒收。
