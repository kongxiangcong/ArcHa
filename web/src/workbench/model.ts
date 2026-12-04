import type { Material, Role, Round, Topic } from "../types";

export const roleNames: Record<Role, string> = {
  expert: "Expert",
  expert_revise: "Expert · 调整探针",
  expert_finalize: "Expert · 收尾消化",
  executor: "Executor",
};
export type Tab = "正文" | "动作时间线" | "原始日志";
export type Selection = { path?: string; step?: number; role?: Role; tab: Tab };
export const stepName = (number: number) =>
  "Step " + String(number).padStart(2, "0");
export function phase(topic: Topic) {
  if (topic.error && !topic.status) return "读取错误";
  if (topic.activity === "stopping") return "停止中";
  if (topic.activity === "other_topic")
    return topic.active_topic
      ? `其他专题运行中 · ${topic.active_topic}`
      : "其他专题运行中";
  if (topic.activity === "stale") return "有遗留执行记录";
  if (topic.activity === "unknown")
    return topic.execution_lock_held
      ? "锁已占用，执行归属未知"
      : "执行状态未知";
  if (topic.publishing) return "发布中";
  if (topic.activity === "running") return "运行中";
  if (topic.status === "COMPLETED") return "研究完成";
  if (topic.status === "BLOCKED") return "专题阻塞";
  if (topic.status === "BUDGET_EXHAUSTED") return "轮数耗尽";
  if (topic.probe_breakpoint) return "探针断点等待";
  if (topic.error) return "执行中断";
  return "待继续";
}
export function headline(material?: Material) {
  const excerpt = material?.excerpt;
  return excerpt?.title &&
    excerpt.title !== material?.name &&
    !/^(探针|结果|probe|result)$/i.test(excerpt.title)
    ? excerpt.title
    : excerpt?.text;
}
export function metrics(round: Round) {
  const result = round.materials.find((m) => m.name === "result.md")?.excerpt;
  const text = result ? result.title + " " + result.text : "";
  const cycles = Array.from(
    text.matchAll(
      /\b(layer_cycles|total_cycles|dma_wait_cycles)\b[`*\s|:=：]*(?:均值|基线)?\s*(?:从\s*[\d,]+\s*降至\s*)?([\d][\d,]*)/gi,
    ),
    (m) => ({
      name: m[1].toLowerCase(),
      value: Number(m[2].replaceAll(",", "")),
    }),
  );
  const delta = text.match(
    /(?:vs\.?\s*(?:基线|baseline)|相对基线|较基线)\s*[:：]?\s*([+−-]?\d+(?:\.\d+)?%)/i,
  );
  return {
    cycles: cycles.filter(
      (cycle, i) => cycles.findIndex((c) => c.name === cycle.name) === i,
    ),
    delta: delta?.[1],
    check: text.match(/\b(PASS|FAIL)\b/i)?.[1].toUpperCase(),
  };
}
