# 画面体检、活舞台契约与渲染规范（`visual-checks.md`）

> 什么时候读：构建工程态审阅前（活舞台自检）、运行 `helpers/check_visual.py` 或执行 Remotion 四道门禁时读本页。Remotion 详情见 [remotion-engine.md](remotion-engine.md)，命令列表见 [tools.md](tools.md)。

## 1. 统一画面体检与 Remotion 四道门禁

> 日常自检与问题定位遵循「环境与静态先过，运行态与静帧随后，局部失败修对应 owner，禁止拿一次静态绿灯代替全部核验」。画框与人物/字幕安全区几何统一由 `helpers/frame.py resolve` 解析。

### Remotion 4 默认引擎门禁（`helpers/check_visual.py` + `helpers/_internal/remotion_gates.py`）

- **统一默认体检**：对 Remotion 工程运行 `helpers/check_visual.py "<project>"` 默认串联结构/活舞台检查、`typecheck`、`sync` 与视觉质量门禁（`--only quality` 覆盖字号、安全区与实机录屏边界）。
- **四道确定性门禁细则**（`typecheck`、`sync`、`stills` 与交付成片核验）及 `helpers/remotion_runtime.py doctor` 外部运行壳规范唯一定义在 [remotion-engine.md](remotion-engine.md)「5. Remotion 四道确定性质量门禁」。

### 通用画质与安全区检查（`helpers/check_visual.py`）

- **构建期画质与按档门禁**（`helpers/check_visual.py --only quality` / `_internal/check_visual_quality.py`）：按 `storyboard.json` 分段类型与 `frame.py` 几何真源核查：
  - `logic-diagram` / `theory-board` / `model`：拦短边 1080 基准下 `<32px` 字号、连续静止 `>6–8s`、侵入人物位或字幕安全区（已正确累加祖先容器定位偏移，消除圆形及局部装饰图元安全区误报）、Canvas/SVG 标签越界裁切（标 `data-role="background"` 的装饰层除外）、无 `filterUnits="userSpaceOnUse"` 的横竖矢量滤镜线、未注册外部字体与跨章残留元素；
  - `talk-only`：豁免字号与静止检查；
  - `demo-footage` / `screen-demo`：豁免 `<32px` 界面小字与静止时长告警，改为强查原录屏在资源资产目录外存在、入出点未越界、无全黑帧且显示区不侵入人物位与字幕区。
- **统一画面与门禁**：`helpers/check_visual.py` 串联 `check_live_stage.py`、`remotion_gates.py` 与 `check_visual_quality.py`；文字筛查与成片校验由 `check_screen_text.py` 与 `verify_delivery.py` 负责。

## 2. 活舞台契约（工程审阅能播的前提）

- **Remotion 4 `{kw: 1}` 活舞台桥（默认）**：协议与增量服务细则见 [remotion-engine.md](remotion-engine.md)「4. 零渲染 `{kw: 1}` 活舞台桥（Live Stage Bridge）」；`check_live_stage.py` 自动校验 `Root.tsx`、`index.ts`、项目内零 `node_modules` 与外部运行壳就绪度；`remotion_stage.py` 使用单实例进程锁与 30 分钟空闲自动退出。
- **Bento Studio 模板护栏（`check_review_template.py --prove`）**：守卫 `cut-workbench-template.html` 与 `review-page-template.html` 的 D1 授权信封独立性、D2/D3 控件、三级同心圆角、五级字阶、零工程术语及双宿主暗色主题透传。

### 运行时播放判据：`check_review_playable.py`

`review.py` 在构建后自动拉起宿主并调用 Playwright 实测四件事（退 1 则阻塞交付给作者）：
1. 页面挂上播放通道（Remotion 活舞台 / 合成成片 / 人物轨）并报通道；
2. 实测时间轴真实时长 `> 0` 与已渲染元素（不轻信静态声明）；
3. 能 seek 到 beat 起点拿到非空渲染画面；
4. 两路核查有声且未静音（页面通道或舞台内音轨）。

## 3. 合成事实契约（兼容历史与上游 `design_direction`）

当老项目或 `planners-board` 随包写入 `design_direction.md` JSON 块 / `grouping.json` 单屏覆盖时，跨 Skill 共用三个字段名（优先级：`单屏 grouping.json > 整片 design_direction.md > 默认`）：

| 键 | 取值 | 默认 | 含义与落点 |
|---|---|---|---|
| `composite` | `"replace"` / `"over-person"` | `"replace"` | `replace` 走满屏不透明（`opaque`）；`over-person` 走透明叠加（`alpha`） |
| `personWindow` | `{"x":int,"y":int,"w":int,"h":int}` | 无 | 页面坐标下的人物避让矩形 |
| `captionSafe` | `{"x":int,"y":int,"w":int,"h":int}` | 无 | 页面坐标下的字幕安全区 |

## 4. 交付态渲染规范

只有在**作者明确出片 + 过 `render_gate.py`** 后才执行交付编码：
- **Remotion 4 默认渲染**：由 `deliver.py --render` 调用外部运行壳与四道门禁串联校验并输出高码率分段视频（先写本地 `/tmp` 再移入目标目录，规避云盘同步盘故障，[GOTCHAS.md](../GOTCHAS.md) #52）。工程/预览阶段默认启用 Apple Silicon 硬件编码（失败时自动降级软件编码），正式交付保持高画质软件编码。

## 5. 自绘逐帧视觉腿规范（代码直出帧管线）

不走 Remotion / 网页渲染、改用代码逐帧绘图输出独立无声视觉腿（多腿同步）时：
1. **帧数是硬合同**：每 `slot` 帧数 = `实测时长 × fps` 取整，求和精确等于参考腿总帧数；内容可改、帧数与槽内切点不可变。
2. **一致参数 + `-c copy`**：所有 slot 锁定完全一致的 codec / profile / 分辨率 / `pix_fmt` / `fps` / `time_base` / 无音轨 / `+faststart`，最后按 concat demuxer `-c copy` 合并。
3. **性能配方（百帧/秒级）**：低逻辑分辨率绘图 → 直接管道 `rawvideo rgb24` 喂给 ffmpeg `-vf scale=W:H:flags=neighbor`（禁写盘逐帧 PNG）；静态背景每镜缓存一次；每镜 ≤3–5 个活动元素；参数化复用角色/调色盘；重跑资产校对哈希。
4. **安全区与返修**：事先程序化扫描字幕带的有色相像素占比；按**时间重叠最多**（非 cue 起点）往每屏绑定字幕防 `0.03s` 舍入边界错位；支持 `--qc t1,t2` 抽帧验证；返修复用原 slot 子代理，最后人眼核查首中尾关键帧。
