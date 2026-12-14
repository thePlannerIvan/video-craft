# Remotion 4 主动效引擎、共享运行环境与四道门禁（`remotion-engine.md`）

> 什么时候读：开启 `motion`（做动效）编写原生 Remotion 4 场景时读本页。`能力组合`总览见 [SKILL.md](../SKILL.md)，阶段顺序见 [stages.md](stages.md)，命令语法见 [tools.md](tools.md)。

## 1. 引擎定位与工程目录约定

**Remotion 4** 是所有 `motion` 项目的唯一主动效引擎，由 `helpers/_internal/remotion_stage.py::detect_motion_engine()` 检测 `<project>/remotion/src/Root.*` 或 `storyboard.json` 的 `remotionDir`。

新建 Remotion 源码工程只存放轻量源码与少量静态引用资产，**项目目录内保持零 `node_modules`**：

```text
<project>/remotion/
├── src/
│   ├── index.ts          # registerRoot(RemotionRoot)
│   ├── Root.tsx          # <Composition id=... width/height/fps/durationInFrames />
│   ├── MainComposition.tsx
│   ├── scenes/           # 或 acts/，按 storyboard.json 分镜切分
│   ├── components/       # 复用卡片、光标、背景与交互组件
│   ├── utils/            # 弹簧配置、贝塞尔轨迹、音频频谱辅助
│   └── data/             # anchors / 时序常量（与 timeline.json 对齐）
├── public/assets/        # 全字集开源字体（优先复用共享缓存 ~/.cache/video-craft/fonts/ 或私有库 global/fonts/，严禁拷入缺字子集字体）、必要音频与真图标/小图（大录屏放素材目录）
└── tsconfig.json         # 可选工程配置（编译依赖由共享 Remotion 运行环境注入）
```

## 2. 共享 Remotion 运行环境

前端依赖统一托管在云盘与视频项目仓之外的共享缓存目录，解析优先级：
1. `$VIDEO_CRAFT_REMOTION_HOME`（显式环境变量覆写）；
2. `$XDG_CACHE_HOME/video-craft/remotion-runtime/`（若设 `XDG_CACHE_HOME`）；
3. `~/.cache/video-craft/remotion-runtime/`（默认路径）。

```bash
python3 "<craft>/helpers/remotion_runtime.py" setup [--runtime-home <dir>] [--download-browser] [--skip-browser] [--force] [--json]
python3 "<craft>/helpers/remotion_runtime.py" doctor [--runtime-home <dir>] [--json]
python3 "<craft>/helpers/remotion_runtime.py" path [--runtime-home <dir>]
```

- `setup` 幂等锁版本安装 `remotion`、`@remotion/cli`、`@remotion/player`、`@remotion/media-utils`、`@remotion/paths`、`@remotion/noise`、`@remotion/transitions`、React 18、esbuild、TypeScript、`lucide-react`；浏览器优先自动复用本机 Chrome/Chromium 或 `$REMOTION_BROWSER_EXECUTABLE`，未检测到或显式传入 `--download-browser` 时按需拉取 Remotion 无头浏览器（`remotion browser ensure`）；首次做动效未安装时支持自动触发初始化。
- 脚本尊重本机已有 npm 配置，不写死地区镜像或个人路径；如需网络加速，可在执行前按需临时配置 `NPM_CONFIG_REGISTRY`。

## 3. 第一性原理创作心法与无状态纯帧守则

