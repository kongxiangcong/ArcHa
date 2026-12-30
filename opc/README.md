# opc：专题研究引擎

安装及使用见 [仓库入口](../README.md)。本地部署入口 `python PROJECT/.archa/archa.py` 与安装后的 `opc` 使用同一 CLI。

所有命令都要求 `-p PROJECT --topic SLUG`：

| 命令 | 行为 |
| --- | --- |
| `init [--goal TEXT 或 --goal-file PATH] [--max-rounds N] [--template default或pim] [--git-worktrees]` | 初始化专题，不覆盖已有目标、状态或配置；空目标不能运行 |
| `check` | 只读校验 Worker 配置 |
| `step` | 执行一次 Expert、Executor 或收尾调用 |
| `run [--debug-probes / --no-debug-probes]` | 执行到领域终态、探针断点或调用失败 |
| `stop` | 停止当前调用并等待归属进程结束 |
| `revise --feedback "方向意见"` | 在调试断点由 Expert 重拟当前探针，保持轮次和预算；失败保留正式提案 |
| `resume [--add-rounds N] [--debug-probes / --no-debug-probes]` | 恢复提交，显式解除已处理阻塞，按需追加预算并继续 |
| `status [--after-seq N] [--timeout SECONDS]` | 只读查看专题，按需从游标续读正式发布 |
| `report` | 从已有材料生成专题内 `PROGRESS_LOG.md`，不调用 Worker |

退出码：一般成功为 0，输入或执行错误为 2；`run`/`resume` 分别以 0、3、4、5 表示 `COMPLETED`、`IN_PROGRESS`、`BLOCKED`、`BUDGET_EXHAUSTED`。正常探针断点等待返回 0（专题仍为 `IN_PROGRESS`）。预算耗尽不是调用失败，也不表示目标已完成。

`--debug-probes` 在专家提交探针后、Executor 派发前正常结束并释放锁。设置保存在专题 `.debug-probes` 标记中；后续 `run`/`resume` 执行当前探针，到下一探针再次停下。首次启用时已有待执行探针也会先停下供检查。`--no-debug-probes` 显式恢复自动运行；`step` 仍只派发一次角色。`status` 的 `debug_probes` 表示选项，`probe_breakpoint` 表示无错误且空闲的探针等待。

### 可选的 Git 候选轮次

在 Git 工程根目录为专题运行 `init --git-worktrees`，可在首份探针发布前启用。专题的 `.git-worktrees` 记录私有 Git 引用和启用时的已提交 HEAD。原工作区的未提交修改不参与实验。

Expert 在探针首行写 `WORKSPACE: read-only` 或 `WORKSPACE: git-worktree`。只读调查沿用原工程目录；修改源码的探针从专题基线建立独立的 detached worktree。Executor 在其中保留受测源码，将验证输出写在轮次目录。ArcHa 收录已跟踪和新增的非忽略文件；若忽略的源码也是实验输入，Executor 需显式暂存。构建缓存可随候选清理。

每轮的 `candidate.json` 记录基线、候选提交和 Git 处置状态，`candidate.patch` 保存可用 `git apply --binary` 重放的差异。如果 worktree 干净且 HEAD 仍在基线，可提交诊断结果，由 Runtime 在发布时清理 worktree。Expert 的裁决及理由发布到被审核轮的 `decision.json`。接受会推进专题私有引用，拒绝保留原基线。Runtime 在派发下一次执行前确认私有引用仍指向正式基线。处置结束后移除该轮 worktree。用户自行决定何时把已采纳提交合入工作分支。Git 拒绝清理时，排除错误后用 `resume` 续发原交付。

非 Git 专题可以在 `outcome.json` 中将已隔离保留的受测对象提交为候选，提供相异的 `baseline_ref` 和 `candidate_ref`。本地相对引用以专题目录为根，发布时须存在。首次比较沿用专题约定，后续候选须基于最近一次已接受的候选，尚未接受候选时沿用初始基线。Runtime 将正式引用交给下一 Executor，具体构建和复用方法由专题定义。原地修改无法保留基线和受测版本时，须报告这个限制。

工程 `.archa/workers.json` 优先；缺省使用 [分发配置](scaffold/workers.json)，两个角色均为 Codex。例如自定义 Executor：

