# 画面体检、实时预览契约与渲染规范（`visual-checks.md`）

> 什么时候读：构建工程态审阅前（实时预览自检）、运行 `helpers/check_visual.py` 或执行 Remotion 四道门禁时读本页。Remotion 详情见 [remotion-engine.md](remotion-engine.md)，命令列表见 [tools.md](tools.md)。

## 1. 薄内核确定性画面体检与多模态`视觉自检（Visual QA）`

> 程序与多模态代理职责分界（见 ADR-0005）：程序层只守 100% 确定性的二元事实与数学不变量；构图留白、字号观感、安全区避让、画面质感与屏幕文案语境统一交由多模态代理看联系表完成`视觉自检（Visual QA）`。画框与人物/字幕安全区几何及 `bgColor` 统一由 `helpers/frame.py resolve` 从声明式预设解析。

### 统一确定性画面体检（`helpers/check_visual.py`）

运行 `helpers/check_visual.py "<project>"` 默认串联四项确定性检查（也支持 `--only {live-stage|typecheck|sync|quality|stills}`）：

- **`live-stage`（`check_live_stage.py`）**：核查 `Root.tsx`、`index.ts`、项目内零 `node_modules` 与`共享 Remotion 运行环境`就绪度；
- **`typecheck` & `sync`（`remotion_gates.py`）**：`tsc --noEmit` 零容差类型编译与 `storyboard.json` 0 帧对账（细则唯一定义在 [remotion-engine.md](remotion-engine.md)「5. Remotion 四道确定性质量门禁」）；
- **`quality`（`check_visual_quality.py`）—— 仅守确定性二元事实**：
  - **外链字体实存与字形全覆盖**：拦截缺失字体文件（`Q5_FONT_MISSING_FILE`）、未注册自定义字体（`Q5_UNREGISTERED_FONT`）以及 **`Q_FONT_GLYPH_COVERAGE`**——静态扫描动效源码全部非 ASCII 文本字符（剔除注释），解析声明字体文件的 `cmap` 表，任一源码字符不被已声明字体覆盖即列出缺失字符与字体路径并阻断，从根源拦截子集残缺字体导致的混字回退（全字集共享字体约定见 [intake-and-frames.md](intake-and-frames.md)）；
  - **`screen-demo` / `demo-footage` 资产边界**：强查原录屏位于静态资产目录之外（`DEMO_IN_ASSETS`）、来源实存可读（`DEMO_SOURCE` / `DEMO_MISSING` / `DEMO_UNREADABLE`）、入出点不越界（`DEMO_RANGE`）、非全黑帧（`DEMO_BLACK_FRAME`）及声明式 `demo.box` 不侵入人物孔位或字幕安全区（`DEMO_SAFEZONE`）；
  - **零误报边界**：对合法嵌套 SVG 变换、动效字号排版与正常中文剪辑/业务用词不作源码正则猜测或黑名单拦截。

### 安全区联系表与多模态`视觉自检（Visual QA）`

- **构建期联系表（`stills`）**：`helpers/check_visual.py "<project>" --only stills`（以及 `deliver.py --render` 前置）在抽取动效中段 PNG 静帧后，自动拼接输出 **`edit/_engineering/stills/contact_sheet.jpg`**，并在每格叠画半透明人物孔位、字幕安全区、内缩主舞台参考线与镜头标识/时间码；
- **交付验收联系表（`deliver`）**：`helpers/deliver.py` 在成片封装完成后，自动从最终交付画面均匀抽取 8 帧并叠画安全区参考线，输出 **`edit/_engineering/delivery_contact_sheet.jpg`**；
- **多模态自检闭环**：代理直接读取 `contact_sheet.jpg` / `delivery_contact_sheet.jpg`，逐格核验遮挡、上下呼吸留白、字体视觉一致性、纯结构表达（G04）及所属风格约定（见 [style-spec.md](style-spec.md)），发现视觉缺陷直接改源重验。成片物理核验由 `verify_delivery.py` 负责。

## 2. 实时预览契约（工程审阅能播的前提）

- **Remotion 4 `实时预览桥`**：协议与增量服务细则见 [remotion-engine.md](remotion-engine.md)「4. 零渲染实时预览桥」；`check_live_stage.py` 自动校验 `Root.tsx`、`index.ts`、项目内零 `node_modules` 与`共享 Remotion 运行环境`就绪度；`remotion_stage.py` 使用单实例进程锁与 30 分钟空闲自动退出，复用已有活跃端口完成热重构时同步将最新 `sourceHash`、时长与总帧数原子写回工程状态文件。
- **门禁自测（注入缺陷验证拦截）**：`check_review_template.py --prove` 通过注入缺陷验证 `cut-workbench-template.html` 与 `review-page-template.html` 的导出授权分离、控件完整性、三级同心圆角、五级字阶、零工程术语及双宿主暗色主题透传门禁都能真实拦截。

