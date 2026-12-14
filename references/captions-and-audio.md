# 语义字幕、ASR 转写与双轨声音（`captions-and-audio.md`）

> 什么时候读：声音定剪、ASR 校对、制作语义字幕、确定字幕交付形态，以及执行 **Voice Polish（人声润色）** 与 **Visual Soundscape（画面声景）** 时读本页。本文是转写铁律、字幕流水线与双轨声音标准的唯一权威出处；命令语法见 [tools.md](tools.md)。

## 1. 转写与听辨铁律

- **在线词级转写首选 `transcribe_seedasr.py`**（豆包流式语音识别 2.0 SAUC，需本 Skill 仓库根 `.env` 的 `DOUBAO_APP_ID` / `DOUBAO_ACCESS_TOKEN` 与 `node ws`，配置见 [install.md](../install.md)）。本地 `mlx_transcribe.py` 仅作离线兜底（词界会漂移 ±0.3s 且丢标点）。
- **备选交叉核对 `helpers/_internal/transcribe.py`**：`--backend auto` 仅在存在 `ELEVENLABS_API_KEY` 时运行 Scribe，缺失凭据、配额不足或返回 401 时直接报错提示改用 `transcribe_seedasr.py` 或显式 `--backend mlx`。通用多模态大模型不具备稳定词级时间戳，严禁用于转写或伪造词界。
- **凭据与账号实测验证**：火山引擎模型列表与方舟 LLM Key 属于另一套账号，不能替代语音技术控制台的 `DOUBAO_APP_ID` / `DOUBAO_ACCESS_TOKEN`；ElevenLabs 配额接口仅作参考，以真实短音频上传响应为准。
- **粗粒度与多音轨核对**：出现 >1.5s 的整句粗粒度 token 先跑 `refine_transcript.py`（检查 `transcripts/<source>.json` 确实为词级 token，留意长块 3s / 5–7s 边缘是否拉松）；多音轨源先确认 `--audio-track`（0-based）。
- **双引擎分歧回听原声**：删重要词或采信专名前，可用第二后端复核该窗口；两版字面或 `start/end` 不一致时回到音频听辨，既能修出同音误识（如 `关线`→`关键`、`Chatbox`→`Chatbot`），也能分辨说话人口误。
- **ASR 对称敏感词打码保护**：SeedASR 可能将敏感词静默替换成 `嗯 / NR` 且不报错，特征是在多遍重说同一句的对称位置反复出现。遇到此类对称怪词不要当作口误剪掉音频，而是在 `edit/caption_corrections.json` 按 `transcript_index` 还原原文，保留原音频与剪点（存疑时字幕用通顺保守写法并在交付说明注明）。

## 2. Article-First 语义字幕流水线

中文长口播与独立 SRT 交付统一由 `helpers/srt_export.py` 按三步推进：**全文校对 → 语义断句 → 锁定生成**。

### Stage A · `--prepare` 准备原稿与词契约

```bash
python3 "<craft>/helpers/srt_export.py" "<edit>" --prepare
```

读取当前 EDL 与缓存词级转写，产出：
- `caption_words.json`：按输出序排列的保留词、源/输出时间戳、EDL 段 ID、EDL 与转写 sha256；
- `captions_article.txt`：完整正文，只在 EDL 段界换行；
- 可选 `caption_corrections.json`：显式 `drop` 或 `replace`（按 `source` + `transcript_index` 写原因），仅用于确认错别字、无意义语气词与 ASR 打码还原；**重说整句或重复起头必须回 EDL 剪除**，确保音频与字幕同源。口吃拆字停留在短语中间（硬剪会产生 0.2s 破洞）时保留音频并在 `caption_corrections.json` `drop` 该词；落在子句边缘则直接在 EDL 剪除。

已有已审稿件时保留原稿，仅在确认 EDL/转写改动或显式升级实测时长时加 `--force-prepare`。

### Stage B · 校对全文与 `--lock`

