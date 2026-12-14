# 验收用例

`evals.json` 是给模型读的行为判据：把 `prompt` 当成一个真实任务派下去，然后用 `must_do` / `must_not_do` 逐条对照它实际做了什么。它不是自动化测试——判断"有没有做到"需要人或模型参与。

这里的脚本负责机械校验：检查用例文件结构、路线覆盖与核心话题覆盖是否齐全。

```bash
python3 evals/run_evals.py     # 从 Skill 根跑；退码 0 = 全过，1 = 有错
```

## 一条用例长什么样

```json
{
  "id": "montage-recorded-voiceover-found-footage",
  "route": "footage",
  "prompt": "口播已经录完了，画面是一批现成的历史影像和照片，没有参考页。……",
  "must_do": ["先跑 scan_materials.py 出帧带与素材清单，……"],
  "must_not_do": ["跳过素材清单，直接按文件名排镜头分镜"]
}
```

| 字段 | 作用 | 硬要求 |
|---|---|---|
| `id` | 稳定标识 | kebab-case、≤64 字符、整份唯一 |
| `route` | 这条用例覆盖哪类能力或阶段 | 必须是 `motion` / `footage` / `frame` / `capabilities` / `audio` / `shared` 之一 |
| `prompt` | 派给模型的原始任务 | 非空；整份不重复 |
| `must_do` | 必须出现的行为 | 非空字符串数组；每条 ≥6 字符、不重复 |
| `must_not_do` | 必须避免的行为 | 同上；且不得与同一条 `must_do` 完全同文 |

### `route` 的口径

- `motion`：Remotion 4 原生思维模型动效、确定性字体/录屏门禁与安全区联系表`视觉自检（Visual QA）`；
- `footage`：实拍/档案素材清单、防重与分镜直切；
- `frame`：声明式画框预设（`assets/frames/*.json`）与几何/`bgColor` 真源（`frame.py resolve`）；
- `capabilities`：多画面模块组合、混剪按镜局部渲染与分轨交付；
- `audio`：`人声润色（Voice Polish）`（含两步气口听审压低）与`画面声景（Visual Soundscape）`双轨；
- `shared`：跨模块通用规则（工程态、返修、导出授权与交付核验）。

## 加一条用例

1. 一条用例只压一个判断，`prompt` 写成作者真的会说的话；
2. `must_do` / `must_not_do` 写成**可观察的动作**：跑到哪个命令、写了哪个字段、停在哪一步；
3. 写清终点是审阅面还是交付件——`edit/_engineering/` 是审阅素材，`成品/` 才是交付件；
4. 跑 `python3 evals/run_evals.py`，确认路线与话题矩阵都满足下限。
