# 统一执行分镜与 Remotion 场景制作（`visual-grammar.md`）

> 什么时候读：`能力组合`包含 `motion`（做动效）或 `screen-demo`（实机录屏），从 `storyboard.json` 分镜到编写 `remotion/src/` 全程读本页。`能力组合`总览见 [SKILL.md](../SKILL.md)，阶段要求见 [stages.md](stages.md)，Remotion 引擎细则与四道门禁见 [remotion-engine.md](remotion-engine.md)，命令见 [tools.md](tools.md)。

## 1. 创作主线与方案边界

接手时分清三层：**已锁定**（核心意思、真实证据、作者明确动作与固定字句，直接继承）、**可设计**（信息分组、空间结构、镜头与动效节奏，Craft 主动设计更好方案）、**需回谈**（改动主张、丢信息、要求重录或与明确决定冲突时单独回问作者）。

每个关键场景在 `production-plan.md` 写明四件事：**起始画面 → 发生什么变化 → 结束画面与停留 → 口播触发句（精确 cue/词位）**，再派生时间。同一视觉空间或模型可跨多个 Beat 延续（相邻 clip 保持连续状态、各自保留独立 `screen_id`/`beat_id`），不在方向未定时全片精渲。

## 2. 统一执行分镜 `storyboard.json`：`film.py`

> **核心不变量**：`storyboard.json`（`version: "storyboard/3"`）是下游执行、按段分流拼合、混剪按镜局部渲染与声景卡点的**唯一机器真源**。静态参考图/关键帧仅提取配色、比例与造型风格参考，不作逐元素搬运。

```bash
python3 "<craft>/helpers/film.py" init    "<project>" [--overwrite]
python3 "<craft>/helpers/film.py" verify  "<project>" [--json]
python3 "<craft>/helpers/film.py" summary "<project>" [--out "<overview.md>"]
python3 "<craft>/helpers/film.py" proxy   "<project>" [--json]
```

- **分镜段类型与引擎分流**（同一条实测`统一时间轴`自由混排，人物保持独立一轨）：
  1. `talk-only`（只看人留白）：故事引入、观点铺垫、金句与过渡；保留干净人物景别。
  2. `footage` / `video`（实拍/广告切片）：`engine: "ffmpeg-cut"`；审阅挂轻代理进`实时预览桥`，交付由 `deliver.py` 直切高清母版（素材清单与 5 秒防重见 [montage-route.md](montage-route.md)）。
  3. `motion` / `model`（思维模型动效）：`engine: "remotion"`；无现成静态参考页时，构建随口播推进持续演化的单一空间概念模型与结构关系动画（卡片边框颜色与材质由当前`风格卡（Style Card）`自定，顶部仅留极简几何装饰；概念模型遵循 [author-spec.md](author-spec.md) G04 纯结构原则）。
  4. `card-deck` / `xhs`（3D 卡片组）：`engine: "remotion"`；同步声明 `soundCues` 驱动 [captions-and-audio.md](captions-and-audio.md) 中的 `sound_design.py` Visual Soundscape 起伏配音。
  5. `screen-demo`（实机演示录屏）：`engine: "ffmpeg-cut"`；审阅期跑 `film.py proxy` 在 `review/demo_proxies/` 生成低码率代理进`实时预览桥`（原录屏放在项目素材区，不放进 `remotion/public/assets/`），交付期 `deliver.py` 按 `demo.source` + `inSec/outSec/speed` 直切高清原录屏。
- **样帧方向对齐与`视觉自检（Visual QA）`**：首次探索全新风格时可先导出单张样帧对齐方向，不设阻塞门禁；动效编写完成后通过 `check_visual.py` 确定性二元门禁（含 `Q_FONT_GLYPH_COVERAGE`）及自动生成的安全区联系表（`edit/_engineering/stills/contact_sheet.jpg`）完成多模态`视觉自检（Visual QA）`。
- **人读概览同源派生**：跑 `film.py summary` 从 `storyboard.json` 确定性生成 `edit/storyboard-overview.md`，避免图文两张皮。

## 3. 画框几何唯一真源（`frame.py resolve`）

所有 `remotion/src/` 一律从唯一几何真源读取坐标，不手算或硬编码默认画幅像素或人物栏宽度：

```bash
python3 "<craft>/helpers/frame.py" resolve "<project>" --json
```

