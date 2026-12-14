# 实景素材剪辑规范（`footage` 能力）

> 什么时候读：`能力组合`包含 `footage`（画面来自现成档案影像 / 实拍 / 照片）时读本页，可与 `motion` / `screen-demo` 自由叠加。`能力组合`总览见 [SKILL.md](../SKILL.md)，画框几何真源见 [intake-and-frames.md](intake-and-frames.md)（`frame.py resolve`）。

## 这条能力解决什么

口播已经录完、画面来自一批真实素材。难点不在「这一屏怎么演」，而在**「哪段素材、从第几秒开始、和这句话对不对得上」**。

三个动作，顺序不能换：**素材清单 → 执行分镜 → 分段拼合 + 体检**。跳过清单直接排镜头等于凭文件名猜素材，极易把空画面或错误片段渲进成片。

## 1. 素材清单

```bash
python3 "<craft>/helpers/_internal/scan_materials.py" "<project>/material/clips"
```

产出两份清单 + 帧带：

| 文件 | 谁读 | 内容 |
|---|---|---|
| `material-inventory.md` | 人 | 清单骨架：可用段落 / 画面一句话 / 水印台标 / 出处 |
| `material-inventory.json` | `film.py verify` | 同一批行的机器版：`path / name / duration / size / usable / summary / watermark / source`，初始 `usable=null`、`summary` 空 |
| `_sheets/sheet-*.jpg` | 人 | 帧带：一行一个文件，帧上标时间码 |

模型照着帧带把 markdown 填完，**同时把判断写回 JSON 的 `summary` / `usable`**：
`helpers/film.py verify` 与 `helpers/_internal/_reuse.py` 只放行「在清单里、`summary` 非空、`usable != false`」的素材，缺一条就退 1 并指出哪一镜、清单第几行。重扫不会清掉已填的字段（清单只增不删）。

