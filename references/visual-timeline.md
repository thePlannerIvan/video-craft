# 统一时间轴（`visual-timeline.md`）

> 统一执行分镜与画面语法见 [visual-grammar.md](visual-grammar.md)；命令集中在 [tools.md](tools.md)。

## 时间来源与证据等级（权威定义）

| 来源/标记 | 证明什么 | 可以做什么 |
|---|---|---|
| `planned` | 内容估时，尚无录音事实；项目计划状态，不冒充 timeline 字段 | 制作方案与独立预演 |
| `projected` | 当前 EDL 的帧量化解析预演 | 工程字幕、时间轴与审阅；不证明成片实测 |
| `measured` | 渲染时长记录与当前 EDL 指纹一致 | EDL 路径的正式时间依据，仍须核真实交付文件 |
| `measured-guessed` / `nominal` | 无匹配指纹或降级依据 | 明确风险、恢复项目；不能替代正式交付证据 |
| `srt-import` | 外部音频与 SRT 经内容对齐 | 外部来源的制作绑定；交付另核实际媒体，不声称 EDL `measured` |

`统一时间轴`是下游消费接口，不是所有事实的原始生产者。EDL 路径由当前 EDL + 时长记录 + 锁定字幕 cues 派生；外部路径由音频/SRT/对齐派生。SRT 在前者是导出视图，在后者是输入。

```text
EDL + 同版时长记录 → 字幕 cues ── timeline_derive ──┐
外部音频 + SRT + alignment ── import_srt_timeline ─┤
                                                  ↓
                        project/timeline/timeline.json
                                  ↓
                       Remotion 场景 / 工程审阅
```

字幕字级插值（`caption_words`）不同于真实 ASR 词级时间。精确卡词优先使用 `transcripts`，缺词级数据时标注 `estimated`，不手算比例。

## 输入契约

必选输入：
- `edit/captions.json` — `srt_export.py --build` 生成的 cue 列表
- `edit/caption_words.json` — 词契约，`timeline_source: "measured"` 或 `"projected"`

派生器接受 `measured` 或 `projected`，**拒绝 `nominal` 时间轴**。`projected` 来自 `duration_plan.py` 的有理数帧格量化（`ceil(raw × fps) / fps`），供编码前先构建时间轴、字幕与审阅面；正式交付仍需真实渲染的 `measured` 记录。遇到守卫拦截时，先跑 `duration_plan.py`，再重跑 `srt_export.py --prepare --lock --build`。

可选输入：
- `<project>/timeline/grouping.json`（调用时显式指定）— 每屏视觉决策（`visualModel` / `modelStructure` / `screenIntent` / `onScreenTextRule` / 可选 `speechless: true` 无口播视觉槽）。
- `edit/assets/` — 图片、截图、画框、徽标与图表。

**不手改任何 cue 的时间**：时间是由上述证据等级派生的只读事实。

## Step 1 — 派生 cue 条目

派生命令见 [tools.md](tools.md)「一、12 个核心顶层公开入口」的 `timeline_derive.py`；`--stats` / `--entries-only` 用于核听。每条 cue 除 SRT 字段（`index`、`startMs`、`endMs`、`durationMs`、`text`）外，还携带 EDL 侧溯源字段（`segment`、`sourceRange`、`wordIndices`、`transcriptIndices`、`source`），采用与 SRT 相同的整毫秒舍入。

## Step 2 — 将 cue 合并为视觉步骤

一条 cue 不等于一屏画面；一个视觉步骤代表同一屏幕状态上的完整念头（由模型基于语义判断，不能从 EDL 机械派生）：

| 情况 | 处理 |
|---|---|
| 极短连接词（如「所以 / 然后 / 好 / 首先」） | 并入相邻步骤 |
| 连续多条 cue 解释同一对象或过程 | 合并为一个视觉步骤 |
| 主题、对象或论点切换 | 开启新步骤 |
| 结论或金句独立落点 | 可单独成一步 |
| 合并后时长 < 2s | 通常过碎，合并 |
| 合并后时长 > 15s | 通常过重，按语义拆分 |

`timeline/grouping.json` 引用 cue 索引而不手写时间（`speechless: true` 视觉槽除外）：

```json
{
  "chapters": [
    {
      "id": "intro",
      "title": "开场",
      "steps": [
        {
          "cueIndices": [0, 1, 2],
          "screenIntent": "用一个问题建立开场钩子",
          "visualModel": "问题钩子图",
          "modelStructure": "中心问题 + 两个方向被拉开",
          "onScreenTextRule": "主画面只保留中心问题，完整字幕不搬上屏幕",
          "assetNeeds": ["产品截图或主题图"],
          "sourceBlueprintId": "blueprint-beat-03"
        }
      ]
    }
  ]
}
```

有外部对齐表时派生传入 `--alignment`；每个步骤只绑定单一 `sourceBlueprintId`。无口播视觉区间（`speechless: true`，需提供 `startMs` 与 `endMs`/`durationMs`）作为`统一时间轴`一等支持区间，无需伪造字幕 cue。

