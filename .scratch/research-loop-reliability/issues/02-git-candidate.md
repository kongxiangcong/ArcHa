# 02: 裁决 Git 候选并恢复基线处置

Status: ready-for-agent
Blocked by: 01

**What to build:** 下一轮实验使用 Expert 已确认的专题私有 Git 基线。

- [ ] Executor 声明 candidate，沿用候选记录中的 base 与 commit。已有待审候选须先处置才能提交诊断结果。
- [ ] P9 类候选因回归被拒绝后保留实测证据与原基线；接受则推进私有 ref。裁决与原因归属被审核轮。
- [ ] 用 CLI 验证快照失败后保留已准备的结果与 outcome，处置完成后中断可续发原决策、状态和必要探针。恢复期间沿用已准备的裁决，确认基线后才派发。