判据的权威版本在本页下文 [「素材来源与准入判据」](#素材来源与准入判据)（水印分级、时代与画质、出处与授权、失败处理）。本节只留三条摘要：可用段落写成「几秒到几秒是同一内容」；整屏水印、台标、烧录字幕或时间码判不可用，小角标登记后可用；只将能写出一句话画面的素材排进分镜。

**完成标准**：每条候选素材都有一行登记，不可用的写明原因；JSON 里对应的 `summary` 都已填实。素材清单只增不删，后续发现看错直接原地更新该行。

## 2. 统一执行分镜中的 `footage` 段（`storyboard.json`）

所有 `footage` 分镜统一写入 `storyboard.json`（`version: "storyboard/3"`，支持词锚与分段绝对时间），由 `helpers/film.py verify` 校验、由 `helpers/deliver.py` 按段直切拼合，防重由 `helpers/_internal/_reuse.py`（`ReuseLedger`）把关。

**画框数值只有一个家**：版式、安全区与背景底色统一由 `helpers/frame.py resolve` 从声明式预设（`assets/frames/*.json`）与项目覆写派生（`canvas` / `personSlot` / `captionSafe` / `stageArea` / `bgColor`），素材比例适配统一走 `helpers/_internal/_geometry.py::fit_in_band()`，不手写硬编码像素值。

**实拍呈现与风格正交**：不同风格的实拍边框与装饰边界统一以 [style-spec.md](style-spec.md) 为唯一真源，不在此处重复定义。

```bash
python3 "<craft>/helpers/film.py" verify "<project>"
```

`storyboard.json` 校验素材存在、入点不越界、素材不重复、时长合计等于`统一时间轴`，以及**素材清单门禁**（没登记、`summary` 空、`usable=false` 都退 1）。任何一条不过就退 1 并指出对应分段。

素材不重复的判据只有一份（`helpers/_internal/_reuse.py` 的 `ReuseLedger`）：同一 clip 的两个入点相差 `< 5s`（`minReuseGap`）判重；**照片同文件第二次出现即判重**（照片没有入点，换数字仍是同一张）。

**完成标准**：`film.py verify` 退 0；`storyboard.json` 里每条 `footage` 段的 `note` 都能在口播或无口播视觉槽里找到对应依据。

## 花字的取舍

花字是**画面自己说不清时补的那一句话**，遵循五条正向取舍标准：

- **仅在需要消歧或点明上下文时出现**：当画面本身缺少人物、时间、地点、型号或与口播指向对象不同时补出；画面已自明时保持界面干净。
- **一条只承载一个可核事实**：写年代、地点、型号、数据或出处；把主观评论留给口播或留白。
- **控制密度上限约 2–3 条/分钟**：按 `plan.timeline.total` 折算；超出密度时精简条数而非缩短停留时间。
- **单行 ≤ 约 18 字**（1080 宽画面带）：言简意赅，过长则拆条或精简，把完整句留给底部字幕。
- **与口播互补而非复述**：只补充口播没展开的识别事实。

写进分镜的 `labels` 按**段 + 词**定位，`hold ≥ 0.8s`，一条花字烘进所属镜头，确保不跨镜、不闪帧。密度和取舍是判断，工具只保证边界合法。

## 3–4. 分段渲染与交付体检

```bash
python3 "<craft>/helpers/check_visual.py" "<project>"
python3 "<craft>/helpers/deliver.py" "<project>" --render
```

- 分段直切与拼合统一由 `helpers/deliver.py` 执行（填充底色统一透传自 `frame.py resolve` 的 `bgColor`，原子落盘与防黑帧规则见 [visual-checks.md](visual-checks.md)「4. 交付态渲染规范与防黑帧守卫」）。
- `helpers/check_visual.py` 与 `helpers/_internal/verify_delivery.py` 对成片做亮度、黑帧、音画同步与时长核验；`deliver.py` 交付完成后自动均匀抽取 8 帧生成带安全区参考线的 `edit/_engineering/delivery_contact_sheet.jpg` 供终版`视觉自检（Visual QA）`。
- `helpers/review.py` + `helpers/_internal/check_review_playable.py` 校验工程态与成片态可播性，见 [review-and-delivery.md](review-and-delivery.md)。

## 常见失败与去处

| 现象 | 原因 | 去哪 |
|---|---|---|
| 某些镜头只有底图 | 入点 `inSec` 误填成 EDL 源时间（超出素材自身长度） | `inSec` 是素材文件内部秒数，见 [visual-timeline.md](visual-timeline.md)；`film.py verify` 先拒 |
| 花字整体错位几十秒 | 词锚源时间当成剪后时间 | 按 [visual-timeline.md](visual-timeline.md) 换算并校验 |
| 成片某段全黑 | 拼接缺镜或某镜编码为空 | `verify_delivery.py` 与 `check_visual.py` 报时间范围 |
| 素材重复出现 | 同素材换了入点但相隔太近 | `film.py verify`（`ReuseLedger` 默认 5 秒） |
| 同一张照片用了两次 | 照片没有入点，换个数还是那张 | `film.py verify` 照片第二次出现即判重 |
| 校验报「没有登记进素材清单」 | `material-inventory.json` 缺这条素材 | 回第 1 步跑 `scan_materials.py`，补 `summary` |
| 校验报「清单行没填 summary / usable=false」 | 清单还是骨架，或素材已判不可用 | 填「画面一句话」；不可用的换素材 |
| 素材带水印 | 清单没标水印 | 回第 1 步补清单，不靠肉眼在成片里找 |

## 素材来源与准入判据

> 什么时候用：排镜头**之前**决定每条候选素材（档案影像 / 实拍 / 照片 / 截图）能不能进分镜。画框与素材带铺法见 [intake-and-frames.md](intake-and-frames.md)。

### 来源与授权

第三方平台上传的档案影像**属于他人上传**，不是公共素材库。登记时记原本是谁发的（机构官方号 / 搬运号 / 二创片），不写转发链：
- **出处列必须写 URL + 平台/账号 + 授权状态**，如 `youtube.com/watch?v=…（VH1 官方号；授权待确认）`（仅写平台名不算）。
- **由作者做最终版权决策**：清单只负责把出处 + 风险记实，供作者决定可发布 / 仅内部审看 / 待确认；对外版逐条核对。
- **只录用可溯源且画面可描述的素材**：具备明确 URL 与一句话画面描述才允许进入分镜。

### 水印分级

判据一句话：**能否在不损失构图的前提下裁掉或移出画框**——不能即不可用。

| 等级 | 判据 | 典型来源 | 处理 |
|---|---|---|---|
| 不可用 | 覆盖大到裁完构图受损；落在画面中央 / 字幕安全区 / 花字位；或本身即平台 UI / 促销卡 / 烧录字幕 | 整屏水印、频道台标、烧录对白字幕、烧录时间码、带赞评转的社媒截图、促销卡 | **弃用**并换干净源，保留原画构图完整 |
| 可用但必须登记 | 贴在角落、面积小、在留白处且避开主体 | 档案小角标（British Pathé / AP 等） | 清单记位置（如「右上 AP」）；交付说明写「含档案台标」；同角留空 |

边界：**按版本判断（不按机构名）**；压住字幕/花字位即不可用；成片留用合规角标须写进交付说明。

### 时代与画质

- **时代**：车/服饰/街景/黑白褪色须与口播年代一致；通用画面在 `note` 写明「X 年代通用画面」，解说词与真实年代一致。
- **分辨率**：横屏 **≥360p（640×360）** 才铺满 1080 宽带；低于 360p 只做小窗/局部档案特写。
- **宽高比**：`4:3` 与 `16:9` 混用须有统一版式（[intake-and-frames.md](intake-and-frames.md)），**同段保持统一比例**。

### 入点与可用时长

每条素材登记**入点 + 可用秒数**（片源选取 2–7 秒）：
- **入点 +7 秒内画面连贯干净**（避开切镜、水印漂入、片头卡与淡入淡出边缘）；
- **可用窗口 ≥ 2 秒**才进分镜；同一文件多个可用段分别登记。

### 登记格式与失败处理

骨架由 `helpers/_internal/scan_materials.py` 生成六列，后四列须填实：可用段落（`47.0–58.5（11.5s）`）、画面一句话（主体+景别+色调+有无字，写实可见画面）、水印/台标（位置+等级+结论，必填）、出处（URL+账号+授权）。
- **缺干净源如实报缺口**：说明哪句、缺啥、为何不合，给出「换画面 / 改讲述」选项；使用匹配年代与真实证据的素材（非 `original` 须标明身份，见 [intake-and-frames.md](intake-and-frames.md)）。
- **总判据**：进分镜前答全四件——**出处与风险、水印等级、入点 + 可用秒数、一句话画面**。
