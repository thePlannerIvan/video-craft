# 接入、交接、素材定位与画框规格（`intake-and-frames.md`）

> 什么时候读：第 1–2 步接手新项目、恢复旧项目、做版式/画框（`frame`），或判断真实素材与表现载体时读本页。阶段完成标准见 [stages.md](stages.md)，命令语法见 [tools.md](tools.md)。

## 1. 接手与版本依据

读取上游 `handoff-context.md`（或 `_idea/brief.md`）、`deliverable/script.md`、`visual-brief.md` 与真实素材。已有 Story 的同名交付可直接接收，不重跑前置调研。对比既有 `edit/project.md`，把本轮目标、来源与替代关系记在最前。

接手后按 [author-spec.md](author-spec.md) 运行风格库解析器（解析`风格卡（Style Card）`的 `style.md`、`palette`、`anchors`、`patterns`、可选画框建议与全局视觉/口播底线；未挂载时自动回退开源六套风格基准，不锁死`能力组合`与独立`画框`）：

```bash
python3 "<craft>/helpers/_internal/resolve_vault.py" --style "<style_id>" [--frame "<frame_id>"]
```

按 [SKILL.md](../SKILL.md) 的`能力组合`总览确认本项目的 **`capabilities`**（底座 `剪口播` + 可选 `footage` / `motion` / `screen-demo`）与 **`frame`**（由 `helpers/frame.py resolve` 从声明式预设与项目覆写解析），写入 `edit/project.md` 与 `production-plan.md`。开启 `motion` 时不再导入跨仓静态 SVG 幻灯片，统一按 [visual-grammar.md](visual-grammar.md) 在 Remotion 4 中编写原生思维模型动效（首次探索全新风格时可先导出单张样帧对齐方向，不设阻塞门禁；外部参考图像或锚点截图仅用于提取配色、比例与材质秩序）。

## 2. 上游交接、未录音预演与对齐边界

**没有音频也要完成接入**：产出 `edit/project.md`、`production-plan.md`（逐 Beat 列声音来源、画面过程、必要动作、素材与缺口、预计时长及估计依据、转场关系）、代表切片 `previs/`（标 `planned`）及录制分工空间；暂缓依赖真音频的转写/EDL/逐字审阅，不造假转写。录音到位后保留视觉设计，回第 3 步按 [visual-timeline.md](visual-timeline.md) 重绑时间。

已有剪定录音后：
- EDL 路径使用 `helpers/timeline_derive.py <edit> --grouping <project>/timeline/grouping.json` 派生`统一时间轴`；
- 外部音频 + SRT 使用 `helpers/_internal/import_srt_timeline.py` 标 `srt-import`，不冒充 `measured`；
- 每个视觉 Step 只引用一个 `sourceBlueprintId`/`screenId`；无口播演示窗口以独立 `speechless: true` 无口播视觉槽承载，写在 `production-plan.md`、`grouping.json` 与 `storyboard.json`，不伪造字幕 cue；
- 口播删改或漏句回内容讨论，时长冲突可通过留白、演示长度、取舍或局部重录解决，不为迁就估时强行加速原声。

## 3. 素材真实与表现能力导航

### 素材真实与表达形态

| 当前责任 | 合适的来源与处理 |
|---|---|
| 展示真实界面、数据、产物或操作 | 查原始素材；无法获取时忠实复刻并显式标 `replica`，不冒充 `original` 实录 |
| 解释关系、变化、系统、数量 | 基于真实数据与语义设计图形、模型或动画；有截图也可抽象解释 |
| 创造情绪、隐喻或视觉体验 | 可用创作/生成素材（`generated`），标明创作身份，不当真实事件证据 |
| 既要证据又要理解 | 原物 → 局部提取/模型（`schematic`） → 变化 → 回到原物 |

采集真实操作录屏须读取连续帧区间，确保界面小字在成片分辨率可读；按隐私规范脱敏，缺素材直接指出。素材身份统一记在 `production-plan.md`（`original` / `replica` / `schematic` / `generated`），不另造素材总账；所有资源使用项目内路径，保持原始宽高比，画面不夹带制作备注。

### 表现能力有限检索

