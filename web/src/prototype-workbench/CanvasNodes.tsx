// PROTOTYPE — Custom React Flow nodes, inline breakpoint controls, and cycle sparkline.
import { useState } from "react";
import {
  BaseEdge,
  EdgeLabelRenderer,
  Handle,
  Position,
  getBezierPath,
  type EdgeProps,
  type NodeProps,
} from "@xyflow/react";
import { api } from "../api";
import type { TopicDetail } from "../types";
import type { CyclePoint, MetricBadge } from "./metrics";

export type AnchorNodeData = {
  kind: "goal" | "state";
  title: string;
  summary: string;
  badge?: string;
  selected?: boolean;
  handles?: { source?: Position; target?: Position };
};

export type RoleNodeData = {
  role: "expert" | "executor";
  round: number;
  title: string;
  statusLabel: string;
  statusTone: "done" | "run" | "wait" | "idle";
  badges: MetricBadge[];
  revised?: boolean;
  evidenceCount?: number;
  hasTrace?: boolean;
  onOpenTimeline?: () => void;
  handles?: { source?: Position; target?: Position };
};

export type BreakpointNodeData = {
  detail: TopicDetail;
  control: boolean;
  handles?: { source?: Position; target?: Position };
};

export type BreakpointEdgeData = {
  detail: TopicDetail;
  control: boolean;
};

/* ---------- Inline Breakpoint Controls (Phase 2) ---------- */

export function BreakpointActions({
  detail,
  control,
  compact = false,
}: {
  detail: TopicDetail;
  control: boolean;
  compact?: boolean;
}) {
  const [revising, setRevising] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [pending, setPending] = useState("");
  const [err, setErr] = useState("");

  const active = detail.activity === "running" || detail.activity === "stopping";

  const runAction = async (kind: "approve" | "revise" | "stop") => {
    setPending(kind);
    setErr("");
    try {
      if (kind === "approve") {
        await api.resume(detail.topic, undefined, detail.debug_probes);
      } else if (kind === "revise") {
        if (!feedback.trim()) return;
        await api.revise(detail.topic, feedback.trim());
        setFeedback("");
        setRevising(false);
      } else if (kind === "stop" && detail.execution) {
        await api.stop(detail.topic, detail.execution.id);
      }
    } catch (e) {
      setErr(String(e));
    } finally {
      setPending("");
    }
  };

  if (!control) {
    return (
      <div className={`cv-bp-card ${compact ? "cv-bp-compact" : ""} nodrag nopan`}>
        <span className="cv-bp-pill">探针断点 · 只读</span>
      </div>
    );
  }

  return (
    <div
      className={`cv-bp-card ${compact ? "cv-bp-compact" : ""} ${active ? "cv-bp-running" : ""} nodrag nopan`}
      onClick={(e) => e.stopPropagation()}
    >
      <div className="cv-bp-head">
        <span className="cv-bp-dot" />
        <strong>{active ? "执行中" : "探针断点"}</strong>
        <span className="cv-bp-sub">
          {active ? "可随时中断" : "确认后交由 Executor"}
        </span>
      </div>

      {!revising ? (
        <div className="cv-bp-btns">
          {!active && (
            <>
              <button
                className="cv-btn-primary"
                disabled={!!pending}
                onClick={() => runAction("approve")}
              >
                {pending === "approve" ? "启动中…" : "批准继续"}
              </button>
              {detail.debug_probes && detail.next_action === "executor" && (
                <button
                  className="cv-btn-ghost"
                  disabled={!!pending}
                  onClick={() => setRevising(true)}
                >
                  反馈修订
                </button>
              )}
            </>
          )}
          {active && detail.execution && (
            <button
              className="cv-btn-danger"
              disabled={!!pending || detail.activity === "stopping"}
              onClick={() => runAction("stop")}
            >
              {pending === "stop" ? "停止中…" : "停止执行"}
            </button>
          )}
        </div>
      ) : (
        <div className="cv-bp-revise">
          <textarea
            rows={2}
            placeholder="输入方向反馈，例如：先验证 16×16 分块或限制修改范围…"
            value={feedback}
            onChange={(e) => setFeedback(e.target.value)}
            disabled={!!pending}
            autoFocus
          />
          <div className="cv-bp-btns">
            <button
              className="cv-btn-primary"
              disabled={!!pending || !feedback.trim()}
              onClick={() => runAction("revise")}
            >
              {pending === "revise" ? "提交中…" : "提交修订"}
            </button>
            <button
              className="cv-btn-ghost"
              disabled={!!pending}
              onClick={() => {
                setRevising(false);
                setFeedback("");
              }}
            >
              取消
            </button>
          </div>
        </div>
      )}
      {err && <div className="cv-bp-err">{err}</div>}
    </div>
  );
}

/* ---------- Custom React Flow Nodes ---------- */

export function AnchorNode({ data, selected }: NodeProps) {
  const d = data as unknown as AnchorNodeData;
  return (
    <div
      className={`cv-node cv-node-anchor cv-anchor-${d.kind} ${selected ? "is-selected" : ""}`}
    >
      {d.handles?.target && (
        <Handle type="target" position={d.handles.target} className="cv-handle" />
      )}
      <div className="cv-node-top">
        <span className="cv-node-tag">{d.kind === "goal" ? "GOAL" : "STATE"}</span>
        {d.badge && <span className="cv-pill cv-pill-muted">{d.badge}</span>}
      </div>
      <div className="cv-node-title cv-clamp-2">{d.summary}</div>
      {d.handles?.source && (
        <Handle type="source" position={d.handles.source} className="cv-handle" />
      )}
    </div>
  );
}

