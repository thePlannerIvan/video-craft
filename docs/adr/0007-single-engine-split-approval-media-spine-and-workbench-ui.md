# 0007 · 单引擎单管线收口、零改桥授权分账、媒体全时窗脊柱与 Bento 工作台统一

**Status**: accepted (amends ADR-0004, ADR-0005, ADR-0006)

我们决定对 `video-craft` 进行 v3.2 结构收口，围绕「单引擎单管线瘦身、零改动公共桥分账、媒体全时窗脊柱、三件套纯交付与 Bento 工作台设计系统统一」做出五项长期架构裁决：

1. **单引擎与单执行分镜管线彻底收口（`v3-hyperframes-archive` 留档退役）**：
   先将既有未提交历史变更与 Batch 1 Phase 0 修复整理为干净提交并打上 git tag `v3-hyperframes-archive`，随后正式退役四类历史路线代码：**① HyperFrames（`composition/`）只读兼容层**（含 `<hyperframes-player>`、审阅页内嵌 750 行手写 `VideoCraftAnimEngine` 静态 SVG 动效引擎与跨代双栈测试）；**② `film.py` 内旧 `visual-plan.json` / `pages/` / `outline` 兼容代码**；**③ 独立蒙太奇渲染管线（`montage plan/render/voice-cut` 与 `check_montage`）及 PIL PNG 画框工厂（`frame build/preview`）**，仅保留通用 **画框几何真源解析（`frame resolve`）** 与 **5 秒素材防重账本（`ReuseLedger` / `material-inventory.json` 校验）** 供 `storyboard/3` + Remotion 4 统一管线复用；**④ 透明叠加层四件套与多机位对齐脚本**。

2. **「审阅意见」与「出片授权」物理分账，且零改动 `planners-review-core` 公共桥**：
   `review-submissions.json` 仅代表投稿信封，其中的 `records[]`（审阅意见）永远用于收件返修而不解锁渲染；`review/approvals.json` 独立保存出片授权。为不修改 `planners-review-core` 单提交文件写契约及 DSH 宿主插件，逐画面审阅页上的非阻塞「确认可导出」按钮将独立的顶层 `approval` 字段写入同一个投稿信封，由本 Skill 的收件与渲染闸门负责抽取并写入 `review/approvals.json`；对话通道 `--approve-in-chat --approval-note "<原话>"` 与之完全平等并行，网页按钮绝不阻塞对话直出。

3. **统一媒体全时窗时间脊柱、有理数帧格、双轨剪点与无口播视觉槽**：
   以精确有理数 `Fraction` 统一预估规划、分段切片、字幕与交付核验的帧格量化，消除 IEEE-754 边界 1 帧漂移；时间脊柱唯一定义为媒体全时窗 `[0, totalMs]` 的严格单调无重叠划分，允许一等公民 `speechless: true` 无口播视觉槽；区分默认静音剪点（`pause-cut`）与逐字删词词界精剪（`word-splice`），按实有内容字符过滤标点碎片并以原位合并保持叙事结构；所有 EDL 规范摘要剔除纯注释 `beat`，安全区门禁基于精确最大不相交子矩形与静态文本估算锚点宽度执行。

4. **分轨交付收口为纯 3 件套，明确不引入剪映工程/FCPXML 导出**：
   分轨交付默认仅输出 `人物成片.mp4`、`画面成片.mp4`（存在画面声景时无损内封，否则合法保持零音轨）与 `字幕.srt` 三件套，独立无损 `画面音效轨.wav` 改为 `--export-soundscape-wav` 按需开关；同时基于本机对剪映专业版 Mac `11.6.0` 的实测结果（本地草稿库采用客户端加密，且官方工程导入不兼容跨软件三轨排版所需的 `.fcpxml` 自动复原，我们也不走逆向破解路径），本轮明确不引入 `.fcpxml` 或剪映草稿生成逻辑。

5. **双交互工作台全面接入 Workbench Design System 与 Bento Studio 架构**：
   逐字剪辑页与逐画面审阅页统一复用全局 `workbench-tokens.css` 与 `planners-note` 同款品牌 Logo 及暗色自适应 favicon；严格遵守 **3 级同心圆角（`12px / 8px / 6px`）** 与 **5 级语义字阶（`11px / 12px / 13px / 14px / 16px`）**，剥离全部内部工程词与操作说教文案。逐画面审阅页仅保留「Remotion 4 活舞台 + 视频播放器（兼无视频静态占位）」两态视图与极简「写下修改意见…」静默暂停批注卡，左侧分屏索引随横竖屏自适应呈现居中完整缩略图；逐字剪辑页完整保留跨词拖选标删交互，默认收起已剪清单抽屉，用极简分段细进度条替代噪点波形，并在顶栏右侧与审阅页「确认可导出」同位放置非阻塞「应用剪辑」唤醒键及轻量整段意见入口；两页顶栏仅展示静态当前阶段标签而不设跨阶段跳转开关，贴合口播锁时后的单向流水线心智。

## Considered Options

- **继续在单 Skill 内并行维护 HyperFrames、旧 `visual-plan`/`pages` 与独立 `montage`/`frame build` 渲染器**：虽可原地复跑极少数已归档老片，但使代码库维持双倍体量（4.3 万行生产代码 + 上万行跨代测试）与重复的 FFmpeg 管线，阻碍性能内核统一与属性测试覆盖；以 `v3-hyperframes-archive` git tag 完整封存后，所有历史老片均可秒级切出追溯，同时彻底轻装化 `storyboard/3 + Remotion 4` 主干。
- **修改 `planners-review-core` 公共契约以允许浏览器直写 `approvals.json`**：需跨越系统级 Skill 与宿主插件发版且破坏每个面单提交文件的简洁边界；借助投稿信封顶层 `approval` 字段并在本 Skill 收件侧分账落盘，实现公共零改动与严格隔离。
- **逆向加密剪映 `draft_info.json` 或强行保留残缺 `.fcpxml` 导出**：实机验证剪映 Mac `11.6.0` 无法平滑承接三轨导入，继续保留半成品会制造额外交付维护成本与虚假预期，果断裁剪最稳健。
- **保留手写 `VideoCraftAnimEngine` 与旧文字重交互稿纸界面**：4,174 行混合模板已多次引发舞台遮挡与文案失控；收敛为 `Remotion 4 活舞台 + 成片/空态播放器` 及现代 Bento Studio 静默壳体，使维护体量降为四分之一。

## Consequences

- 老 `composition/`、`visual-plan`/`pages/` 与独立 `montage-plan` / `frame build` 历史工程在 Batch 2 退役后如需微调须切回 `v3-hyperframes-archive` tag 维护；`05-VideoProject` 全部现行 Remotion 4 项目与新增项目完全基于精简统一主干运行。
- Batch 2 将在不污染原项目目录的前提下，把一个真实活跃项目复制到临时沙盒执行优化前/后耗时对比跑分与真视频 UI 实机验收，全部 Fast/Slow 测试、10 组属性测试、5 条形式化证明及 `validate_library.py` 门禁通过后再集中同步发布。