```json
{
  "expert": {"provider": "codex", "model": "gpt-6.1-sol", "reasoning_effort": "medium"},
  "executor": {
    "provider": "custom",
    "command": ["python", "investigate.py", "{output_file}"],
    "timeout_seconds": 300
  }
}
```

所有角色从 stdin 读取任务并自行写入协议文件；stdout/stderr 仅进入原始日志。非零退出、超时或空输出均不发布结果。命令不隐式经过 shell。

运行模块职责：`core/engine.py` 调度与预算，`core/workspace.py` 状态及成果发布，`core/topic_control.py` 工程执行身份与停止，`adapters/worker.py` 暂存产物与调用，`adapters/providers.py` 配置及命令构造，`adapters/prompts.py` 角色上下文，`log.py` 按需报告。OS 进程树与独占锁由 `core/platform.py` 和 `core/windows.py` 提供。

历史数据不迁移；旧契约、Run、账本、Reviewer、晋升、工具拦截及暂停接口已退役。研究完成不意味着独立审核通过、合并或发布。

## Worker 协议

配置直接包含 `expert`、`executor`；各角色必须指定 `provider`（`codex`、`dsh` 或 `custom`）。可选 `model`（空字符串表示 CLI 默认值）、`timeout_seconds`（默认 1800 秒，正的有限数值）、字符串映射 `env`。`reasoning_effort`、`max_transient_retries`（默认 2，范围 0..10）与 `retry_delay_seconds`（默认 30，正的有限数值）只适用于 Codex；`command` 只适用于 custom，必须是非空 argv 数组。未知字段、不支持的选项、错误类型与不可用变量直接报错。`check` 只校验配置，不调用模型，也不证明任务环境就绪。

| custom 命令模板变量 | 含义 |
| --- | --- |
| `{workdir}` | 进程工作目录；代码候选使用本轮 worktree，其余使用目标工程目录 |
| `{topic_dir}` | 专题目录 |
| `{prompt_file}` | 本次调用的实际提示文件；任务仍接入 stdin |
| `{output_file}` | Expert 临时探针、Executor 临时结果；收尾时为临时状态 |
| `{state_file}` | Expert 临时状态；Executor 读取的正式状态 |
| `{model}` | 必须明确配置非空模型；不使用此变量时无需填写 |

模板按 argv 元素渲染，不提供 shell 转义；字面大括号写作 `{{` 与 `}}`。显式调用 shell 时由配置者负责引用。所有 Provider 完整继承宿主环境并叠加 `env`，沿用本机 HOME、登录与工具链。Codex 使用无状态、非交互 `exec --ephemeral --json`，继承用户 CLI 权限配置；权限不足直接失败，不自动放宽重试；仅对明确识别的 429/限流/5xx/网络重置等瞬态错误按 `max_transient_retries` 与 `retry_delay_seconds`（支持 `Retry-After` 且响应 `stop` 中断）冷却重试，stdout 与 stderr 分流保存（非空时保留 `worker.stderr.log`）。DSH 使用 `dsh --profile headless --json -`，指定模型时通过临时 `--patch` 加载原生 `internal/config` 钩子，仅覆盖 `agent-default-model` 的 model，保留本机 provider、reasoningEffort 与配置表达式；调用结束删除补丁及模块。DSH 0.2.2-rc.1 的普通补丁会替换整个 config，不能用仅含 model 的补丁模拟深合并；模型为空不传补丁，继承本机配置。仅选择 DSH 时才需要安装和配置它。DSH headless 默认使用 API-key 路由，不默认启用交互登录存储；请按本机 DSH 配置设置认证。引擎不复制 HOME、登录文件或 CLI 会话，也不自动改变认证及权限配置。后续轮次可直接切换 Provider，继续读取专题权威材料。不要将 Codex `-o` 指向协议文件，它会用最终聊天摘要覆盖文件。

Expert 根据已有证据写 `STATE.md` 认知正文与 `decision.json`，继续时同时写 `probe.md` 交给 Executor 执行。Runtime 生成正式状态标题和授权预算。决策包含 `status`，待审候选还需提供 `verdict` 对象，其 `decision` 值为 `accept` 或 `reject`，`reason` 为非空理由。审核诊断结果时省略 `verdict`。按专题约定选填 `policy_state` 对象。读时沿用最近一次正式发布的快照，接受候选、策略结算和研究完成由 Expert 分别判断。