### 运行时播放判据：`check_review_playable.py`

`review.py` 在构建后自动拉起宿主并调用 Playwright 实测四件事（退 1 则阻塞交付给作者）：
1. 页面挂上播放通道（Remotion 实时预览 / 合成成片 / 人物轨）并报通道；
2. 实测时间轴真实时长 `> 0` 与已渲染元素；
3. 能 seek 到 beat 起点拿到非空渲染画面；
4. 两路核查有声且未静音（页面通道或舞台内音轨）。

## 3. 合成事实契约（兼容上游 `design_direction`）

当历史存量项目在 `design_direction.md` JSON 块 / `grouping.json` 写入单屏覆盖时，共用三个字段名（优先级：`单屏 grouping.json > 整片 design_direction.md > 默认`）：

| 键 | 取值 | 默认 | 含义与落点 |
|---|---|---|---|
| `composite` | `"replace"` / `"over-person"` | `"replace"` | `replace` 走满屏不透明（`opaque`）；`over-person` 走透明叠加（`alpha`） |
| `personWindow` | `{"x":int,"y":int,"w":int,"h":int}` | 无 | 页面坐标下的人物避让矩形 |
| `captionSafe` | `{"x":int,"y":int,"w":int,"h":int}` | 无 | 页面坐标下的字幕安全区 |

## 4. 交付态渲染规范与防黑帧守卫

只有在作者明确出片并通过 `render_gate.py`（见 [review-and-delivery.md](review-and-delivery.md)）后才执行交付编码：
- **先写本地 `/tmp` 再原子移入云同步盘**：凡是耗时编码、关键帧抽取、转码或成片渲染，一律先写本地系统临时目录 `/tmp`，校验非空有效后再原子移入 OneDrive 等云同步目录（避免云盘同步超时产出 0 字节文件）；在云同步盘新建目录后立即复查可见性。
- **编码器策略与按镜局部渲染缓存**：Remotion 4 由 `deliver.py --render` 调用`共享 Remotion 运行环境`与确定性门禁输出高码率分段视频——混剪分镜（实拍直切 + 原生动效）仅对 `remotion` 镜头区间执行按镜局部渲染并按内容指纹缓存复用，纯动效全片直出主组合；填充底色统一透传自 `frame.py resolve` 的 `bgColor`；工程预览默认启用 Apple Silicon 硬件编码（失败时自动降级软件编码），正式交付保持高画质软件编码。
- **连续素材贯穿防黑帧**：对录屏、长镜头等连续素材，使用一条贯穿全片的媒体 clip，让上层不透明画面自然遮盖窗口，避免按步骤切分在 0.2–0.7s cue 间隙露出黑洞。交付由 `verify_delivery.py --max-black`（默认累计纯黑预算 2.0s）拦截异常黑段，并区分源素材本身暗场与本应有画面的黑洞。

## 5. 自绘逐帧视觉腿规范（代码直出帧管线）

不走 Remotion / 网页渲染、改用代码逐帧绘图输出独立无声视觉腿（多腿同步）时：
1. **帧数是硬合同**：每 `slot` 帧数 = `实测时长 × fps` 取整，求和精确等于参考腿总帧数；内容可改、帧数与槽内切点不可变。
2. **一致参数 + `-c copy`**：所有 slot 锁定完全一致的 codec / profile / 分辨率 / `pix_fmt` / `fps` / `time_base` / 无音轨 / `+faststart`，最后按 concat demuxer `-c copy` 合并。
3. **性能配方（百帧/秒级）**：低逻辑分辨率绘图 → 直接管道 `rawvideo rgb24` 喂给 ffmpeg `-vf scale=W:H:flags=neighbor`（不落盘逐帧 PNG）；静态背景每镜缓存一次；每镜 ≤3–5 个活动元素；参数化复用角色/调色盘；重跑资产校对哈希。
4. **安全区与返修**：事先程序化扫描字幕带的有色相像素占比；按**时间重叠最多**（非 cue 起点）往每屏绑定字幕防 `0.03s` 舍入边界错位；支持 `--qc t1,t2` 抽帧验证；返修复用原 slot 子代理，最后人眼核查首中尾关键帧。
