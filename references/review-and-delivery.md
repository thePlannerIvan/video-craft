# 工程审阅、收件返修与交付核验（`review-and-delivery.md`）

> 什么时候读：构建工程审阅页、挂载 DSH/本地宿主、处理提交与 `review_inbox.py` 收件、或作者明确指令出片执行 `deliver.py` 与双轨交付核验时读本页。

> **每轮默认终点**：审阅页可播 + 本轮待办，**不是出成片**。`edit/_engineering/**` 是审阅素材；写 `成品/**` 必须同时满足「作者明确出片指令」+「当前已建审阅快照且已有网页提交，或当轮对话明确授权 `--approve-in-chat --approval-note "<作者原话>"`（`render_gate.py` 写入实时源码指纹审计记录放行）」。

## 1. 两种审阅面与横竖屏自适应构建模式

`video-craft` 提供两套统一采用 **Bento Studio** 设计系统（`assets/workbench-tokens.css`、`planners-note` 品牌标志与明暗自适应 favicon、3 级同心圆角 `12px / 8px / 6px`、5 级语义字阶 `11–16px`、零工程术语）的独立审阅业务页面（共享 `planners-review-core` 的 `review-surface/2.0.0` 宿主协议，互不嵌套，顶栏模式切换胶囊仅在目标页同源可达且就绪时启用）：
1. **逐字剪辑工作台（`cut-workbench-template.html`，第 4 步）**：`stage_cut.py review --project "<project>"`（内部调用 `edl_preview_build.py` 与 `edl_review_surface.py`，加 `--surface-only` 仅出契约供 DSH 侧栏，不加则自动拉起本地浏览器宿主）。保留跨词指针拖选标删、单击跳播、停顿秒数调参、改错字与 5 秒即时撤销；默认收起「已剪清单」侧边抽屉，底部为极简分段进度条；顶栏右上角提供非阻塞 **「应用剪辑」** 唤醒键与轻量整段意见入口（写入独立唤醒通知而不污染 `selections.json` 词选数组，不阻塞对话口头指示）。若源媒体 >200MB 或可用内存 <8GB，直接走本地宿主（按 Range 供片避免侧栏传全字节爆内存）。
2. **横竖屏自适应逐画面与双轨声景审阅工作台（`review-page-template.html`，第 8 步）**：唯一构建入口 **`helpers/review.py <project>`**（Remotion 工程前置过 [remotion-engine.md](remotion-engine.md)「5. Remotion 四道确定性质量门禁」的前两道及 `{kw: 1}` 零渲染活舞台桥，再串联 `build_review`、`review_surface` 与 Playwright `check_review_playable`）。页面收口为左分屏微缩索引、中「Remotion 4 活舞台 / 成片视频」双态舞台与右单卡片静默暂停锁时批注器（支持 `isComposing` 中文输入法护栏），底部轨顶缘带与批注列表双向联动跳转锚点，并提供 `播客音色 vs 纯干声`（Voice Polish）A/B 切换与 `画面底噪:开/关`（Visual Soundscape）实时试听开关。

### 单模板横竖屏自适应、授权分账与公共桥零改动契约

`build_review.py` 从 `helpers/frame.py resolve` 读取画框真实宽高与朝向自动注入审阅数据，同一模板按 `data-orientation` 自动布局：
- **横屏模式（`landscape`）**：中央主舞台自上而下排布宽屏画布、全局播放控制条与底部批注/时间联动区；
- **竖屏模式（`portrait`）**：释放中央舞台高度限制，让 9:16 竖屏画布撑满可用视口高度，微缩索引与单卡片批注器分列左右；窄屏自动折叠索引抽屉。

`build_review.py::resolve_build_mode()` 的构建模式：
- `recompose`（活舞台工程态默认，存在 `remotion/src/Root.*` 或 `storyboard.json`）：Remotion 4 活舞台 + 分屏导航 + Voice Polish 与 Visual Soundscape 试听切换 + 单卡片静默批注；
- `final-cut`（成片态，显式 `--final-cut` 或仅成片无活舞台）：标「成片态」，`media.layersBaked: true`，播放合成成片、按分镜段跳转与提交反馈；改源须重渲后重建审阅。

### 媒体解析、公共宿主接口与顶层 `approval` 独立分账

