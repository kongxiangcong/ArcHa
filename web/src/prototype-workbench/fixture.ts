// PROTOTYPE — throwaway. In-memory fixture topics for the workbench layout prototype.
// Active only with `?fixture` in the URL: it replaces the `api` methods so the real
// App, Reader, Trace and controls run against simulated topics. Nothing is persisted.
import { api } from "../api";
import type {
  AgentEvent,
  Excerpt,
  Material,
  Overview,
  Role,
  TopicDetail,
} from "../types";

type Step = {
  files: Record<string, string>; // probe.md, result.md, evidence files
  logs: Role[];
};
type Scenario = {
  status: string;
  max_rounds: number;
  current_round: number;
  debug_probes: boolean;
  probe_breakpoint: boolean;
  execution: TopicDetail["execution"];
  goal: string;
  state: string;
  steps: Step[];
  error?: string;
};

const GOAL = `# Goal

## Objective
确认双缓冲能否把 DMA 等待移出 GEMM 内核的关键路径，并在不破坏正确性的前提下降低端到端周期。

## Scope
仅限 \`sim/\` 下的周期模型与 \`kernels/gemm_tile.c\`；不改动硬件参数。

## Environment entry
\`scripts/check.sh\` 做正确性比对；\`scripts/cycles.sh\` 输出周期统计。

## Completion criteria
两次复跑正确性检查均通过，且周期数相对基线下降有可复现数据。
`;

const state = (status: string, latest: string) => `# Exploration State
STATUS: ${status}
MAX_ROUNDS: 5

## 1. Confirmed facts and scope
关闭预取不影响正确性：check.sh 两次复跑均 PASS（64×64 tile，默认 seed）。

## 2. Mechanism model and explanations
每个 tile 计算前同步等待一次完整 DMA；等待时间与 tile 大小线性相关。

## 3. Closed branches and conditions
预取开关与正确性无关（仅在默认 seed 下验证）。

## 4. Open questions and blockers
双缓冲能否让传输与计算重叠；缓冲区翻倍是否超出 SRAM 预算。

## 5. Latest cognitive update
${latest}
`;

const probe1 = `# 关闭预取后，现有正确性检查是否仍然稳定通过？

## 假设
预取逻辑与正确性无关；若关闭后仍通过，可把它从后续变量中排除。

## 做法
在 \`sim/config.yaml\` 设 \`prefetch: false\`，运行 \`scripts/check.sh\` 两次，记录退出码与比对结果。

## 测量对象
check.sh 的逐元素比对；本轮不收集周期。
`;
const result1 = `# 两次复跑均通过

关闭预取后，\`scripts/check.sh\` 两次运行均输出 \`PASS 4096/4096\`，退出码 0。

## 适用条件
仅覆盖 64×64 tile 与默认 seed；本轮未采集周期数据，不能说明性能变化。

## 证据
- [check-run-1.txt](check-run-1.txt)
- [check-run-2.txt](check-run-2.txt)
`;
const probe2 = `# 双缓冲能否把 DMA 等待从关键路径上移走？

## 假设
当前每个 tile 计算前都要等待一次完整 DMA 传输；改为双缓冲后，第 k+1 块的传输与第 k 块计算重叠，DMA 等待周期应显著下降。

## 做法
在 \`kernels/gemm_tile.c\` 引入 ping/pong 两块缓冲，计算当前块时发起下一块传输；其余参数保持基线。

## 测量对象
\`scripts/cycles.sh\` 输出的 dma_wait_cycles 与 total_cycles，对比基线各两次；同时复跑 check.sh 确认正确性。
`;
const result2 = `# DMA 等待下降 71%，正确性保持

两次复跑 dma_wait_cycles 均值从 18,240 降至 5,296（−71%），total_cycles 从 96,512 降至 83,580（−13%）；check.sh 两次 PASS。

## 适用条件
64×64 tile、默认 seed、SRAM 预算内；剩余等待的来源尚未定位。

## 证据
- [cycles-baseline.txt](cycles-baseline.txt)
- [cycles-double-buffer.txt](cycles-double-buffer.txt)
`;
const probe3 = `# 剩余 5,296 周期等待集中在哪一段？

## 假设
剩余等待主要来自首块冷启动，而不是稳态传输带宽不足。

## 测量对象
按 tile 序号拆分的 dma_wait_cycles 分布。
`;
const result3 = `# 剩余等待集中在首块冷启动

首块等待 5,104 周期，占剩余等待的 96%；其余 tile 平均 3 周期，与 tile 数无关。

## 适用条件
单次 GEMM 调用；连续调用之间是否可隐藏首块等待未测。
`;
const probe4 = `# 提前发起首块传输，能否消除冷启动等待？

## 假设
在调用前序阶段提前发起首块 DMA，可以把 5,104 周期首块等待隐藏到前序计算之后。

## 测量对象
首块 dma_wait_cycles 与 total_cycles，对比第 02 轮双缓冲版本。
`;
const evidence = {
  "check-run-1.txt": "$ scripts/check.sh\nPASS 4096/4096\nexit 0\n",
  "check-run-2.txt": "$ scripts/check.sh\nPASS 4096/4096\nexit 0\n",
};