export function RoleNode({ data, selected }: NodeProps) {
  const d = data as unknown as RoleNodeData;
  return (
    <div
      className={`cv-node cv-node-role cv-role-${d.role} cv-state-${d.statusTone} ${selected ? "is-selected" : ""}`}
    >
      {d.handles?.target && (
        <Handle type="target" position={d.handles.target} className="cv-handle" />
      )}
      <div className="cv-node-top">
        <span className="cv-role-badge">
          <span className="cv-role-dot" />
          R{String(d.round).padStart(2, "0")} ·{" "}
          {d.role === "expert" ? "Expert" : "Executor"}
        </span>
        <span className={`cv-pill cv-pill-${d.statusTone}`}>{d.statusLabel}</span>
      </div>

      <div className="cv-node-title cv-clamp-2">{d.title}</div>

      <div className="cv-node-foot">
        <div className="cv-badges">
          {d.revised && <span className="cv-metric cv-metric-neutral">已修订</span>}
          {d.badges.map((b, i) => (
            <span key={i} className={`cv-metric cv-metric-${b.tone}`}>
              <small>{b.label}</small> {b.value}
            </span>
          ))}
          {!d.badges.length && d.evidenceCount ? (
            <span className="cv-metric cv-metric-neutral">
              {d.evidenceCount} 份证据
            </span>
          ) : null}
        </div>
        {d.hasTrace && d.onOpenTimeline && (
          <button
            className="cv-trace-trigger nodrag nopan"
            title="打开动作时间线"
            onClick={(e) => {
              e.stopPropagation();
              d.onOpenTimeline?.();
            }}
          >
            时间线 ↗
          </button>
        )}
      </div>

      {d.handles?.source && (
        <Handle type="source" position={d.handles.source} className="cv-handle" />
      )}
    </div>
  );
}

export function BreakpointNode({ data }: NodeProps) {
  const d = data as unknown as BreakpointNodeData;
  return (
    <div className="cv-node-bp-wrap">
      {d.handles?.target && (
        <Handle type="target" position={d.handles.target} className="cv-handle" />
      )}
      <BreakpointActions detail={d.detail} control={d.control} />
      {d.handles?.source && (
        <Handle type="source" position={d.handles.source} className="cv-handle" />
      )}
    </div>
  );
}

/* ---------- Custom Edge with Inline Breakpoint Gate (Variant A) ---------- */

export function BreakpointEdge(props: EdgeProps) {
  const {
    id,
    sourceX,
    sourceY,
    targetX,
    targetY,
    sourcePosition,
    targetPosition,
    style,
    markerEnd,
    data,
  } = props;
  const [edgePath, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });
  const d = data as unknown as BreakpointEdgeData | undefined;
  return (
    <>
      <BaseEdge id={id} path={edgePath} style={style} markerEnd={markerEnd} />
      {d && (
        <EdgeLabelRenderer>
          <div
            style={{
              position: "absolute",
              transform: `translate(-50%, -50%) translate(${labelX}px,${labelY}px)`,
              pointerEvents: "all",
            }}
            className="nodrag nopan"
          >
            <BreakpointActions detail={d.detail} control={d.control} compact />
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

/* ---------- Lightweight Cycle Trend Sparkline (Phase 3) ---------- */

export function CycleSparkline({ points }: { points: CyclePoint[] }) {
  if (!points.length) return null;
  const values = points.map((p) => p.value);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const w = 96;
  const h = 24;
  const padX = 5;
  const padY = 4;

  const coords = points.map((p, i) => {
    const x =
      points.length === 1
        ? w / 2
        : padX + (i / (points.length - 1)) * (w - padX * 2);
    const y = padY + (1 - (p.value - min) / span) * (h - padY * 2);
    return { x, y, ...p };
  });

  const pathD = coords
    .map((c, i) => `${i === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`)
    .join(" ");

  const first = points[0].value;
  const last = points[points.length - 1].value;
  const deltaPct =
    points.length > 1 && first > 0 ? Math.round(((last - first) / first) * 100) : null;

  const fmt = (v: number) => (v >= 10000 ? `${(v / 1000).toFixed(1)}k` : String(v));

  return (
    <div className="cv-spark" title="各轮周期趋势">
      <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true">
        {coords.length > 1 && (
          <path d={pathD} fill="none" stroke="currentColor" strokeWidth="1.75" />
        )}
        {coords.map((c, i) => (
          <circle
            key={i}
            cx={c.x}
            cy={c.y}
            r={i === coords.length - 1 ? 3 : 2}
            fill="currentColor"
          />
        ))}
      </svg>
      <span className="cv-spark-val">{fmt(last)}</span>
      {deltaPct !== null && (
        <span
          className={`cv-spark-delta ${deltaPct <= 0 ? "good" : "warn"}`}
        >
          {deltaPct > 0 ? `+${deltaPct}%` : `${deltaPct}%`}
        </span>
      )}
    </div>
  );
}
