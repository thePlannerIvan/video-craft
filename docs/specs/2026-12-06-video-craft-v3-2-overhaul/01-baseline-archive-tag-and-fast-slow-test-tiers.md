# 01: 历史基线归档打标（v3-hyperframes-archive）与 Fast/Slow 测试分层

**What to build:** 将现存历史未提交改动、Batch 1 完成的 13 个隐含不变量反例修复以及定稿领域词表 / ADR / Spec / 票单统一整理为一笔清晰基线提交并打上永久归档标签 `v3-hyperframes-archive`；同时建立无需额外第三方包的 Fast（<3 秒，纯逻辑 / 契约 / 属性 / 证明）与 Slow（<15 秒，并行 FFmpeg / Remotion / 浏览器）分层测试入口，并消除核心渲染模块在独立调用时对外部 `PYTHONPATH` 的硬依赖。

**Blocked by:** None (can start immediately)

**Status:** done

- [x] 仅纳入本技能目录内的有效源码、文档与单测（移除过期虚拟环境符号链接追踪，零 `.env` 或凭据文件纳入提交），完成基线存档提交并成功创建 Annotated Tag `v3-hyperframes-archive`。
- [x] 提供统一的 Fast / Slow 分层测试运行器（支持快速层、慢速层、全量与机器可读 JSON 输出，自动配置导入路径并支持慢速层多核并发执行），清晰隔离纯逻辑快测与重媒体/浏览器慢测。
- [x] 修复独立运行阶段渲染入口时的包路径解析问题，确保不额外手传导入环境变量也能正确加载内部依赖模块。
- [x] Fast 层现有纯逻辑与反例回归套件 100% 通过且总耗时控制在 3 秒以内，现有全套非遗留核心回归测试零回退。