先写清观众应经历的变化，再挑选最匹配的表现机制（通常每片只用 1–2 类核心能力，同类段落复用同一视觉语言；Remotion 创作心法与组件规范见 [remotion-engine.md](remotion-engine.md)）：

- **证据与实操**：实操录屏局部聚焦、前后对比、原物↔模型往返；
- **差异与规模**：同位对比、遮罩揭示、差值变化、数据驱动分布（数据关系基于真实事实）；
- **流程与关系**：状态推进、路径追踪、同一场景内渐进改变关系；
- **氛围与声音**：声音双轨规范见 [captions-and-audio.md](captions-and-audio.md)（人声润色 `audio_mix.py`、画面声景 `sound_design.py`），如需背景配乐直接接入项目内授权音频素材；
- **静态阅读**：清晰排版与留白停留即可，静止可以是有意设计；
- **主动效运行时**：统一采用 **Remotion 4**（`共享 Remotion 运行环境`与门禁见 [remotion-engine.md](remotion-engine.md)）。

## 4. 版式 / 画框规格（`frame.py`，独立横切层）

> 适用条件：任何`能力组合`（`footage` / `motion` / `screen-demo`）需要横/竖屏版式或人物孔位约束时使用，与画面模块及风格彼此独立。

### 从参考页到唯一几何真源

1. **读秩序不抄排版**：提取线宽、留白比例、字体族、字重与用色比例（如纯黑 1px 线 + `#0B0B0C`/`#121214`/`#F3F3F3` + 无序号/页码）。
2. **token 进 `frame.json` 与 `production-plan.md`**：不散落在脚本里。
3. **`helpers/frame.py resolve` 出唯一几何真源解析**（含精确最大不相交子矩形 `stageArea` 计算；落位比例适配复用 `helpers/_internal/_geometry.py::fit_in_band()`）：

```bash
python3 "<craft>/helpers/frame.py" resolve "<project>" [--tokens "<frame.json>"] [--json]
```

- **声明式画框预设与 `bgColor` 透传**：`resolve` 读取内置声明式预设目录 `assets/frames/*.json`（含竖屏舒适上下呼吸安全带、人物孔位、字幕安全区与默认填充底色 `bgColor`，缺省回退 `#0A0B0E`）并与项目级 `frame.json` 合并（按目标画布等比缩放预设参考坐标，项目显式字段优先覆写）；内核删除所有按预设名称硬编码坐标的特判，仅守「舞台严格位于画布内部且与 `personSlot`、`captionSafe` 不相交」普世不变量。解析结果（`canvas`、`personSlot`、`captionSafe`、`stageArea`、`bgColor`）供 Remotion 场景、录屏裁切、`check_visual.py`、`deliver.py`（纯口播黑底、实拍安全带铺底与缩放补边统一消费 `bgColor`）与`审阅面（Review Surface）`同源读取。
- **全字集开源中文字体共享约定**：开源全字集中文字体（如完整思源黑体 / Noto Sans CJK SC）统一存放于项目与 git 仓库之外的本机用户级共享缓存（`~/.cache/video-craft/fonts/`）或私有风格库字体目录（`global/fonts/`），项目按需引用，严禁将仅含数百字的子集残缺字体拷贝进单条视频项目；Remotion 外链字体在渲染前由 `check_visual.py` 的 `Q_FONT_GLYPH_COVERAGE`（`cmap` 全覆盖）门禁确定性拦截缺字。
- **系统字体回退与符号防缺字**：系统无外链字体时的回退顺序为 `Hiragino Sans GB` → `STHeiti Medium` → `Songti`（全无则报错退出）。`Hiragino Sans GB` 不含 `✓ ✔ ✗ ✘ ✕ ☑`（会渲染成豆腐块 notdef），对勾与叉号请使用实存字形 **`√`（`U+221A`）与 `×`（`U+00D7`）**。
- **画框预设查询**：所有横/竖屏内置画框参数以 `assets/frames/*.json`、`python3 "<craft>/helpers/frame.py" resolve --help` 与项目 `frame.json` 为唯一真源，不在文档中硬编码固定像素坐标；装饰元素与低分素材比例统一围绕 `resolve` 返回的 `personSlot`、`captionSafe`、`stageArea` 落位。