1. **无状态纯帧函数（Pure Frame Function）**：一切位移、缩放、透明度、路径生长与噪声扰动由 `useCurrentFrame()` 与 `useVideoConfig()`/`FPS` 纯函数推导——使用 `spring()`、`interpolate(..., { extrapolateLeft: "clamp", extrapolateRight: "clamp" })`、`Easing`、`@remotion/paths`（`evolvePath` / `getPointAtLength`）与 `@remotion/noise`（`noise2D`），不依赖 `setInterval`、CSS `transition`/`@keyframes` 或未绑帧副作用。
2. **一镜一视觉主角与物理弹簧分级**：每镜承载一个主要关系演化；通过分级弹簧阻尼（如快弹入场 `SPRING_SNAPPY`、稳重落位 `SPRING_SMOOTH`、点击回弹 `SPRING_BOUNCE`）与贝塞尔弧线光标建立可信触感；字体加载使用 `delayRender` + `document.fonts.ready` + `continueRender` 保证首帧稳定。
3. **真音频频谱驱动**：通过 `@remotion/media-utils` 的 `useAudioData(staticFile(...))` + `visualizeAudio()` 读取真实人声频谱能量，驱动波形柱、微光晕或语音激活控件；无音频数据或边界帧做钳制兜底。
4. **唯一画框几何、共享全字集字体与双轨声音隔离**：画布尺寸、人物孔位（`personSlot`）、主舞台（`stageArea`）、字幕安全区（`captionSafe`）与 `bgColor` 统一读自 `python3 "<craft>/helpers/frame.py" resolve "<project>" --json`；外链中文字体须使用全字集（共享位置与 `Q_FONT_GLYPH_COVERAGE` 见 [intake-and-frames.md](intake-and-frames.md) 与 [visual-checks.md](visual-checks.md)）；声音分层遵循 [captions-and-audio.md](captions-and-audio.md) 的双轨标准。

## 4. 零渲染实时预览桥

`helpers/_internal/remotion_stage.py` 为 Remotion 工程提供秒级增量打包与独立回环端口服务，审阅期**全程不触发视频帧渲染**：

- 通过`共享 Remotion 运行环境`中的 `esbuild` 将 `remotion/src/Root.tsx` 包装为 `@remotion/player` 实时播放容器并接入跨窗口消息桥：
  - `hello` → 回传 `ready`（含 `duration`、`fps`、`width`、`height`、`id`、`paused`）；
  - `seek` → 换算目标帧 `targetFrame` 并 `seekTo` 后回传最新 `time`；
  - `play` → 连续播放并以 `200ms` 节拍持续回传 `time`；
  - `pause` → 立即停帧并同步 `paused: true`（同时支持 `rate` 与 `mute` 指令）。
- 审阅台外壳无缝承接分镜导航、`播客音色 vs 纯干声` A/B 切换、`画面底噪:开/关` 试听以及横竖屏自适应布局（详见 [review-and-delivery.md](review-and-delivery.md)）。

## 5. Remotion 四道确定性质量门禁

由 `helpers/_internal/remotion_gates.py` 与 `helpers/deliver.py` 串联执行的四道门禁（`review.py` 前置运行前两道，`deliver.py --render` 串联完整门禁）：

| 门禁 | 检查内容 | 触发时机 | 失败处理 |
|---|---|---|---|
| **1. 静态 TypeScript 编译（`typecheck`）** | 借`共享 Remotion 运行环境`运行 `tsc --noEmit` 零容差检查 `remotion/src/**` | `review.py`、`deliver.py --render` | 立刻阻断并输出具体 TS 文件与行号 |
| **2. 分镜帧数与切点硬对账（`sync`）** | 核对 `storyboard.json` 总时长、总帧数、fps 与各分段起止切点完全对齐 `Root.tsx` 合成元数据 | `review.py`、`deliver.py --render` | 差 1 帧即拦截，消除音画漂移 |
| **3. 每镜中段静帧抽取与安全区联系表（`stills`）** | 通过 `remotion_batch_stills.mjs` 单次打包（源码哈希缓存于 `edit/_engineering/.cache/`）、单例无头浏览器并发提取全部动效分段中点 PNG 静帧，检验非全黑/非平坦并自动合成叠画人物孔位、字幕安全区与主舞台参考线的 `edit/_engineering/stills/contact_sheet.jpg` | `check_visual.py --only stills`、`deliver.py --render`（编全片前）及按需自检 | 全黑或抽帧失败即拦截；多模态代理直接看 `contact_sheet.jpg` 完成`视觉自检（Visual QA）`后再出片 |
| **4. 按镜局部渲染缓存与交付严格核验** | 审阅期维持全时间轴单组合零渲染预览；混剪交付期 `deliver.py` 仅对 `remotion` 镜头区间执行按镜局部渲染并按源码/画框/帧范围指纹缓存复用（纯动效全片直出主组合），拼合后由 `verify_delivery.py` 核验流对齐、响度、声景双轨与黑帧，并自动抽取 8 帧 `edit/_engineering/delivery_contact_sheet.jpg` 供终版`视觉自检（Visual QA）` | `deliver.py` 交付收尾 | 任一红项退出非 0，拒绝写入合格交付结论 |