const OP_GOAL = `# Goal

## Objective
降低目标算子在 128×128 典型输入下的 layer_cycles，在保持数值精度误差 < 1e-5 的前提下定位并消除主要访存瓶颈。

## Scope
仅限 \`kernels/op_kernel.cc\` 与调度参数；不改动硬件仿真器配置。

## Completion criteria
layer_cycles 相对基线（142,800）下降 ≥ 20%，且精度校验两次复跑 PASS。
`;

const opState = (status: string, latest: string) => `# Exploration State
STATUS: ${status}
MAX_ROUNDS: 5

## 1. Confirmed facts and scope
基线复测稳定：layer_cycles = 142,800（访存 stall 占 61%），精度校验 PASS。

## 2. Mechanism model and explanations
内层循环未按 cacheline 对齐，导致 L1 miss 率 38.4%，成为关键路径主导瓶颈。

## 3. Closed branches and conditions
编译器 -O3 自动向量化未消除跨步访问（受限于指针别名）。

## 4. Open questions and blockers
分块 + 局部缓冲重排能否把 L1 miss 降至 10% 以下并压缩 layer_cycles。

## 5. Latest cognitive update
${latest}
`;

const opProbe1 = `# 基线剖析：layer_cycles 的主要耗时分布在哪里？

## 假设
端到端周期主要由访存 stall 而非算力吞吐主导。

## 测量对象
\`layer_cycles\`、\`l1_miss_rate\` 与 \`mem_stall_cycles\`，复跑 2 次取均值。
`;

const opResult1 = `# 访存 stall 占 61%，layer_cycles 基线 142,800

两次复跑 layer_cycles 均值 142,800（基线），mem_stall_cycles 87,108（61%），L1 miss 率 38.4%；精度校验 PASS。

## 适用条件
128×128 默认输入、单核仿真配置。

## 证据
- [profile-baseline.txt](profile-baseline.txt)
`;

const opProbe2 = `# 引入 32×32 分块与局部缓冲重排，能否将 layer_cycles 降低 25%？

## 假设
按 32×32 分块并显式消除指针别名后，L1 miss 率可降至 10% 以下，预计 layer_cycles 从 142,800 降至 ~105,000（−26%）。

## 做法
在 \`kernels/op_kernel.cc\` 中实现 32×32 tiling + \`__restrict__\`，运行精度校验与周期剖析。

## 测量对象
\`layer_cycles\` 与基线差值、\`l1_miss_rate\` 及数值最大误差。
`;