- `review/media.json` 显式声明 `speakerVideo`、`previewVideo`、`compositeVideo`、`guideAudio`、`soundscape`（`bedOn`）/ `soundscapeSfxOnly`（`bedOff`）、`slices`（按关键帧切割，`manifest` 记真实起点防批注偏移）。无文件回退按名猜测时会显式提示。
- **插件内宿主 vs 本地宿主**：有 DSH `review_open` 时传返回的 `review-surface.json` 绝对路径；无插件时走 `helpers/_internal/review_surface.py <project>` 由 `planners-review-core` 启动本地 HTTP 宿主（严禁 `file://` 打开）。模板强制唯一裸行 `{{REVIEW_BRIDGE}}`（[GOTCHAS.md](../GOTCHAS.md) #32）与 Core 内联 `dsh-tokens.css`（#53）。
- **审阅意见与出片授权物理分账（零改动公共桥）**：草稿 `review.draft()` 落 `review/review-draft.json`；普通批注提交写入 `review/review-submissions.json` 的 `records[]`（附带 `sourceManifest` 与 `snapshot`），只作返修意见永不解锁交付；网页右上角非阻塞「确认可导出」胶囊则向同一提交信封写入独立顶层 **`approval`** 对象（`kind: "browser-approval"`、`approved: true`、`snapshotHash`、`liveSourceHash`、`note`），由 `review_inbox.py` / `render_gate.py` 自动抽离记入独立账本 **`review/approvals.json`**，与对话指令 `--approve-in-chat` 完全平等并行。

## 2. 收件与返修闭环（`review_inbox.py`）

`review.py` 与 `review_inbox.py` 职责独立：人提交后，先收件、核查回执再改源：

```bash
python3 "<craft>/helpers/review_inbox.py" "<project>"
```

`review_inbox.py` 会先抽离投稿信封顶层 `approval` 写入 `review/approvals.json`（跳过写入普通意见流水），再检查意见收据里的 `imported`、`skipped`、`rejected` 与 `legacy_adjustments`（有 `rejected` 须修复绑定或重建审阅后重收）。
1. 按时间读取 `feedback/*.jsonl`（整片意见在 `overall.jsonl`），对比当前 `timeline` 与 `snapshot`，旧版意见先重定位再改源；
2. 文本/口播定稿改动须由上游重定后重导、按需静态构图改动回 `planners-board`、局部动效/镜头/声景在 `video-craft` 修复源（`storyboard.json`、`remotion/src/**` 或 `sound_design.py` 参数）；
3. 若返修后继续走浏览器审阅，重跑 **`review.py`** 重建快照交给人看；若作者在对话中明确指示「修改某处细节后直接导出」，改完源后可按第 3 节以 `--approve-in-chat` 直接进入交付。

## 3. 按段分流交付顺序、`deliver.py` 与务实会话出片授权

只有**作者明确要求出片**且**满足 `render_gate.py` 双轨授权之一**时才进交付流程（未建审阅页 `review/review_data.json` 一律严防死守）：
- **浏览器审阅提交**：要求存在覆盖当前 `snapshot` 的提交记录且 `sourceManifest` 零漂移；
- **务实会话出片授权（`--approve-in-chat`）**：仅当作者在当前对话中明确指令导出（如「把某句动画调快然后直接导出」）时允许传入，且**必须配 `--approval-note "<作者明确导出原话>"`**（具体校验规则由 `helpers/_internal/render_gate.py --help` 强制执行）。`render_gate.py` 核验审阅快照存在且原话凭证合法后，写入含实时源码指纹（`liveSourceHash`）、`driftedFromReview` 标记、授权原话与时间戳的 `chat-approval` 审计条目并直接放行；仅提出返修意见或未获明确导出指示时，保持停留在重建后的审阅态。

### Step 0–3 严格执行顺序