通读 `captions_article.txt`，修正专名、错字与标点并保持说话人原意，运行：

```bash
python3 "<craft>/helpers/srt_export.py" "<edit>" --lock
```

若规范化文字无法覆盖保留词序，`--lock` 拒绝放行，须回查 EDL 或补 `caption_corrections.json` 后重跑 `--prepare`。

### Stage C · `semantic_lines.txt` 断句与 `--build` / `--check`

从首字到末字切分 `semantic_lines.txt`：每非空行一条 cue，EDL 段界用一空行隔开；保持 **10–18 汉字**（上限 **20 个正文字符**），保持词、专名、英文术语、数字范围（如 `15~20 年`）与固定概念完整不断开，每条 cue 严格落在单条 EDL 段内。

```bash
python3 "<craft>/helpers/srt_export.py" "<edit>" --build
python3 "<craft>/helpers/srt_export.py" "<edit>" --check
python3 "<craft>/helpers/_internal/check_caption_breaks.py" "<edit>/subtitles.srt" --json
```

`--build` 用 `output_time = (word_time - segment_start) / speed + segment_offset`（坐标换算见 [visual-timeline.md](visual-timeline.md)）严格对齐起止词并校验哈希。仅把真听不清的专名或重复取舍交给人确认。

## 3. 字幕交付形态与导入空隙边界

在 `production-plan.md` 中明确选用以下三种交付形态之一：

| 形态 | 产出与核验重点 |
|---|---|
| `embed` | 成片画面直接烧录字幕（显式 `--burn-subtitles`，需本机 FFmpeg 含 `libass`，缺失则编码前报错退出） |
| `srt-deliver` | 无字幕成片 + 独立 UTF-8 `subtitles.srt`；审阅面叠加显示供校对 |
| `both` | 同版 `captions.json` 派生烧录成片与外挂 SRT，起止与文案同源 |

- **流水线严格对齐 vs 交付导入空隙**：流水线 `subtitles.srt` 忠实对齐词界，尾部留白容差由 `check_edl.py` 校验（避免过长尾白表现为字幕漂移）；剪映/PR 导入所需的无重叠微小间隙（≥30ms）仅在交付包装阶段由 `export_deliverables.py` 处理，保持源 `captions.json` 与流水线校验不变。
- 从预演升级实测时长时，执行 `srt_export.py <edit> --prepare --force-prepare --time-source measured`，再重新 `--lock` / `--build` / 派生`统一时间轴` / `--check`（保留已审 `semantic_lines.txt`）。

## 4. 双轨音频分离：Voice Polish（人声润色）与 Visual Soundscape（画面声景）

