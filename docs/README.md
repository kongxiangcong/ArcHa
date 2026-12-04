# 文档导航

当前引擎行为以 [opc/README](../opc/README.md) 和 [两入口使用流程](../README.md) 为准。设计基线、历史报告保留当时的版本和结论边界；不能用历史验证证明当前版本已经实测。

| 目录 / 文件 | 存放内容 |
| --- | --- |
| [design/](design/) | 框架设计、接入与目录规范；原根目录两份设计文档迁入这里 |
| [research/](research/) | 固定版本论文、源码与复用方案核查 |
| [discussions/](discussions/) | 用户确认的方案、纠偏与后续讨论入口 |
| [任务策略驱动改造的阶段规划](architecture-and-task-policies/ArcHa_Phased_Development_Plan.md) | 历史阶段讨论；旧执行架构已被专题工作区替代 |
| [前序方向（2026-10-29）](plans/archa-next-stage-goals.md) | 保留当时的实践与改进思路；仅作为历史背景 |
| [reviews/](reviews/) | 独立审核和复核记录；原 docs/review-*.md 迁入这里 |
| [reports/](reports/) | 可提交的验证摘要、条件、结果与证据路径 |
| [evidence/](evidence/) | 已保留的审核探针与原始证据 |
| [cross-platform.md](cross-platform.md) | Windows / Linux 使用与环境边界 |
| [validation.md](validation.md)、[integration-validation.md](integration-validation.md) | v0.1 / v0.2 历史验证索引 |

[ArcHa 框架研究循环优化提案](design/research-loop-reliability.md)（待讨论）涵盖交付与发布可靠性、候选裁决、轮间交接及研究进度展示。

历史设计入口：[框架实现方案](design/OPC%20框架实现方案.md)、[项目接入与目录规范](design/OPC%20项目接入与目录规范.md)。历史讨论见 [OPC 讨论白板](discussions/opc/winson-whiteboard.md)，历史 Windows FT06 与 onboard 记录见 [reports/README](reports/README.md)。

历史任务完成改造：[任务完成主线 spec](design/task-completion/spec.md) 与 [实施 tickets](design/task-completion/tickets.md)、[工程验证方案](design/task-completion/validation.md) 与 [开发提示词](design/task-completion/development-prompt.md)（2026-10-27；逐票实施及真实验证状态以 tickets 为准）。

历史任务成果统一：[实施 tickets 与字段归属](design/task-results/tickets.md)、[使用与升级](design/task-results/usage.md)。所述跨 Run、累计成果及审核入口已退役；当时验证状态以 tickets 为准。

测试项目统一放在 [benchmarks/](../benchmarks/README.md)：DMA 背压用于闭环冒烟；DeepStack 主线固定版本已登记，最终方向为底层建模探索，执行合同待讨论，正式测试在框架改造完成后开展。各项目的 reports 保存可提交摘要，runs 保存不提交的独立工程、账本、工作树和完整日志。旧 benchmark 工具及 FP32 包已退役，历史准备记录迁至 [reports/benchmark-preparation-20261024/](reports/benchmark-preparation-20261024/preparation-20261024.md)。已有未跟踪运行原件和缓存不随本次整理删除。

新报告注明日期、代码/合同版本、验证范围与证据来源。报告中的旧根目录文件名、绝对路径和当时的未提交状态属于历史事实；目录调整只修正文档链接，不改写历史结果。
