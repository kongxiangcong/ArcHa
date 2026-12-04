# 01: 发布并审核一次诊断轮

Status: ready-for-agent
Blocked by: None (can start immediately)

**What to build:** 用户通过专题 CLI 完成出题、诊断和收尾，中断后可继续原轮次。

- [ ] Expert 提交认知正文与决策，Runtime 生成状态头与预算。继续研究须有探针，必需交付在进入 prepared commit 前集中校验。
- [ ] Executor 先发布 outcome 再发布结果，完成后计一轮。普通审核归入上一轮，收尾审核归入本轮并保存归一化终态。初次出题、重拟与追加预算后的重新选题均保留已有审核事实。
- [ ] 通过部署后的 CLI 在两类提交的文件替换与标记清理处注入中断。发布中扣住未完成更新，重启续完原提交再派发。旧格式专题尝试继续执行时明确报告缺失的交付。