`frame.py resolve` 从声明式预设（`assets/frames/*.json`）与项目 `frame.json` 覆写解析当前项目的 `canvas`（`width`、`height`、`fps`）、`personSlot`、`captionSafe`、`stageArea` 与 `bgColor`（兼容 16:9 横屏、9:16 竖屏与自定义预设）：
- **人物区**（`personSlot`）：画面主体与文本避开该区域；
- **字幕安全区**（`captionSafe`）：只放字幕与微字页脚，不放主体；
- **画面安全区**（`stageArea`）：其余舞台矩形范围，供卡片、思维模型与代理视频落位；
- **两种合法形态**：① **合成层**（舞台内按 `personSlot` 预留人物孔位并由 `deliver.py` 合流）；② **仅画面层**（只绘画面，交付阶段由 `deliver.py` 按 `frame.py` 几何与 `storyboard.json` 分段拼合并贴回人物轨）。

### 四类画面语法与强调体系

在同一个画面内先选定表达语法，不混用多套逻辑：
1. **镜头语法**（讲结构关系）：单机位在一块整板上推拉摇移；**板宽 ≤ 舞台宽 / 1.15**（防止 1.1x 推镜切边）。
2. **抽卡语法**（讲逐条展开）：局部卡抽至正中放大、背景压暗后躺（`rotateX`）、答案按口播擦出后缩回原位；缩回前把原板上对应层的文本同步写到终态。
3. **固定槽位 + 单套字级**：「说一点出一点」直接在最终坐标显形，不靠动态居中造成文字跳移；全板除刻意分层外共用一套字号/字重/字距，改动前后跑 `helpers/check_visual.py` 并通过安全区联系表完成`视觉自检（Visual QA）`。
4. **口播/演示窗口**：无口播纯画面/录屏演示窗口在 `production-plan.md` 与 EDL 以 `speechless: true` 单独留窗，不硬凑伪字幕。

## 4. Remotion 4 场景写作补充硬规

引擎目录、`共享 Remotion 运行环境`、无状态纯帧函数、字体 `delayRender` 加载与四道门禁唯一定义在 [remotion-engine.md](remotion-engine.md)；连续素材贯穿与防黑帧守卫唯一定义在 [visual-checks.md](visual-checks.md)「4. 交付态渲染规范与防黑帧守卫」。编写 `<project>/remotion/src/` 时额外落实三条场景工艺规则：

- **多轮循环压平为单一平铺步序**：两轮及以上翻页/轮播动效使用单一平铺索引 `s`，显式展示 `s % N` 并压下 `(s - 1) % N`，不依赖上一轮嵌套循环的残留清理；验收时抽查第二轮与最后一轮静帧（不只看首中尾）。
- **资产清单从真实目录枚举**：批量缩略图或卡片清单通过读取真实文件目录（`glob`）生成，不手写推测文件名模板，并目视检查 `stills` 确认每一格有真实内容。
- **中英文混排文字防折行宽距估算与全字集字体**：排布文本框宽度时按汉字 `1.0em`、英文/数字/空格约 `0.5–0.55em`、中点 `·` 与 `%` 约 `0.62–1.0em` 预留 ≥8% 余量；外链中文字体一律使用全字集（存放约定见 [intake-and-frames.md](intake-and-frames.md)，由 `Q_FONT_GLYPH_COVERAGE` 门禁校验），再结合 `stills` 产出的 `contact_sheet.jpg` 完成`视觉自检（Visual QA）`核对折行、留白与对比度。

## 5. SVG 预埋子件微动效契约（可选）

当原 SVG 或分镜包显式使用 `data-step`、`data-anim`、语义子类名（`.anim-stroke`、`pathLength="1"`、`.anim-endpoint`、`.anim-card`、`.anim-shadow`、`.anim-tape`、`.wipe-bar`、`.anim-fill`、`.anim-wall`、`.slot-left/.slot-core/.slot-right`、`.anim-badge`、`.anim-stamp`、`.anim-paper`、`.anim-target/.anim-expand`、`.anim-count` 等）时：

- **锚点层与步进层分离**：`<g id="{page_key}-anchor" data-role="anchor">` 放全程静止骨架；`<g id="{page_key}-step-N" data-step="N" data-anim="...">` 放分步子件；全片内联 id 带 `{page_key}-` 前缀防冲突。
- **复合子件连锁**：每组含 2–3 层子件（如 `draw-stroke` 先画开放 `<path class="anim-stroke" pathLength="1">` 再弹簧弹出末端卡片；`polaroid-slap` 先落相纸同步收阴影最后抹胶带；`cursor-wipe` / `meter-halt` / `slot-push` / `stagger-cards` / `stamp-in` / `paper-unroll` / `cursor-click` / `number-ticker` / `card-expand` / `spotlight-sweep`）。
- **时钟所有权边界**：在 Remotion 场景中按 `useCurrentFrame()` / `evolvePath()` / `spring()` 映射分步子件；有侧栏人物孔位时从 `frame.py resolve` 读取人物区宽度边界，防止元素侵入人物区。
