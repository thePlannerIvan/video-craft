# 覆盖表：`2026-12-06-video-craft-v3-2-overhaul.md`

规格的每一小节均须有负责实施的票单认领。改动规格时同步维护本表；`_maintenance/check-spec-coverage.mjs` 负责与规格正文逐节对账，漏认领或存在陈旧小节时非零退出。

| 规格节 | 负责的票 |
|---|---|
| 一、极速化管线与硬件/缓存策略 | #03, #04, #09 |
| 二、单引擎单管线瘦身与基线封存 | #01, #06, #09 |
| 三、不变量修复、属性测试引擎与形式化证明 | #01, #02, #09 |
| 四、分轨交付精简与接口防错减法 | #05, #09 |
| 五、审阅意见与出片授权分账及公共桥零改动信封契约 | #05, #08, #09 |
| 六、Bento Studio 双页工作台交互、视觉规范与双宿主适配 | #07, #08, #09 |

## 不在实现范围

规格模板自带结构章节（Problem Statement / Solution / User Stories / Implementation Decisions / Testing Decisions / Out of Scope / Further Notes）由验收标准与整体规格边界统一承接，不单独挂票。