const base = {
  max_rounds: 5,
  debug_probes: true,
  probe_breakpoint: false,
  execution: null,
  goal: GOAL,
};
const scenarios: Record<string, Scenario> = {
  "op-perf-tuning": {
    ...base,
    goal: OP_GOAL,
    status: "IN_PROGRESS",
    current_round: 2,
    probe_breakpoint: true,
    state: opState("IN_PROGRESS", "基线瓶颈已锁定在访存 stall（61%）；待确认第 02 轮分块方案。"),
    steps: [
      {
        files: {
          "probe.md": opProbe1,
          "result.md": opResult1,
          "profile-baseline.txt":
            "layer_cycles 142800\nmem_stall_cycles 87108\nl1_miss_rate 38.4%\nprecision PASS (max_err=2.1e-7)\n",
        },
        logs: ["expert", "executor"],
      },
      {
        files: { "probe.md": opProbe2 },
        logs: ["expert"],
      },
    ],
  },
  "dma-breakpoint": {
    ...base,
    status: "IN_PROGRESS",
    current_round: 2,
    probe_breakpoint: true,
    state: state("IN_PROGRESS", "预取已排除；下一步验证双缓冲。"),
    steps: [
      {
        files: { "probe.md": probe1, "result.md": result1, ...evidence },
        logs: ["expert", "executor"],
      },
      { files: { "probe.md": probe2 }, logs: ["expert"] },
    ],
  },
  "dma-running": {
    ...base,
    status: "IN_PROGRESS",
    current_round: 2,
    execution: {
      id: "fx-run",
      role: "executor",
      round: 2,
      started_at: new Date(Date.now() - 42_000).toISOString(),
    },
    state: state("IN_PROGRESS", "预取已排除；下一步验证双缓冲。"),
    steps: [
      {
        files: { "probe.md": probe1, "result.md": result1, ...evidence },
        logs: ["expert", "executor"],
      },
      { files: { "probe.md": probe2 }, logs: ["expert", "executor"] },
    ],
  },
  "dma-history": {
    ...base,
    status: "IN_PROGRESS",
    current_round: 4,
    probe_breakpoint: true,
    state: state("IN_PROGRESS", "剩余等待集中在首块冷启动。"),
    steps: [
      {
        files: { "probe.md": probe1, "result.md": result1, ...evidence },
        logs: ["expert", "executor"],
      },
      {
        files: {
          "probe.md": probe2,
          "result.md": result2,
          "cycles-baseline.txt": "dma_wait_cycles 18240\ntotal_cycles 96512\n",
          "cycles-double-buffer.txt":
            "dma_wait_cycles 5296\ntotal_cycles 83580\n",
        },
        logs: ["expert", "expert_revise", "executor"],
      },
      {
        files: { "probe.md": probe3, "result.md": result3 },
        logs: ["expert", "executor"],
      },
      { files: { "probe.md": probe4 }, logs: ["expert"] },
    ],
  },
  "dma-done": {
    ...base,
    status: "COMPLETED",
    current_round: 3,
    debug_probes: false,
    state: state(
      "COMPLETED",
      "目标达成：双缓冲使 DMA 等待下降 71%，剩余等待已定位。",
    ),
    steps: [
      {
        files: { "probe.md": probe1, "result.md": result1, ...evidence },
        logs: ["expert", "executor"],
      },
      {
        files: { "probe.md": probe2, "result.md": result2 },
        logs: ["expert", "executor"],
      },
      {
        files: { "probe.md": probe3, "result.md": result3 },
        logs: ["expert", "executor", "expert_finalize"],
      },
    ],
  },
};

