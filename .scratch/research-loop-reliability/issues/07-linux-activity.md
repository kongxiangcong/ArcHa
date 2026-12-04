# 07: 识别 Linux 专题活动与进程归属

Status: ready-for-agent
Blocked by: None (can start immediately)

**What to build:** 用户在 Linux 上能区分本专题和其他专题的活动，并沿用现有停止与恢复操作。

- [ ] 结合既有非阻塞锁、执行记录和可见 PID，通过状态与 Observer 入口区分本专题持锁、其他专题执行、残留记录及归属无法确认。
- [ ] 通过 Linux 上既有控制测试验证，单凭锁被占用不会将其他进程识别为本专题 Worker。归属无法确认时如实展示。