Executor 在暂存目录写 `result.md` 与 `outcome.json`。纯调查、负结果和有效实验限制可交付 `{"kind":"diagnostic"}`。有待审候选的结果交付 `{"kind":"candidate"}`，引用式候选还需上述基线和候选字段。结果的首个内容区块 `## Handoff` 简述观测和校验、认知变化、适用或重开条件及证据位置。长表、命令和 Trace 通过路径按需阅读。

暂存目录只放角色协议文件，原始证据和辅助材料保存在轮次目录。Worker 正常退出且归属进程结束后，Runtime 集中验证交付。有效正文遇到结构问题时，同一角色可在原暂存目录补交一次。修复仅接收错误、草稿路径与补交指令，保留原实测。超时、异常退出、制品丢失或再次交付失败会终止调用。实验正确性失败进入结果证据，由 Expert 裁决。原始 stdout/stderr 留在日志。每次调用的 Prompt、日志、Trace、回执（含耗时与观测到的 Token 用量）及失败草稿在轮次 `.attempts/` 内按次保存，成功回执引用正式成果。

### Worker configuration migration

升级固定运行时不会覆盖已有工程配置或研究材料。旧配置在派发前拒绝；请手工编辑 `.archa/workers.json`：

1. 删除外层 `roles`，将 `expert`、`executor` 移至顶层。
2. 将 `preset: "codex"` 改为 `provider: "codex"`。自定义命令增加 `provider: "custom"`；`scripted` 预设已删除，确定性脚本按 custom 文件协议接入。
3. 删除 `input_mode`、`output_mode`；脚本从 stdin 读取正文，写入 `{output_file}`／`{state_file}`，不能仅打印结果。`{prompt_file}` 仍可作为路径参数。
4. 保留模型、超时和环境覆盖；`reasoning_effort` 仅保留在 Codex 角色。custom 仅支持上表变量，使用 `{model}` 时须提供非空模型。
5. 运行 `check` 验证配置。仅当专题已有当前交付契约所需材料时才能继续执行。历史专题可只读查看。

## 专题材料与状态约束

`.archa/topics/<topic>/` 中 `GOAL.md` 保存目标、范围、环境入口和完成判据，`STATE.md` 保存当前认知与实时状态。`steps/step-01/` 起逐轮保存探针、结果、outcome、审核与证据。`PROGRESS_LOG.md` 是按需生成的阅读报告。模板由 [templates.py](scaffold/templates.py) 定义。

状态文件以 `# Exploration State` 开头，紧随唯一的 `STATUS:` 和 `MAX_ROUNDS:` 元数据行，再以空行分隔正文。缺失、重复、非法头直接报错。预算为正整数，由引擎保留授权值，Expert 不能修改。认知正文按事实与边界、机制模型、条件化关闭分支、待解问题与阻塞、最近认知演进组织。

| 状态 | 含义及继续条件 |
| --- | --- |
| `IN_PROGRESS` | 目标未完成，按正式轮次文件派发；不表示进程正在运行 |
| `COMPLETED` | Expert 判断目标达成；只读返回，拒绝追加预算和重开 |
| `BLOCKED` | Expert 判断缺少条件且无可行替代；补齐条件后显式 `resume` |
| `BUDGET_EXHAUSTED` | 末轮已消化但目标未完成；显式追加授权轮数后继续 |

`result.md` 和 `outcome.json` 完成发布计为已执行一轮。正式 `decision.json` 计为已审核一轮。只有日志或暂存材料的步骤可复用。正式轮次须按规范连续编号，最多最后一轮只有探针。旧专题缺少新协议记录时，审核与候选信息显示未知。专题阻塞由 Expert 根据缺少的研究条件判断。

先恢复提交，再推导下一动作：无轮次由 Expert 出题；有探针无结果由 Executor 执行；结果已提交且预算尚有余量由 Expert 消化并决定下一问；达到上限后只做收尾消化，不派发实验。普通 Expert 只提交 `IN_PROGRESS`、`COMPLETED` 或 `BLOCKED`；收尾先判断目标，达成则完成，否则为预算耗尽并保留阻塞条件。

追加预算在持锁下原子更新累计上限，保留历史用量；耗尽可转回 `IN_PROGRESS`，阻塞仍需显式恢复。预算检查先于派发，人工降低预算至已用量以下或无法覆盖待执行探针时报告具体错误并保留现场。

