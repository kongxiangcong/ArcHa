// PROTOTYPE — shared helpers for concise canvas headlines, metric badges, and cycle sparkline.
import type { Material, Role, Round, TopicDetail } from "../types";

export type Tone = "wait" | "run" | "done" | "block" | "idle";

export const pad = (n: number) => String(n).padStart(2, "0");

export const roleShort: Record<Role, string> = {
  expert: "Expert",
  executor: "Executor",
  expert_revise: "Expert · 修订",
  expert_finalize: "Expert · 收尾",
};

const GENERIC = /^(探针|结果|probe|result|goal|exploration state)\s*[:：·\-—]?\s*/i;

export function doc(round: Round | undefined, name: string) {
  return round?.materials.find((item) => item.name === name);
}

/** Concise 1-line headline for canvas nodes (keeps canvas text minimal). */
export function headline(item: Material | undefined, fallback = "等待生成"): string {
  if (!item) return fallback;
  const title = (item.excerpt?.title ?? "").replace(GENERIC, "").trim();
  if (title && item.excerpt?.title !== item.name) return title;
  const text = (item.excerpt?.text ?? "").trim();
  if (!text) return fallback;
  return text.split(/(?<=[。.!?！？])/)[0] || text.slice(0, 48);
}

export type MetricBadge = {
  label: string;
  value: string;
  tone: "good" | "neutral" | "warn";
};

function fmtNum(raw: string): string {
  const n = Number(raw.replace(/,/g, ""));
  if (!Number.isFinite(n)) return raw;
  if (n >= 10000) return `${(n / 1000).toFixed(1)}k`;
  return n.toLocaleString();
}

/** Extract lightweight performance metric badges from result.md excerpt. */
export function extractMetrics(item: Material | undefined): MetricBadge[] {
  if (!item?.excerpt) return [];
  const src = `${item.excerpt.title} ${item.excerpt.text}`;
  const badges: MetricBadge[] = [];

  const layerMatch = src.match(/layer_cycles\s*(?:均值|基线|[=:：])?\s*([0-9][0-9,]{2,})/i);
  if (layerMatch) {
    badges.push({ label: "layer", value: fmtNum(layerMatch[1]), tone: "neutral" });
  }

  const totalMatch = src.match(
    /total_cycles\s*(?:从\s*[0-9,]+\s*降至|[=:：])?\s*([0-9][0-9,]{2,})/i,
  );
  if (totalMatch) {
    badges.push({ label: "total", value: fmtNum(totalMatch[1]), tone: "neutral" });
  }

  const dmaMatch = src.match(
    /dma_wait_cycles\s*(?:均值)?\s*(?:从\s*[0-9,]+\s*降至|[=:：])?\s*([0-9][0-9,]{2,})/i,
  );
  if (dmaMatch) {
    badges.push({ label: "dma_wait", value: fmtNum(dmaMatch[1]), tone: "neutral" });
  }

  const deltaMatch = src.match(/([−\-+]\d+(?:\.\d+)?%)/);
  if (deltaMatch) {
    const val = deltaMatch[1];
    badges.push({
      label: "vs 基线",
      value: val,
      tone: val.startsWith("+") ? "warn" : "good",
    });
  } else {
    const downMatch = src.match(/下降\s*(\d+(?:\.\d+)?%)/);
    if (downMatch) {
      badges.push({ label: "vs 基线", value: `−${downMatch[1]}`, tone: "good" });
    }
  }

  if (/\bPASS\b/i.test(src) || /通过/.test(src)) {
    badges.push({ label: "校验", value: "PASS", tone: "good" });
  } else if (/\bFAIL\b/i.test(src)) {
    badges.push({ label: "校验", value: "FAIL", tone: "warn" });
  }

  return badges.slice(0, 3);
}

export type CyclePoint = { round: number; label: string; value: number };

/** Extract cycle numbers across completed rounds for the top sparkline. */
export function extractCycleSeries(detail: TopicDetail): CyclePoint[] {
  const points: CyclePoint[] = [];
  for (const r of detail.rounds) {
    const res = doc(r, "result.md");
    if (!res?.excerpt) continue;
    const src = `${res.excerpt.title} ${res.excerpt.text}`;
    const patterns: [string, RegExp][] = [
      ["layer_cycles", /layer_cycles\s*(?:均值|基线|[=:：])?\s*([0-9][0-9,]{2,})/i],
      ["total_cycles", /total_cycles\s*(?:从\s*[0-9,]+\s*降至|[=:：])?\s*([0-9][0-9,]{2,})/i],
      ["dma_wait", /dma_wait_cycles\s*(?:均值)?\s*(?:从\s*[0-9,]+\s*降至|[=:：])?\s*([0-9][0-9,]{2,})/i],
    ];
    for (const [label, re] of patterns) {
      const m = src.match(re);
      if (m) {
        const value = Number(m[1].replace(/,/g, ""));
        if (Number.isFinite(value)) {
          // If result text mentions baseline "从 X 降至 Y", seed a baseline point on first hit
          const fromMatch = src.match(
            new RegExp(`${label.split("_")[0]}[^0-9]*从\\s*([0-9][0-9,]{2,})\\s*降至`, "i"),
          );
          if (fromMatch && points.length === 0) {
            const baseVal = Number(fromMatch[1].replace(/,/g, ""));
            if (Number.isFinite(baseVal)) {
              points.push({ round: 0, label: "基线", value: baseVal });
            }
          }
          points.push({ round: r.number, label: `R${pad(r.number)}`, value });
          break;
        }
      }
    }
  }
  return points;
}

export function phase(d: TopicDetail): { label: string; tone: Tone; next: string } {
  if (d.activity === "stopping")
    return { label: "停止中", tone: "run", next: "等待进程结束" };
  if (d.execution)
    return {
      label:
        d.execution.role === "executor"
          ? "Executor 运行中"
          : d.execution.role === "expert_revise"
            ? "Expert 修订中"
            : "Expert 工作中",
      tone: "run",
      next: `${roleShort[d.execution.role]} · R${pad(d.execution.round)}`,
    };
  if (d.status === "COMPLETED")
    return { label: "研究完成", tone: "done", next: "目标已回答" };
  if (d.status === "BLOCKED")
    return { label: "专题阻塞", tone: "block", next: "需补齐条件" };
  if (d.status === "BUDGET_EXHAUSTED")
    return { label: "轮数耗尽", tone: "block", next: "追加轮数继续" };
  if (d.probe_breakpoint)
    return { label: "断点等待", tone: "wait", next: "等待批准或修订探针" };
  if (d.next_action === "executor")
    return { label: "待执行", tone: "idle", next: "继续将执行当前探针" };
  return { label: "已暂停", tone: "idle", next: "继续将生成下一探针" };
}