- **声音物理分轨**：**Voice Polish**（`helpers/audio_mix.py`）专注纯净人声，专归 `人物成片.mp4`；**Visual Soundscape**（`helpers/sound_design.py`）负责动效起伏音效与经筛分闪避的素材原声底噪，默认无损封装进 `画面成片.mp4`（分轨三件套与独立 WAV 按需导出规则见 [review-and-delivery.md](review-and-delivery.md)）。
- **Voice Polish 唯一权威入口（`helpers/audio_mix.py`，参数与预设细则见 `--help`）**：
  - 按需先跑 `helpers/_internal/audio_diag.py <媒体> --json` 诊断电平、削波、底噪与停顿重吸气声（单次分段周期图 **Welch PSD** 估计，7 分钟以上长音轨可在 1 秒内完成诊断）；
  - 直接传入原始干声，默认 `podcast-warm` 预设完成播客暖声均衡/压缩与双遍响度归一（`-14.0 LUFS / -1.5 dBTP`，48kHz 立体声），并默认开启极轻保守的向量化 `--debreath`（自适应门限保护中文送气音、清辅音与轻读尾音，仅衰减 `≥140ms` 真实吸气停顿，保证 `0.000s` 漂移与语音段 RMS 变化 `≤0.1 dB`；已有词级时间轴时可传 `--words <caption_words.json>` 保护已出字区间，或用 `--no-debreath` 对照）；
  - **两步薄气口听审压低工作流（可选，消除词间残留鼻吸气且零误伤中文擦音）**：
    1. **候选扫描与听审条拼接**：`helpers/audio_mix.py "<干声>" --sniff-audit --words "<caption_words.json>" [--sniff-out "<dir>"]`（也支持 `--timeline`）——仅在词级时间戳确认的词间静音空隙中扫描高湍流无声气流候选，输出结构化候选清单 JSON 与带清晰报号分隔的短试听 WAV，交由多模态代理或创作者直接听音分辨真鼻吸气与中文送气/擦音；
    2. **确认窗口零漂移定点压低**：`helpers/audio_mix.py "<干声>" -o "<mix.m4a>" --duck-windows "<candidates.json>" [--duck-ids "1,3,5"]`——对复核确认的窗口施加平滑余弦包络 `-24 dB` 定点衰减，保持总采样点数严格不变（`0.000s` 漂移）、非目标语音区零侵入；
  - 支持 `--ab "起始,时长"` 做 A/B 盲听对照，以及 `--dry` / `--raw-voice` 导出纯干声；
  - **兼容入口 `helpers/audio_fix.py`**：仅用于独立单轨声学诊断与历史兼容；终混时直接把原始干声交给 `audio_mix.py`（输入若确已由 `audio_fix.py` 预加工则加 `--voice-preset none` 防止二次压限）。
- **Visual Soundscape 唯一权威入口（`helpers/sound_design.py`，参数细则见 `--help`）**：
  - `build "<project>" [--broll-bed on|off] [--preview-variants]`（自动解析项目 `storyboard.json`、人声母带与 `edit/_engineering/soundscape.wav`，同时兼容显式 `-s` / `-v` / `-o` 具名参数）：
    - **声明式动效起伏音效层**：直接消费 `storyboard.json` 的 `motion` / `model` / `card-deck` 卡点，内核按声明式 **`assets/sfx/manifest.json`（`cue_presets`）** 数据真源（支持 `--sfx-manifest` 覆写）调用内置 CC0 音效完成「推起 → 落点 → 揭示」配音；
    - **素材原声底噪自动筛分与闪避**：提取并三档筛分 `footage` 片段原声（干净配乐/环境音避让人声频段、疑带轻对白仅留暖低频垫、清晰对白或杂噪静音），以人声母带侧链动态闪避；`--broll-bed on|off` 切换底噪，`--preview-variants` 生成审阅对照轨；
  - **确定性响度门禁（`sound_design.py verify`）**：独立声景母带落在 `-37.0..-30.0 LUFS`（`TP ≤ -13.5 dBTP`），人声与声景合播落在 `-14.2..-13.4 LUFS`（`TP ≤ -1.0 dBTP`），越界退 1 拦截。
- **交付响度与真峰值验收硬规**：
  - 始终在**最终交付文件**上以立体声整片 `ffmpeg -i <交付.mp4> -filter_complex ebur128 -f null -` 验收 Integrated LUFS 与 True Peak；`audio_diag.py` 会下混单声道并只算有声段（约差 3 dB），仅作诊断不作交付标准。
  - 全链路锁定统一采样率 `-ar 48000`（防止中途重采样吃掉真峰值余量）；有损 AAC 编码会产生样间峰值，源母带需保留约 0.6–1.0 dB 余量（`-1.8` 至 `-1.5 dBTP`）以在成品中守住 `-1.0 dBTP`；源音频响度与峰值余量不足时先做动态处理或使用动态模式 loudnorm，避免线性增益强顶削波。
  - 使用已预混音频调用 `render.py --no-loudnorm` 时，`-o` 指定成品或工程路径（如 `person_master.mp4`、`edit/_engineering/cut.mp4`），避开内部汇合保留名 `edit/base*.mp4`。Remotion 场景旁白资产（`remotion/public/assets/`）导入前先经 `audio_mix.py` 校准。
