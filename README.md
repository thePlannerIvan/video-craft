[Planner’s Desk 总览](https://github.com/thePlannerIvan)　/　专项工具

# <img src="assets/video-craft.svg" width="32" height="32" alt="" /> Video Craft

在 Video Craft 里，剪口播可以从读逐字稿开始。选中想删的话，画面和声音会一起剪掉。沿着时间轴回放剪接处，听听前后两句是否接得自然。

[![Video Craft 操作示意](https://demyth.info/skills/media/desk/video-craft.webp)](https://demyth.info/skills/#video-craft)

<details>
<summary>English · First example</summary>

Edit a talking-head video through its transcript. Video Craft cuts the selected words from both audio and video. Play across the cut on the timeline to check how it sounds.

> Record “以前录口播，我一说错就重来。我重新说一遍。现在说错了，我会停一下，只重录这一句。” as take.mp4. Ask the assistant to use video-craft to check local transcription, obtain permission before any upload, and open the transcript. Delete “我重新说一遍。” and replay the join before exporting. The timing depends on your recording.

</details>

[Planner’s Desk](https://demyth.info/skills/) · 阿祖不看 TVC · [AGPL-3.0](LICENSE)

## 安装

在项目文件夹里，把下面这段话发给有终端权限的 AI 助手。

> 请在当前项目安装 planners-review-core、video-craft。从 github.com/thePlannerIvan 下的同名仓库逐个用 npx skills add 安装。请准备 Node.js 22+、Python 3.9+、FFmpeg 和 ffprobe，安装 Review Core 及 video-craft 的 Python 依赖。按 install.md 检查转写服务或本地 mlx-whisper。 请检查依赖和工具能否运行，再告诉我怎样打开结果。

使用 DeepSeek Harness 时，可在 [Planners Form](https://github.com/thePlannerIvan/planners-form) 勾选 planners-review-core、video-craft。本机运行环境仍需单独准备。

<details>
<summary>手动安装（macOS / Linux，项目根目录）</summary>

请准备 Node.js 22+、Python 3.9+、FFmpeg 和 ffprobe，安装 Review Core 及 video-craft 的 Python 依赖。按 install.md 检查转写服务或本地 mlx-whisper。

```bash
npx skills add https://github.com/thePlannerIvan/planners-review-core --skill planners-review-core -y
npx skills add https://github.com/thePlannerIvan/video-craft --skill video-craft -y
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .agents/skills/video-craft
ffmpeg -version
ffprobe -version
node --version
python .agents/skills/video-craft/helpers/_internal/probe_env.py
```

</details>

## 第一次使用

> 用 $video-craft 打开项目里的 take.mp4，先检查转写方式，未经我同意不要上传。生成逐字稿后打开剪辑工作台，我要删掉「我重新说一遍」并回放接点，先别导出。

先录一段可以公开的短片，保存为 take.mp4，放进项目文件夹。试着读「以前录口播，我一说错就重来。我重新说一遍。现在说错了，我会停一下，只重录这一句。」每句之间稍停一下，方便听出接点。

按[环境与转写设置](install.md)选择豆包 SeedASR 或 ElevenLabs Scribe。在线转写会将音频发给服务方，凭据请在本机配置。支持 MLX 的 Mac 也可用本地模型。若提示未配置转写，请先选定一种方式，检查相应环境再重试。若安装路径不同，把命令中的 .agents/skills 换成实际路径。

在工作台拖选第二句，核对删除标记，点「应用剪辑」。请助手重建逐字稿，从第一句末尾开始回放，确认下一句直接接「红线是周末」。原片保留，确认剪点后再制作字幕和画面。

[查看逐字剪辑工作台](assets/showcase/cut-workbench.png) · [查看画面审阅工作台](assets/showcase/visual-review.png)

[技术说明](TECHNICAL.md) · [使用规则](SKILL.md)

## 品牌边界、开源协议与商业合作

- **许可协议**：本项目原创代码、工作台界面与文档以 [AGPL-3.0-only](LICENSE) 发布，可商业使用；若分发修改版或通过网络对外提供服务，须公开对应源码。上游起源于 MIT 许可的 `browser-use/video-use` 与 `ConardLi/garden-skills`，完整第三方版权声明与 MIT 原文见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- **署名与商标**：请保留 [NOTICE](NOTICE) 中的作者与来源信息；品牌与源码识别保留在 Skill 与工程审阅工作台，默认不写入最终成片或客户交付视频。修改或衍生版本请标注 fork 且不得暗示官方背书，详见 [TRADEMARK.md](TRADEMARK.md)，安全说明见 [SECURITY.md](SECURITY.md)。
- **商业支持**：企业定制视觉风格包、私有化语音/渲染工作流集成或闭源商业授权，请联系 `Lawyif@163.com` 或访问 [demyth.info](https://demyth.info)，详见 [COMMERCIAL.md](COMMERCIAL.md)。

## 相关项目

[Board](https://github.com/thePlannerIvan/planners-board) · [Note](https://github.com/thePlannerIvan/planners-note) · [Storytelling](https://github.com/thePlannerIvan/storytelling) · [Review Core](https://github.com/thePlannerIvan/planners-review-core)
