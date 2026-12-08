# 工具调用手册（`tools.md`）

> 制作顺序与完成标准见 [stages.md](stages.md)；本页只回答“跑哪条命令”。Remotion 4 动效引擎与四道门禁详规见 [remotion-engine.md](remotion-engine.md)。<br>
> 下文 `<craft>` 为本 Skill 绝对根，`<project>`、`<edit>` 分别为项目与剪辑目录；完整参数一律以 `<命令> --help` 为准。

## 一、12 个核心顶层公开入口（另留兼容入口 `audio_fix.py`）

日常制作围绕这 12 个核心公开入口展开（另留兼容入口 `audio_fix.py`），每个入口对应清晰阶段职责：

| 分类 | 命令与主入口 | 职责与核心接缝 |
|---|---|---|
| **共享 Remotion 运行环境** | `helpers/remotion_runtime.py {setup\|doctor\|path}` | 在全局共享缓存目录（`$VIDEO_CRAFT_REMOTION_HOME` 或 `~/.cache/video-craft/remotion-runtime/`）安装并体检 Remotion 4 与无头浏览器，项目目录内零 `node_modules` |
| **剪辑与转写协同** | `helpers/stage_cut.py {status\|prepare\|review\|apply} --project "<project>"` | `prepare` 首选 SeedASR 2.0 词级转写；`review` 启动逐字剪辑台（DSH `--surface-only` 或本地宿主）；`apply` 写回 EDL |
| **Voice Polish（人声润色）** | `helpers/audio_mix.py "<原始干声>" -o "<mix.m4a>"` | 唯一人声润色入口：默认 `podcast-warm`（内置向量化 `--debreath`）至 `-14.0 LUFS / -1.5 dBTP`，支持 `--ab` 盲听与纯干声（细则见 [captions-and-audio.md](captions-and-audio.md)） |
| **Visual Soundscape（画面声景）** | `helpers/sound_design.py {build\|verify\|make-sfx} -s "<storyboard.json>" -v "<人声WAV>" -o "<soundscape.wav>"` | 消费 `storyboard.json` 生成动效音效与筛分闪避底噪（含 `--preview-variants` 对照轨）并过响度门禁 |
| **语义字幕** | `helpers/srt_export.py "<edit>" {--prepare\|--lock\|--build\|--check}` | Article-First 字幕准备、锁定全文、对齐词契约生成 `captions.json` / `subtitles.srt` 与校验 |
| **统一时间轴** | `helpers/timeline_derive.py "<edit>"` | 由 EDL + 锁定字幕（可选 `--grouping` / `--alignment`）派生项目根 `timeline/timeline.json` |
| **执行分镜与 Look-Dev** | `helpers/film.py {init\|verify\|summary\|lookdev\|proxy\|import-svg} "<project>"` | 校验 `storyboard.json`（含 5 秒防重）、生成 `summary`、过 `lookdev` 样镜门禁、出 `proxy` 与将静态 SVG 包装为 Remotion 场景 |
| **版式画框** | `helpers/frame.py resolve "<project>"` | 横/竖屏画幅、人物孔位与安全区唯一几何真源解析 |
| **统一画面体检** | `helpers/check_visual.py "<project>"` | 统一画面环境、`实时预览桥`、Remotion 质量门禁、Canvas/SVG 安全区与像素检查入口 |
| **工程审阅构建** | `helpers/review.py "<project>"` | 构建横竖屏自适应逐画面审阅面（启动`实时预览桥` + `typecheck,sync` + 声景试听开关）、校验 Playable 判据并准备`审阅面（Review Surface）` |
| **反馈收件** | `helpers/review_inbox.py "<project>"` | 抽离顶层 `approval` 进 `review/approvals.json`、收取意见进 `feedback/*.jsonl` 并核验绑定回执（`imported/skipped/rejected`） |
| **按段分流交付合成** | `helpers/deliver.py "<project>" {--render \| --visuals <mp4>}` | 过导出授权门禁，按 `storyboard.json` 分段拼合、默认输出`分轨三件套（人物成片 / 画面成片 / 字幕）`并做严格核验（完整规则见 [review-and-delivery.md](review-and-delivery.md)） |

> **兼容入口 `helpers/audio_fix.py`**：保留用于独立单轨声学诊断、老测试与底层复用；日常制作直接向 `audio_mix.py` 传入原始干声，避免重复压限。

退出码通用约定（适用于 `stage_cut.py` 与各检查/交付命令）：`0` 成功 · `1` 失败或门禁拦截 · `2` 前置条件不满足或用法错误；加 `--json` 返回机器可读字段。

---

## 二、按需直调的内部脚本（`helpers/_internal/`）

底层模块沉入 `helpers/_internal/`，**全部脚本自带 `--help` 说明参数**（按需直接运行 `python3 "<craft>/helpers/_internal/<脚本>.py" --help`，不在文档里镜像缓存完整目录清单）。以下为工作流中直接点名的常用内部入口：

| 场景 | 内部脚本 | 典型用途 |
|---|---|---|
| **风格库与规范** | `helpers/_internal/resolve_vault.py`、`spec_lint.py` | 解析`风格卡（Style Card）`与全局底线；校验内置风格与底线规范 |
| **转写与 EDL 局部操作** | `transcribe_seedasr.py`、`transcribe.py`、`refine_transcript.py`、`edl_from_keep.py`、`check_edl.py`、`audio_diag.py` | 词级转写、第二后端交叉核对、静音吸附建 EDL、边界校验与音频诊断 |
| **时间与字幕检查** | `duration_plan.py`、`import_srt_timeline.py`、`check_caption_breaks.py` | 生成 `projected` 时长记录、导入外部 SRT 建`统一时间轴`、断句检查 |
| **素材与 Remotion 诊断** | `scan_materials.py`、`remotion_gates.py`、`check_review_playable.py`、`check_review_template.py` | 生成素材帧带清单、单跑 Remotion 四道门禁、审阅可播性核验与门禁自测（`--prove`） |
| **渲染、核验与指纹** | `render_gate.py`、`render.py`、`verify_delivery.py`、`state_fingerprint.py`、`probe_env.py` | 授权核验、工程底片渲染、成片严格核验、交付指纹 `capture`/`verify` 与环境探测 |
| **公共审阅底座自检** | `helpers/_internal/lib/planners_modules.py --check` | 只读核验 `planners-review-core` 可解析性 |

### 终端执行与 FFmpeg 参数防错规约

- **关注退出码的命令不接管道**：不要写成 `render.py … 2>&1 | tail -12`，否则 shell 退出码来自 `tail`（恒为 0）会掩盖渲染失败；需查看日志尾部时先重定向到文件，再单独读取日志。
- **多输入 FFmpeg 的 `-t` 次序**：FFmpeg 输入选项作用于紧随其后的 `-i`——每条输入的截断时长写在所属 `-i` 之前，截断输出总长才写在所有输入之后。
- **`render.py --no-loudnorm` 输出命名**：仅用于已由 `audio_mix.py` 预混的音轨，`-o` 必须指定成品或工程态路径（如 `person_master.mp4`、`edit/_engineering/cut.mp4`），避开内部汇合保留名 `edit/base.mp4` / `base_preview.mp4` / `base_draft.mp4`。