Expert 审核时读取目标、当前认知、Handoff、outcome、候选身份（Git 模式附带 `diff --stat`）、有效策略及剩余预算。缺少 Handoff 时交接完整结果和原探针。初次出题读取环境入口，重拟读取待执行探针及用户方向意见。Executor 收到本轮探针和正式基线；探针中可选以 `READ: 相对路径[:起始行-结束行]` 指定高价值文件切片（受总字节上限约束，不中断派发），专题目录下可选 `CONTEXT.md`（≤16 KiB）作为静态共享上下文置于固定前缀区。长命令和 case 说明可放在 `RUNBOOK.md`，讨论准备或首轮 Executor 可执行其中的短就绪检查并记录回执。认知正文按来源轮次替换过时认识，保留否定结果适用条件及重新打开的条件。[角色提示](adapters/prompts.py) · [专题工作区决策](../docs/adr/0001-topic-workspace.md)

## 独占、提交与恢复

同一工程（含不同专题）最多一个执行者。运行、单步、恢复、追加预算和恢复清理持有稳定 `.archa/.run.lock` 文件上的 OS 独占锁；文件存在不表示持锁，不能用 PID 检查替代锁，也不在持锁期间删除或替换锁文件。`status` 只读，不清理或派发。

当前执行描述记录专题、角色、轮次、时间、归属进程及停止状态，完整发布；它不是锁。引擎负责正常停止及清理，`stop`只请求并等待归属进程树结束、恢复完成和锁释放。重复停止不影响后续新运行。崩溃恢复先取得独占权再处理可确认归属的残留进程；无法确认旧执行结束时明确报错并禁止派发，不按裸 PID 盲目终止进程。停止是中断当前调用，不是等本轮结束后暂停。

`status` 与 Observer 共享活动视图。`execution_lock_held` 表示工程锁占用，无法读取时为 `null`。确认归属后，`active_topic` 给出持锁专题，本专题显示 `running` 或 `stopping`，其他专题显示 `other_topic`。锁空闲且确认仅余残留记录时显示 `stale`，无法确认归属或退出情况时显示 `unknown`。`execution` 仅提供当前查询专题的记录。Linux 结合内核 `flock` 持有者和控制进程出生标识确认归属。

交付验证后，Runtime 将暂存目录改名为 prepared commit。Executor 的 `.staging.result.commit` 在必要的 Git 快照后依次发布 outcome 和结果。Expert 审核的 `.staging.review.commit` 先完成物理候选处置，再依次发布被审核轮的决策、当前 STATE 和必要的下一探针。普通 Expert 审核上一轮，收尾审核当前轮并写入实际终态。初次出题、重拟和追加预算后已审核的轮次使用 `.staging.commit` 发布当前状态和必要探针。

提交标记清除后才公开本次更新。恢复持有工程锁并确认旧进程已结束，续完已准备提交，跳过已完成的替换，再派发下一角色。快照或候选处置失败保留原交付供恢复。尚未准备的调用可以重新执行。恢复保证覆盖进程中断。

人工修改须在正常停止并完成提交恢复后进行。普通恢复沿用待执行探针；明确纠偏的步骤以 [讨论技能](../skills/archa-discuss/SKILL.md) 为准。保留已完成轮次、状态头和授权预算；删除待执行探针不会撤销已提交认知或工程副作用，实质换题新建专题。报告要求无活跃执行或待发布提交，离线读取材料，不调用 Worker、不改变权威内容。

## 部署与观察边界

项目本地部署、固定运行时显式升级及配置保留见 [仓库入口](../README.md)。部署文件清单只维护在 [initialize.py](../skills/archa-discuss/scripts/initialize.py) 的 `RUNTIME_FILES`，安装器复用；包含传递依赖与模板资源。

`status` 显示已执行轮次、已审核轮次、待审候选、正式基线和专题状态。原始日志和以 `.events.jsonl` 保存的事件归档随尝试保留。Trace 的 `completed` 表示进程零退出，正式产物的发布情况以回执为准。旧日志可继续读取。

使用 `status --after-seq 0 --timeout 30` 等待首次发布，之后将已读序号传给 `--after-seq`。第 N 轮结果和审核的序号分别为 `2N−1` 和 `2N`，审核通知读取该轮的历史决策。响应包含 `notifications`、`latest_seq` 与 `timed_out`。发生错误时立即返回原因，其余情况等到发布结束且有新通知或专题终止，最多等到指定超时。省略超时可立即续读。