## Step 3 — 构建 `timeline.json`

完整参数见 [tools.md](tools.md)「一、12 个核心顶层公开入口」（内部对齐工具见「二、按需直调的内部脚本」）。顶层 `timeSource` 与 `measuredTotalMs` 记录来源状态：显式 `srt_export --time-source measured` 只接受匹配当前 EDL 指纹的真实记录；新项目显式 `--output-timeline` 写入 `<project>/timeline/timeline.json`，出现双落点冲突时先备份、定唯一采用版并消除副本。

## Step 4 — 编写 Remotion 场景与检查点

`remotion/src/` 由 Agent 按 `storyboard.json` 编写（无静态参考开启 `motion` 时先过 `film.py lookdev` 样镜门禁），总时长、总帧数与分段切点直接读自 `timeline.json` 与 `storyboard.json`（使用 `Fraction` 有理数帧格量化）。调整节奏时改分组并重派生时间轴，不手调硬编码数字。

推进全片前先核对五件事：
- 步骤是否过碎或过重？
- 每步是否在视觉建模而不是复述字幕？
- 相关口播是否保持单一视觉模型延续，而非每条 cue 重置？
- 哪些资产已真实落盘，哪些仍是占位？
- 上游 `must_show` 与 `must_express` 是否清晰可见且不重复字幕？

## 三个时间坐标

同一个秒数在三个坐标里含义不同，混用会导致字幕错位或素材 seek 落空。先核对每个坐标写在哪个字段：

| 坐标 | 是什么 | 例子 | 写在哪个字段 | 易错点 |
|---|---|---|---|---|
| **源片时间** | 源媒体（口播录音 / 母版）内部的秒数 | 口播源第 132.4 秒 = EDL 第 3 段起点 | `edit/edl.json` 的 range start/end、逐字稿词时间 | 只对**口播轨**有意义；跨过剪点后与成片时间不再线性相关 |
| **素材入点** | B-roll / 录屏在**自己素材文件**内的秒数 | `N2.mp4` 第 89.0 秒起是 4 秒车队横移 → `inSec: 89.0` | `storyboard.json` 的 `inSec` / `demo.inSec`；渲染从它 seek | 误填 EDL 源时间会导致 seek 超出素材长度并产出空画面（`film.py verify` 会拦截越界） |
| **剪后时间** | 成片`统一时间轴`上的秒数 | 成片第 32.5 秒出现某句字幕和它的视觉槽 | 字幕 cue 的 `startMs`/`endMs`、`storyboard.json` 的 `startSec`/`endSec`、审阅定位、`verify_delivery.py` 报的黑段 | 用源片时间直接排字幕/分镜会整体错位；剪点变动后旧值全部失效 |

换算只在「口播源 → 成片」之间成立，**素材入点不参与**：

```text
剪后时间 = 段在成片里的起点 +（词在源片里的时间 − 段在源片里的起点）
```

例：第 3 段在成片里从 26.0s 开始、在源片里从 132.4s 开始；某词在源片 138.9s → 剪后 = 26.0 +（138.9 − 132.4）= 32.5s。
- 剪点会改变段起点与段内偏移，改过 EDL 后重新派生换算；
- 从剪后时间反查词或素材，直接查 `storyboard.json` 与 `edit/caption_words.json`，不手算；
- 同一张表同时出现 `inSec`（素材内秒数）与 `startSec`（成片秒数）时先核对列名；
- `nominal` / `projected` / `measured` 是时间的证据等级，不是第四类坐标。

## 渲染前置：时间、画面与审阅

作者明确出片后、启动生产编码前核对以下七条（机械检查由 `deliver.py` 自动串联，人工判断按本节完成；完整授权与分轨交付规则见 [review-and-delivery.md](review-and-delivery.md)）：

1. 读取当前 `timeline.json` 的来源与绑定：EDL 项目交付前完成同版 `measured` 实测核验；外部 SRT 保持 `srt-import` 并核真实音频；未录音 `planned` 不进入成片。
2. 有画面分镜时 `film.py verify` 通过且 Beat 映射完整；纯剪口播不伪造参考页。
3. Remotion 工程先过 `helpers/remotion_runtime.py doctor` 验证`共享 Remotion 运行环境`就绪，并过 [remotion-engine.md](remotion-engine.md)「5. Remotion 四道确定性质量门禁」。
4. 核对项目实际声音路径、音轨、时长、字幕形态与分轨/合流合同。
5. `review` 运行时检查通过，满足 [review-and-delivery.md](review-and-delivery.md)「3. 按段分流交付、分轨三件套与导出授权」的导出授权门禁，且未决反馈已处理或获作者确认。
6. 画面层渲染遵循 [review-and-delivery.md](review-and-delivery.md) 交付顺序及 [visual-checks.md](visual-checks.md)「4. 交付态渲染规范与防黑帧守卫」的原子写盘与防黑帧要求。
7. 时间发生变化时沿「改来源或分组 → 重派生 `timeline.json` → 更新场景绑定 → 重建审阅 → 新版本人审」推进，不手调最终数字掩盖源不一致。