// Port of adapter.excerpt / adapter.reading so fixture materials match detail().
function excerpt(text: string, title = ""): Excerpt {
  const body = text
    .split("\n")
    .filter((line) => line.trim() && !/^(STATUS|MAX_ROUNDS):/.test(line))
    .map((line) => line.replace(/^\s*#{1,6}\s+/, "").trim())
    .join(" ")
    .split(/\s+/)
    .join(" ");
  return {
    title: title.slice(0, 120),
    title_truncated: title.length > 120,
    text: body.slice(0, 240) + (body.length > 240 ? "…" : ""),
    truncated: body.length > 240,
    empty: !body,
  };
}
function material(path: string, text?: string): Material {
  const name = path.slice(path.lastIndexOf("/") + 1);
  if (!name.endsWith(".md") || text === undefined) return { name, path };
  const headings = [...text.matchAll(/^#{1,6} +(.+)$/gm)];
  const title = headings[0]?.[1] ?? name;
  const body = headings[0]
    ? text.slice(headings[0].index! + headings[0][0].length)
    : text;
  const sections = headings
    .map((heading, index) => ({ heading, index }))
    .filter(({ heading }) => !heading[0].startsWith("# "))
    .map(({ heading, index }) =>
      excerpt(
        text.slice(
          heading.index! + heading[0].length,
          headings[index + 1]?.index ?? text.length,
        ),
        heading[1],
      ),
    );
  if (name === "GOAL.md") {
    const objective = sections.find(
      (part) => part.title.toLowerCase() === "objective",
    );
    if (objective) return { name, path, excerpt: objective };
  }
  return {
    name,
    path,
    excerpt: excerpt(body, title),
    ...(name === "STATE.md" ? { sections } : {}),
  };
}

const root = (topic: string) => `.archa/topics/${topic}`;
const stepDir = (topic: string, n: number) =>
  `${root(topic)}/steps/step-${String(n).padStart(2, "0")}`;
function files(topic: string): Record<string, string> {
  const s = scenarios[topic];
  const out: Record<string, string> = {
    [`${root(topic)}/GOAL.md`]: s.goal,
    [`${root(topic)}/STATE.md`]: s.state,
  };
  s.steps.forEach((step, i) => {
    for (const [name, text] of Object.entries(step.files))
      out[`${stepDir(topic, i + 1)}/${name}`] = text;
    for (const role of step.logs)
      out[`${stepDir(topic, i + 1)}/.${role}.log`] = logText(role, i + 1);
  });
  return out;
}
function logText(role: Role, n: number) {
  return [
    `{"type":"thread.started"}`,
    `{"type":"item.started","item":{"id":"c1","type":"command_execution","command":"cat steps/step-${n}/probe.md"}}`,
    `{"type":"item.completed","item":{"id":"c1","type":"command_execution","exit_code":0}}`,
    `{"type":"item.completed","item":{"id":"m1","type":"agent_message","text":"${role} 完成第 ${n} 轮工作"}}`,
  ].join("\n");
}
function status(topic: string) {
  const s = scenarios[topic];
  const completed = s.steps.filter((step) => "result.md" in step.files).length;
  const running = !!s.execution;
  return {
    topic,
    status: s.status,
    max_rounds: s.max_rounds,
    completed_rounds: completed,
    current_round: s.current_round,
    next_action:
      s.status !== "IN_PROGRESS"
        ? "none"
        : s.steps[s.current_round - 1] &&
            !("result.md" in s.steps[s.current_round - 1].files)
          ? "executor"
          : "expert",
    activity: running ? ("running" as const) : ("idle" as const),
    publishing: false,
    debug_probes: s.debug_probes,
    probe_breakpoint: s.probe_breakpoint,
    execution: s.execution,
    error: s.error,
  };
}
function detail(topic: string): TopicDetail {
  const s = scenarios[topic];
  const all = files(topic);
  const rounds = s.steps.map((step, i) => {
    const dir = stepDir(topic, i + 1);
    return {
      number: i + 1,
      completed: "result.md" in step.files,
      materials: Object.keys(step.files)
        .sort()
        .map((name) => material(`${dir}/${name}`, all[`${dir}/${name}`])),
      logs: step.logs.map((role) => ({
        role,
        ...material(`${dir}/.${role}.log`),
      })),
    };
  });
  const value = status(topic);
  const pending = rounds.find(
    (r) => r.number === value.current_round && !r.completed,
  );
  return {
    ...value,
    current_probe: pending?.materials.find((m) => m.name === "probe.md"),
    rounds,
    materials: ["GOAL.md", "STATE.md"].map((name) =>
      material(`${root(topic)}/${name}`, all[`${root(topic)}/${name}`]),
    ),
  };
}

// Simulated control flow: each step mutates in-memory state after a delay.
const later = (ms: number, fn: () => void) => setTimeout(fn, ms);
function run(topic: string, role: Role, round: number) {
  const s = scenarios[topic];
  s.execution = {
    id: `fx-${Date.now()}`,
    role,
    round,
    started_at: new Date().toISOString(),
  };
  s.probe_breakpoint = false;
  const step = s.steps[round - 1];
  if (step && !step.logs.includes(role)) step.logs.push(role);
}
function executeCurrent(topic: string) {
  const s = scenarios[topic];
  const n = s.current_round;
  run(topic, "executor", n);
  later(5000, () => {
    if (!s.execution) return;
    s.steps[n - 1].files["result.md"] =
      `# 模拟结果：第 ${String(n).padStart(2, "0")} 轮已执行\n\n原型模拟的结果摘要，供检查布局在结果发布后的变化。\n\n## 适用条件\n仅为原型数据。\n`;
    if (n >= s.max_rounds) {
      run(topic, "expert_finalize", n);
      later(3000, () => {
        s.execution = null;
        s.status = "BUDGET_EXHAUSTED";
      });
      return;
    }
    s.current_round = n + 1;
    s.steps.push({ files: {}, logs: [] });
    run(topic, "expert", n + 1);
    later(3000, () => {
      if (!s.execution) return;
      s.steps[n].files["probe.md"] =
        `# 模拟探针：第 ${String(n + 1).padStart(2, "0")} 轮要回答的问题？\n\n## 假设\n原型生成的下一份探针，用于检查断点再次出现时的布局。\n`;
      s.execution = null;
      s.probe_breakpoint = s.debug_probes;
      if (!s.debug_probes) executeCurrent(topic);
    });
  });
}

if (new URLSearchParams(location.search).has("fixture")) {
  const control = new URLSearchParams(location.search).get("control") !== "0";
  api.topics = async (): Promise<Overview> => ({
    project: "PROTOTYPE · 模拟专题",
    demo: false,
    control,
    topics: Object.keys(scenarios).map(status),
  });
  api.topic = async (topic) => detail(topic);
  api.material = async (path, offset = 0) => {
    const text = files(path.split("/")[2])[path];
    if (text === undefined) throw new Error("Material not found");
    return {
      path,
      text: text.slice(offset),
      offset,
      next_offset: text.length,
      more: false,
    };
  };
  api.events = async (topic, step, role, after_seq = 0) => {
    const has = scenarios[topic]?.steps[step - 1]?.logs.includes(role);
    const t0 = Date.now() - (step === 1 ? 180_000 : 45_000);
    const iso = (sec: number) => new Date(t0 + sec * 1000).toISOString();
    const isExec = role === "executor";
    const events: AgentEvent[] = has
      ? isExec
        ? [
            {
              seq: 1,
              ts: iso(0),
              kind: "lifecycle",
              title: "started",
              status: "ok",
              detail: `启动 ${role}（第 ${step} 轮）`,
            },
            {
              seq: 2,
              ts: iso(2),
              kind: "command",
              title: `cat .archa/topics/${topic}/steps/step-0${step}/probe.md`,
              status: "exit 0",
              detail: "读取当前探针设计与测量要求",
            },
            {
              seq: 3,
              ts: iso(9),
              kind: "tool",
              title:
                topic === "op-perf-tuning"
                  ? "apply_patch kernels/op_kernel.cc"
                  : "apply_patch kernels/gemm_tile.c",
              status: "ok",
              detail: "按探针要求应用最小实验改动",
            },
            {
              seq: 4,
              ts: iso(17),
              kind: "command",
              title:
                topic === "op-perf-tuning"
                  ? "scripts/profile_op.sh --runs 2"
                  : "scripts/cycles.sh --runs 2 && scripts/check.sh",
              status: "exit 0",
              detail:
                topic === "op-perf-tuning"
                  ? "layer_cycles=142800, mem_stall=61%, precision=PASS"
                  : "dma_wait_cycles=5296 (-71%), total_cycles=83580 (-13%), PASS 4096/4096",
            },
            {
              seq: 5,
              ts: iso(22),
              kind: "message",
              title: "写入 result.md 与证据文件",
              status: "ok",
              detail: `Executor 已汇总第 ${step} 轮测量结果并提交证据`,
            },
            {
              seq: 6,
              ts: iso(24),
              kind: "lifecycle",
              title: "completed",
              status: "ok",
              detail: null,
            },
          ]
        : [
            {
              seq: 1,
              ts: iso(0),
              kind: "lifecycle",
              title: "started",
              status: "ok",
              detail: `启动 ${role}（第 ${step} 轮）`,
            },
            {
              seq: 2,
              ts: iso(3),
              kind: "command",
              title: `cat .archa/topics/${topic}/GOAL.md STATE.md`,
              status: "exit 0",
              detail: "同步当前目标与认知状态",
            },
            {
              seq: 3,
              ts: iso(11),
              kind: "message",
              title:
                role === "expert_revise"
                  ? "根据用户反馈修订探针假设"
                  : role === "expert_finalize"
                    ? "消化最终结果并更新 STATE.md"
                    : "提出下一轮最小验证探针",
              status: "ok",
              detail: `Expert 完成第 ${step} 轮分析并生成 probe.md`,
            },
            {
              seq: 4,
              ts: iso(14),
              kind: "lifecycle",
              title: "completed",
              status: "ok",
              detail: null,
            },
          ]
      : [];
    const batch = events.filter((e) => e.seq > after_seq);
    return {
      stream: "fx",
      reset: false,
      events: batch,
      next_seq: Math.max(after_seq, events.length),
      more: false,
      diagnostic: null,
    };
  };
  api.resume = async (topic, add_rounds, debug_probes) => {
    const s = scenarios[topic];
    if (add_rounds) {
      s.max_rounds += add_rounds;
      if (s.status === "BUDGET_EXHAUSTED") s.status = "IN_PROGRESS";
    }
    if (debug_probes !== undefined) s.debug_probes = debug_probes;
    executeCurrent(topic);
    return { accepted: true };
  };
  api.revise = async (topic, feedback) => {
    const s = scenarios[topic];
    const n = s.current_round;
    run(topic, "expert_revise", n);
    later(3000, () => {
      if (!s.execution) return;
      s.steps[n - 1].files["probe.md"] += `\n## 按用户意见调整\n${feedback}\n`;
      s.execution = null;
      s.probe_breakpoint = true;
    });
    return { accepted: true };
  };
  api.stop = async (topic) => {
    scenarios[topic].execution = null;
    return status(topic);
  };
}
