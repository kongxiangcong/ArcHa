import {
  Background,
  Controls,
  ReactFlow,
  Position,
  MarkerType,
  type Node,
  type Edge,
} from "@xyflow/react";
import { useState, useSyncExternalStore, type ReactNode } from "react";

import type { Round, TopicDetail, Role } from "../types";
import {
  headline,
  metrics,
  roleNames,
  stepName,
  type Selection,
} from "./model";

const narrow = window.matchMedia("(max-width: 760px)");
function subscribeWidth(listener: () => void) {
  narrow.addEventListener("change", listener);
  return () => narrow.removeEventListener("change", listener);
}

export function Canvas({
  d,
  open,
  close,
  handoff,
}: {
  d: TopicDetail;
  open: (s: Selection) => void;
  close: () => void;
  handoff: ReactNode;
}) {
  const compact = useSyncExternalStore(subscribeWidth, () => narrow.matches);
  const [measured, setMeasured] = useState<
    Record<string, { width: number; height: number }>
  >({});
  const nodes: Node[] = [],
    edges: Edge[] = [];
  const execution =
    d.activity === "running" || d.activity === "stopping"
      ? d.execution
      : undefined;
  const current = d.execution?.round || d.current_round;
  const rounds = [...d.rounds];
  if (current && d.execution && !rounds.some((r) => r.number === current))
    rounds.push({
      number: current,
      completed: false,
      materials: [],
      logs: [],
      attempts: [],
      latest_attempt: null,
    });
  const connect = (from: string, to: string, animated: boolean) =>
    edges.push({
      id: from + "/" + to,
      source: from,
      target: to,
      animated,
      type: "smoothstep",
      markerEnd: { type: MarkerType.ArrowClosed },
    });
  let y = 0;
  function card(r: Round, executor: boolean) {
    const n = r.number,
      active = execution?.round === n ? execution.role : undefined;
    const revised =
      r.materials.some((m) => m.name === "feedback.md") &&
      r.logs.some((l) => l.role === "expert_revise");
    const role: Role = executor
      ? "executor"
      : active && active !== "executor" && active in roleNames
        ? active
        : r.logs.some((l) => l.role === "expert_finalize")
          ? "expert_finalize"
          : revised
            ? "expert_revise"
            : "expert";
    const material = r.materials.find(
      (m) => m.name === (executor ? "result.md" : "probe.md"),
    );
    const evidence = r.materials.filter(
      (m) => !["result.md", "probe.md", "feedback.md"].includes(m.name),
    );
    const summary = executor ? metrics(r) : undefined;
    const select = (tab: Selection["tab"]) =>
      open({ step: n, role, path: material?.path, tab });
    return (
      <article className={executor ? "executor" : "expert"}>
        <button
          className="node-main"
          aria-label={stepName(n) + " " + (executor ? "实验结果" : "探针")}
          onClick={() => select("正文")}
        >
          <small>
            {stepName(n)} · {roleNames[role]}
          </small>
          <strong className="clamp">
            {headline(material) ||
              (material
                ? "正文为空"
                : executor
                  ? "等待实验结果"
                  : "等待提出探针")}
          </strong>
          <span className="chips">
            {executor ? (
              <>
                {summary?.cycles.map((c, i) => (
                  <span key={i}>
                    {c.name} {c.value.toLocaleString()}
                  </span>
                ))}
                {summary?.delta && <span>vs 基线 {summary.delta}</span>}
                {summary?.check && <span>{summary.check}</span>}
                <span>证据 {evidence.length}</span>
              </>
            ) : (
              revised &&
              active !== "expert_revise" &&
              !(d.current_round === n && d.error) && <span>已修订</span>
            )}
          </span>
        </button>
        <button
          className="trace-link"
          aria-label={
            stepName(n) +
            " " +
            (executor ? "Executor" : "Expert") +
            " 动作时间线"
          }
          onClick={() => select("动作时间线")}
        >
          动作时间线 ↗
        </button>
      </article>
    );
  }
  const hasHandoff = (r: Round) =>
    r.number === current &&
    !!(d.execution || d.probe_breakpoint || d.publishing);
  if (compact && rounds.length)
    return (
      <div className="round-list" aria-label="探索轮次">
        {rounds.map((r) => (
          <section key={r.number} aria-label={stepName(r.number)}>
            {card(r, false)}
            {hasHandoff(r) && handoff}
            {card(r, true)}
          </section>
        ))}
      </div>
    );
  rounds.forEach((r, i) => {
    const id = String(r.number),
      left = id + "-expert",
      right = id + "-executor";
    const running = d.activity === "running" && r.number === current;
    const control = hasHandoff(r);
    const node = (
      id: string,
      x: number,
      label: ReactNode,
      sourcePosition: Position,
      targetPosition: Position,
      className: string,
    ) =>
      nodes.push({
        id,
        position: { x, y },
        data: { label },
        // Keep measured dimensions on controlled nodes across detail polls.
        measured: measured[id],
        style: { pointerEvents: "auto" },
        sourcePosition,
        targetPosition,
        className,
      });
    node(left, 0, card(r, false), Position.Right, Position.Top, "role-card");
    node(
      right,
      558,
      card(r, true),
      Position.Bottom,
      Position.Left,
      "role-card",
    );
    if (control) {
      node(id, 302, handoff, Position.Right, Position.Left, "control-card");
      connect(left, id, running);
      connect(id, right, running);
    } else connect(left, right, false);
    if (i) connect(rounds[i - 1].number + "-executor", left, running);
    y +=
      Math.max(
        measured[left]?.height ?? 150,
        measured[right]?.height ?? 150,
        control ? (measured[id]?.height ?? 150) : 0,
      ) + 40;
  });
  return (
    <div className="stage">
      <div className="lanes">
        <span>Expert · 提出探针</span>
        <span>断点 / 交接</span>
        <span>Executor · 实验结果</span>
      </div>
      {nodes.length ? (
        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodesChange={(changes) => {
            const sizes = changes.flatMap((c) =>
              c.type === "dimensions" && c.dimensions
                ? [[c.id, c.dimensions] as const]
                : [],
            );
            if (sizes.length)
              setMeasured((previous) =>
                sizes.some(
                  ([id, size]) =>
                    previous[id]?.width !== size.width ||
                    previous[id]?.height !== size.height,
                )
                  ? { ...previous, ...Object.fromEntries(sizes) }
                  : previous,
              );
          }}
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable={false}
          nodesFocusable={false}
          edgesFocusable={false}
          onPaneClick={close}
          fitView
          fitViewOptions={{
            nodes: nodes.filter((n) =>
              n.id.startsWith(
                (current && rounds.some((r) => r.number === current)
                  ? current
                  : rounds[0].number) + "-",
              ),
            ),
            padding: 0.12,
            maxZoom: 1,
          }}
          minZoom={0.32}
          maxZoom={1.6}
        >
          <Background gap={18} size={1} />
          <Controls showInteractive={false} />
        </ReactFlow>
      ) : (
        <div className="empty-stage" onClick={close}>
          <p className="empty">尚无轮次材料</p>
        </div>
      )}
    </div>
  );
}