0. 若存在旧预览服务先停止释放资源；Remotion 工程按 [remotion-engine.md](remotion-engine.md)「5. Remotion 四道确定性质量门禁」先过前置门禁并写入 `/tmp` 临时成片后再原子移入目标位置；
1. **`helpers/deliver.py <project> --render [--visual-audio <soundscape.wav>] [--approve-in-chat --approval-note "<原话>"]`**（或 `--visuals <已有画面>` 加来源证据/`--visuals-confirm-current`）：
   - 先过 `render_gate.py`、`film.py verify`（含 `lookdev --verify`）；Remotion 工程经外部运行壳渲染动效段并过四道门禁；深色与浅色底图的字幕安全区统一由前置 `check_visual_quality.py` 的 `Q3_SAFEZONE` 几何门禁把关；
   - **实测时间轴 `0.10s` 熔断（渲染/封装前）**：工程已在第 5 步渲染 `edit/_engineering/cut.mp4` 后应立即以 `--time-source measured` 重建字幕与 `timeline.json`。若交付时 `edit/edl.json` 存在而 `timeline.json` 仍标 `projected`：当实测与预演总长偏差 `≤ 0.10s` 时，`deliver.py` 自动保留已审 `edit/captions_article.txt` 原文并运行 `srt_export.py`（`--prepare --force-prepare --time-source measured` → `--lock` → `--build`）与 `timeline_derive.py` + `--check` 升级为 `measured`；偏差 `> 0.10s` 或缺少实测记录时硬拒绝并提前阻断渲染与打包；
   - 默认音频拾取优先 **Voice Polish** 主产物（`edit/_engineering/voice_polish.wav` → `edit/voice_polish.wav`），再回退 `edit/_engineering/review_audio.m4a`；
   - 由 `helpers/frame.py resolve` 读取权威画框尺寸与人物孔位，按 `storyboard.json` 分流拼接：纯 `footage` 与 `screen-demo` 由 FFmpeg 直接从高清母版裁切（`screen-demo` 保留清晰文字保护），与动效渲染段毫秒级拼合；
   - 有真人口播与画面层时默认 **`--mode split` 纯 3 件套分轨交付**（声音双轨归属与响度标准见 [captions-and-audio.md](captions-and-audio.md)）：
     1. `<片名>_人物成片.mp4`：优先无损流式复用高码率 `edit/cut.mp4` + **Voice Polish** 纯净人声；
     2. `<片名>_画面成片.mp4`：存在 **Visual Soundscape**（`edit/_engineering/soundscape.wav` 或 `--visual-audio`）时通过 `-c:v copy` 无损内封进画面成片；无声景需求时合法保持 0 音轨（仅当显式传入 `--export-soundscape-wav` 时才额外输出 `<片名>_画面音效轨.wav`）；
     3. `<片名>_字幕.srt`：自动调用 `export_deliverables.fix_srt_gaps` 修正导入空隙 `≥30ms`；
   - 需要单视频合流预览时加 **`--composite`**（按 `frame.py resolve` 的 `personSlot` 等比 cover 居中裁切合成）；纯画面 + 旁白加 `--no-person`；仅底座剪口播按单轨人物成片 + 字幕交付；`--burn-subtitles` 在编码前强制查 `libass`；
2. `verify_delivery.py`（按路径无关的规范 EDL 指纹匹配 `segment_durations.json`，向后兼容旧字节哈希）输出严格判据与 `<成品>/<片名>_核验报告.json`（含 `delivery_mode` 与 `deliverables` 分轨清单；严禁顶层退出码 0 而 `delivery_verdict.ok=false`）；
3. **`state_fingerprint.py capture <project>`** 在交付档案固化本轮实际使用的最新源码指纹；发送前再跑 `verify` 确认不过期。

### 分轨命名与交付边界（切勿混淆）

- **`deliver.py` 分轨交付**（默认 `--mode split` 纯三件套）：`<片名>_人物成片.mp4`（仅 Voice Polish 人声）· `<片名>_画面成片.mp4`（存在声景时含无损内封声景，无声景需求时 0 音轨；仅加 `--export-soundscape-wav` 才额外导出 `<片名>_画面音效轨.wav`）· `<片名>_字幕.srt`（导入空隙已修正）；显式加 `--composite` 才出单轨 `<片名>_成片.mp4`。
- **明确不包含 `.fcpxml` / 剪映草稿生成**：基于实测剪映专业版 Mac 11.6+ 本地草稿加密与三轨导入限制，本 Skill 不生成剪映草稿或 FCPXML 文件。

### 成片二次剪：`edit/cut-map.json`（例外路径）

默认不建议渲染后二次剪成片；若确需从成片剪停顿（静音窗复用 `_silence.py` 判据），必须声明 `edit/cut-map.json`（`version`、`masterDuration`、`cuts`、`srt`），由 `helpers/_internal/_cutmap.py::remap_cue()` 按单调分段函数 `t' = t - 已剪时长(t)` 整体重算（严禁边遍历边修改导致 3.2s 累加偏移，#78）；`verify_delivery.py` 会按 ±20ms 逐条对齐核验，缺声明而时长短 >0.5s 直接拒收。
