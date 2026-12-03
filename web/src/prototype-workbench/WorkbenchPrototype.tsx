// PROTOTYPE — throwaway. Three structurally distinct React Flow canvas layouts
// for the ArcHa research workbench, switchable via `?variant=C|A|B`.
// C (default): Focus Canvas — full-bleed graph, top telemetry & sparkline, inline breakpoint node, slide-over 3-tab drawer.
// A: Horizontal Pipeline — left-to-right DAG with edge-mounted breakpoint gate & docked split 3-tab inspector.
// B: Swimlane Experiment — left topic/state rail + vertical Expert/Executor swimlanes + overlay 3-tab drawer.
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Background,
  BackgroundVariant,
  Controls,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  ReactFlowProvider,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { api } from "../api";
import type { Overview, Role, Round, TopicDetail } from "../types";
import {
  AnchorNode,
  BreakpointEdge,
  BreakpointNode,
  CycleSparkline,
  RoleNode,
  type AnchorNodeData,
  type BreakpointEdgeData,
  type BreakpointNodeData,
  type RoleNodeData,
} from "./CanvasNodes";
import {
  InspectorDrawer,
  type InspectorTab,
  type InspectorTarget,
} from "./InspectorDrawer";
import {
  doc,
  extractCycleSeries,
  extractMetrics,
  headline,
  pad,
  phase,
} from "./metrics";
import "./prototype.css";

export type Open = (path: string, trace?: boolean) => void;
type Props = {
  detail: TopicDetail;
  overview?: Overview;
  topic: string;
  setTopic: (topic: string) => void;
  open: Open;
};

export const variants = [
  { key: "C", name: "焦点画布" },
  { key: "A", name: "横向脉络" },
  { key: "B", name: "双泳道实验台" },
];

const nodeTypes = {
  anchor: AnchorNode,
  role: RoleNode,
  breakpoint: BreakpointNode,
};

const edgeTypes = {
  breakpointEdge: BreakpointEdge,
};

function useNow() {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  return now;
}

function makeTarget(
  detail: TopicDetail,
  nodeId: string,
  defaultTab: InspectorTab = "doc",
): InspectorTarget | null {
  if (nodeId === "goal") {
    const m = detail.materials.find((x) => x.name === "GOAL.md");
    return {
      id: "goal",
      title: "探索目标 · GOAL.md",
      subtitle: detail.topic,
      materialPath: m?.path,
      topic: detail.topic,
      defaultTab: "doc",
    };
  }
  if (nodeId === "state") {
    const m = detail.materials.find((x) => x.name === "STATE.md");
    return {
      id: "state",
      title: "当前认知状态 · STATE.md",
      subtitle: `${detail.status ?? ""} · ${detail.completed_rounds ?? 0}/${detail.max_rounds ?? "?"} 轮`,
      materialPath: m?.path,
      topic: detail.topic,
      defaultTab: "doc",
    };
  }
  const match = nodeId.match(/^r(\d+)-(expert|executor)$/);
  if (!match) return null;
  const roundNum = Number(match[1]);
  const side = match[2] as "expert" | "executor";
  const round = detail.rounds.find((r) => r.number === roundNum);
  if (!round) return null;

  const mainDoc = doc(round, side === "expert" ? "probe.md" : "result.md");
  const evidence = round.materials.filter(
    (m) => !["probe.md", "result.md"].includes(m.name),
  );
  const roleCandidates: Role[] =
    side === "expert"
      ? round.logs
          .map((l) => l.role)
          .filter((r) => r !== "executor")
      : round.logs
          .map((l) => l.role)
          .filter((r) => r === "executor");
  const primaryRole: Role =
    roleCandidates[roleCandidates.length - 1] ?? side;

  return {
    id: nodeId,
    title:
      headline(
        mainDoc,
        side === "expert" ? `第 ${pad(roundNum)} 轮探针` : `第 ${pad(roundNum)} 轮执行`,
      ),
    subtitle: `Step ${pad(roundNum)} · ${side === "expert" ? "Expert" : "Executor"}`,
    materialPath: mainDoc?.path,
    evidence: side === "executor" ? evidence : [],
    topic: detail.topic,
    step: roundNum,
    role: primaryRole,
    availableRoles: roleCandidates.length ? roleCandidates : [side],
    defaultTab: mainDoc ? defaultTab : "timeline",
  };
}

function buildRoleData(
  detail: TopicDetail,
  round: Round,
  side: "expert" | "executor",
  now: number,
  onSelect: (id: string, tab: InspectorTab) => void,
  handles: { source?: Position; target?: Position },
): RoleNodeData {
  const exec = detail.execution;
  const isRunningThis =
    !!exec &&
    exec.round === round.number &&
    (side === "executor" ? exec.role === "executor" : exec.role !== "executor");
  const elapsed = isRunningThis
    ? Math.max(0, Math.floor((now - Date.parse(exec!.started_at)) / 1000))
    : 0;

  if (side === "expert") {
    const probe = doc(round, "probe.md");
    const revised = round.logs.some((l) => l.role === "expert_revise");
    const isBreakpoint =
      detail.probe_breakpoint && round.number === detail.current_round;
    return {
      role: "expert",
      round: round.number,
      title: headline(probe, isRunningThis ? "正在拟定探针…" : "等待探针"),
      statusLabel: isRunningThis
        ? `运行中 ${elapsed}s`
        : isBreakpoint
          ? "断点待确认"
          : probe
            ? "已提出"
            : "待拟定",
      statusTone: isRunningThis
        ? "run"
        : isBreakpoint
          ? "wait"
          : probe
            ? "done"
            : "idle",
      badges: [],
      revised,
      hasTrace: round.logs.some((l) => l.role !== "executor"),
      onOpenTimeline: () => onSelect(`r${round.number}-expert`, "timeline"),
      handles,
    };
  }

  const res = doc(round, "result.md");
  const evidence = round.materials.filter(
    (m) => !["probe.md", "result.md"].includes(m.name),
  );
  const isWaitingBp =
    detail.probe_breakpoint && round.number === detail.current_round && !res;
  return {
    role: "executor",
    round: round.number,
    title: headline(
      res,
      isRunningThis
        ? "正在执行探针…"
        : isWaitingBp
          ? "等待断点批准后执行"
          : "尚未执行",
    ),
    statusLabel: isRunningThis
      ? `执行中 ${elapsed}s`
      : res
        ? "已提交"
        : isWaitingBp
          ? "待批准"
          : "未开始",
    statusTone: isRunningThis
      ? "run"
      : res
        ? "done"
        : isWaitingBp
          ? "wait"
          : "idle",
    badges: extractMetrics(res),
    evidenceCount: evidence.length,
    hasTrace: round.logs.some((l) => l.role === "executor"),
    onOpenTimeline: () => onSelect(`r${round.number}-executor`, "timeline"),
    handles,
  };
}

/* ---------- Shared Slim Telemetry Bar ---------- */

function TopTelemetry({
  detail,
  overview,
  topic,
  setTopic,
  onSelect,
  showAnchors = true,
}: {
  detail: TopicDetail;
  overview?: Overview;
  topic: string;
  setTopic: (t: string) => void;
  onSelect: (id: string, tab?: InspectorTab) => void;
  showAnchors?: boolean;
}) {
  const ph = phase(detail);
  const series = useMemo(() => extractCycleSeries(detail), [detail]);
  const [busy, setBusy] = useState(false);

  const toggleDebug = async () => {
    if (!overview?.control || detail.activity === "running" || busy) return;
    setBusy(true);
    try {
      await api.resume(detail.topic, undefined, !detail.debug_probes);
    } catch {
      // prototype best-effort
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="cv-topbar">
      <div className="cv-top-left">
        <select
          className="cv-topic-select"
          aria-label="选择专题"
          value={topic}
          onChange={(e) => setTopic(e.target.value)}
        >
          {(overview?.topics ?? [{ topic }]).map((t) => (
            <option key={t.topic} value={t.topic}>
              {t.topic}
            </option>
          ))}
        </select>

        <span className={`cv-pill cv-pill-${ph.tone}`}>
          {ph.tone === "run" && <span className="cv-pulse-dot" />}
          {ph.label}
        </span>

        <span className="cv-round-meter">
          R{pad(detail.completed_rounds ?? 0)} / {pad(detail.max_rounds ?? 0)}
        </span>
      </div>

      <div className="cv-top-right">
        <CycleSparkline points={series} />

        {showAnchors && (
          <div className="cv-anchor-pills">
            <button className="cv-chip-btn" onClick={() => onSelect("goal", "doc")}>
              GOAL
            </button>
            <button className="cv-chip-btn" onClick={() => onSelect("state", "doc")}>
              STATE
            </button>
          </div>
        )}

        {overview?.control && detail.status !== "COMPLETED" && (
          <button
            className={`cv-chip-btn ${detail.debug_probes ? "is-on" : ""}`}
            onClick={toggleDebug}
            disabled={detail.activity === "running" || busy}
            title="切换探针断点模式"
          >
            断点 {detail.debug_probes ? "开" : "关"}
          </button>
        )}
      </div>
    </div>
  );
}

/* ---------- Variant C (Default): Focus Canvas ---------- */

function VariantC(props: Props) {
  const { detail, overview } = props;
  const now = useNow();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedTab, setSelectedTab] = useState<InspectorTab>("doc");

  useEffect(() => setSelectedId(null), [detail.topic]);

  const handleSelect = useCallback((id: string, tab: InspectorTab = "doc") => {
    setSelectedId(id);
    setSelectedTab(tab);
  }, []);

  const target = useMemo(
    () => (selectedId ? makeTarget(detail, selectedId, selectedTab) : null),
    [detail, selectedId, selectedTab],
  );

  const { nodes, edges } = useMemo(() => {
    const ns: Node[] = [];
    const es: Edge[] = [];
    const goalMat = detail.materials.find((m) => m.name === "GOAL.md");
    const stateMat = detail.materials.find((m) => m.name === "STATE.md");
    const control = !!overview?.control;

    // Top compact anchor row: GOAL & STATE
    ns.push({
      id: "goal",
      type: "anchor",
      position: { x: 40, y: 24 },
      data: {
        kind: "goal",
        title: "GOAL",
        summary: headline(goalMat, "探索目标"),
        badge: "目标",
        handles: { source: Position.Bottom },
      } satisfies AnchorNodeData,
    });
    ns.push({
      id: "state",
      type: "anchor",
      position: { x: 420, y: 24 },
      data: {
        kind: "state",
        title: "STATE",
        summary: headline(stateMat, "当前认知状态"),
        badge: detail.status,
        handles: { source: Position.Bottom },
      } satisfies AnchorNodeData,
    });

    const rowGap = 176;
    const startY = 160;
    const expertX = 40;
    const bpX = 370;
    const execX = 640;

    detail.rounds.forEach((r, idx) => {
      const y = startY + idx * rowGap;
      const expId = `r${r.number}-expert`;
      const exeId = `r${r.number}-executor`;
      const isCurrentBp =
        (detail.probe_breakpoint || detail.execution?.round === r.number) &&
        r.number === detail.current_round &&
        !r.completed;

      ns.push({
        id: expId,
        type: "role",
        position: { x: expertX, y },
        data: buildRoleData(detail, r, "expert", now, handleSelect, {
          target: Position.Top,
          source: Position.Right,
        }),
      });

      if (isCurrentBp) {
        const bpId = `r${r.number}-bp`;
        ns.push({
          id: bpId,
          type: "breakpoint",
          position: { x: bpX, y: y - 8 },
          data: {
            detail,
            control,
            handles: { target: Position.Left, source: Position.Right },
          } satisfies BreakpointNodeData,
        });
        es.push({
          id: `e-${expId}-${bpId}`,
          source: expId,
          target: bpId,
          animated: true,
          className: "cv-edge-bp",
          markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
        });
        es.push({
          id: `e-${bpId}-${exeId}`,
          source: bpId,
          target: exeId,
          animated: !!detail.execution,
          className: detail.execution ? "cv-edge-run" : "cv-edge-dashed",
          markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
        });
      } else {
        es.push({
          id: `e-${expId}-${exeId}`,
          source: expId,
          target: exeId,
          className: r.completed ? "cv-edge-done" : "cv-edge-dashed",
          markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
        });
      }

      ns.push({
        id: exeId,
        type: "role",
        position: { x: execX, y },
        data: buildRoleData(detail, r, "executor", now, handleSelect, {
          target: Position.Left,
          source: Position.Bottom,
        }),
      });

      if (idx === 0) {
        es.push({
          id: `e-goal-${expId}`,
          source: "goal",
          target: expId,
          className: "cv-edge-anchor",
        });
        es.push({
          id: `e-state-${expId}`,
          source: "state",
          target: expId,
          className: "cv-edge-anchor",
        });
      } else {
        const prevExe = `r${detail.rounds[idx - 1].number}-executor`;
        es.push({
          id: `e-${prevExe}-${expId}`,
          source: prevExe,
          target: expId,
          type: "smoothstep",
          className: "cv-edge-next",
          markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 },
        });
      }
    });

    return { nodes: ns, edges: es };
  }, [detail, overview?.control, now, handleSelect]);

  return (
    <div className="cv-shell cv-variant-c">
      <TopTelemetry {...props} onSelect={handleSelect} />
      <div className="cv-stage">
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          onNodeClick={(_, node) => {
            if (node.type !== "breakpoint") handleSelect(node.id, "doc");
          }}
          onPaneClick={() => setSelectedId(null)}
          fitView
          fitViewOptions={{ padding: 0.18, maxZoom: 1.05 }}
          minZoom={0.45}
          maxZoom={1.5}
          proOptions={{ hideAttribution: true }}
        >
          <Background variant={BackgroundVariant.Dots} gap={20} size={1.2} />
          <Controls showInteractive={false} />
          <MiniMap
            pannable
            zoomable
            nodeStrokeWidth={2}
            className="cv-minimap"
          />
        </ReactFlow>
        <InspectorDrawer
          target={target}
          onClose={() => setSelectedId(null)}
          mode="overlay"
        />
      </div>
    </div>
  );
}

/* ---------- Variant A: Horizontal Pipeline + Edge Breakpoint + Docked Split Inspector ---------- */

function VariantA(props: Props) {
  const { detail, overview } = props;
  const now = useNow();
  const [selectedId, setSelectedId] = useState<string | null>(
    detail.rounds.length
      ? `r${detail.rounds[detail.rounds.length - 1].number}-expert`
      : "goal",
  );
  const [selectedTab, setSelectedTab] = useState<InspectorTab>("doc");

  useEffect(() => {
    const last = detail.rounds[detail.rounds.length - 1];
    setSelectedId(last ? `r${last.number}-expert` : "goal");
  }, [detail.topic]);

  const handleSelect = useCallback((id: string, tab: InspectorTab = "doc") => {
    setSelectedId(id);
    setSelectedTab(tab);
  }, []);

  const target = useMemo(
    () => (selectedId ? makeTarget(detail, selectedId, selectedTab) : null),
    [detail, selectedId, selectedTab],
  );

  const { nodes, edges } = useMemo(() => {
    const ns: Node[] = [];
    const es: Edge[] = [];
    const goalMat = detail.materials.find((m) => m.name === "GOAL.md");
    const stateMat = detail.materials.find((m) => m.name === "STATE.md");
    const control = !!overview?.control;

    ns.push({
      id: "goal",
      type: "anchor",
      position: { x: 24, y: 60 },
      data: {
        kind: "goal",
        title: "GOAL",
        summary: headline(goalMat, "探索目标"),
        badge: "目标",
        handles: { source: Position.Right },
      } satisfies AnchorNodeData,
    });
    ns.push({
      id: "state",
      type: "anchor",
      position: { x: 24, y: 210 },
      data: {
        kind: "state",
        title: "STATE",
        summary: headline(stateMat, "当前认知状态"),
        badge: detail.status,
        handles: { source: Position.Right },
      } satisfies AnchorNodeData,
    });

    let cursorX = 360;
    detail.rounds.forEach((r, idx) => {
      const expId = `r${r.number}-expert`;
      const exeId = `r${r.number}-executor`;
      const hasBpEdge =
        (detail.probe_breakpoint || detail.execution?.round === r.number) &&
        r.number === detail.current_round &&
        !r.completed;

      ns.push({
        id: expId,
        type: "role",
        position: { x: cursorX, y: 120 },
        data: buildRoleData(detail, r, "expert", now, handleSelect, {
          target: Position.Left,
          source: Position.Right,
        }),
      });

      const gap = hasBpEdge ? 440 : 340;
      ns.push({
        id: exeId,
        type: "role",
        position: { x: cursorX + gap, y: 120 },
        data: buildRoleData(detail, r, "executor", now, handleSelect, {
          target: Position.Left,
          source: Position.Right,
        }),
      });

      if (idx === 0) {
        es.push({
          id: `e-goal-${expId}`,
          source: "goal",
          target: expId,
          className: "cv-edge-anchor",
        });
        es.push({
          id: `e-state-${expId}`,
          source: "state",
          target: expId,
          className: "cv-edge-anchor",
        });
      } else {
        const prevExe = `r${detail.rounds[idx - 1].number}-executor`;
        es.push({
          id: `e-${prevExe}-${expId}`,
          source: prevExe,
          target: expId,
          className: "cv-edge-next",
          markerEnd: { type: MarkerType.ArrowClosed, width: 15, height: 15 },
        });
      }

      if (hasBpEdge) {
        es.push({
          id: `e-${expId}-${exeId}`,
          source: expId,
          target: exeId,
          type: "breakpointEdge",
          animated: true,
          className: "cv-edge-bp",
          data: { detail, control } satisfies BreakpointEdgeData,
          markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
        });
      } else {
        es.push({
          id: `e-${expId}-${exeId}`,
          source: expId,
          target: exeId,
          className: r.completed ? "cv-edge-done" : "cv-edge-dashed",
          markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
        });
      }

      cursorX += gap + 350;
    });

    return { nodes: ns, edges: es };
  }, [detail, overview?.control, now, handleSelect]);

  return (
    <div className="cv-shell cv-variant-a">
      <TopTelemetry {...props} onSelect={handleSelect} showAnchors={false} />
      <div className="cv-split-stage">
        <div className="cv-stage">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            onNodeClick={(_, node) => handleSelect(node.id, "doc")}
            fitView
            fitViewOptions={{ padding: 0.2, maxZoom: 1.0 }}
            minZoom={0.4}
            maxZoom={1.5}
            proOptions={{ hideAttribution: true }}
          >
            <Background variant={BackgroundVariant.Dots} gap={20} size={1.2} />
            <Controls showInteractive={false} />
          </ReactFlow>
        </div>
        <InspectorDrawer
          target={target}
          onClose={() => setSelectedId(null)}
          mode="docked"
        />
      </div>
    </div>
  );
}

/* ---------- Variant B: Vertical Swimlane Canvas + Left Research Rail ---------- */

function VariantB(props: Props) {
  const { detail, overview, topic, setTopic } = props;
  const now = useNow();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedTab, setSelectedTab] = useState<InspectorTab>("doc");

  useEffect(() => setSelectedId(null), [detail.topic]);

  const handleSelect = useCallback((id: string, tab: InspectorTab = "doc") => {
    setSelectedId(id);
    setSelectedTab(tab);
  }, []);

  const target = useMemo(
    () => (selectedId ? makeTarget(detail, selectedId, selectedTab) : null),
    [detail, selectedId, selectedTab],
  );

  const series = useMemo(() => extractCycleSeries(detail), [detail]);
  const ph = phase(detail);
  const goalMat = detail.materials.find((m) => m.name === "GOAL.md");
  const stateMat = detail.materials.find((m) => m.name === "STATE.md");

  const { nodes, edges } = useMemo(() => {
    const ns: Node[] = [];
    const es: Edge[] = [];
    const control = !!overview?.control;
    const laneLeft = 40;
    const laneMid = 370;
    const laneRight = 640;

    detail.rounds.forEach((r, idx) => {
      const y = 36 + idx * 170;
      const expId = `r${r.number}-expert`;
      const exeId = `r${r.number}-executor`;
      const isCurrentBp =
        (detail.probe_breakpoint || detail.execution?.round === r.number) &&
        r.number === detail.current_round &&
        !r.completed;

      ns.push({
        id: expId,
        type: "role",
        position: { x: laneLeft, y },
        data: buildRoleData(detail, r, "expert", now, handleSelect, {
          target: Position.Top,
          source: Position.Right,
        }),
      });

      if (isCurrentBp) {
        const bpId = `r${r.number}-bp`;
        ns.push({
          id: bpId,
          type: "breakpoint",
          position: { x: laneMid, y: y - 8 },
          data: {
            detail,
            control,
            handles: { target: Position.Left, source: Position.Right },
          } satisfies BreakpointNodeData,
        });
        es.push({
          id: `e-${expId}-${bpId}`,
          source: expId,
          target: bpId,
          animated: true,
          className: "cv-edge-bp",
          markerEnd: { type: MarkerType.ArrowClosed, width: 15, height: 15 },
        });
        es.push({
          id: `e-${bpId}-${exeId}`,
          source: bpId,
          target: exeId,
          className: "cv-edge-dashed",
          markerEnd: { type: MarkerType.ArrowClosed, width: 15, height: 15 },
        });
      } else {
        es.push({
          id: `e-${expId}-${exeId}`,
          source: expId,
          target: exeId,
          className: r.completed ? "cv-edge-done" : "cv-edge-dashed",
          markerEnd: { type: MarkerType.ArrowClosed, width: 15, height: 15 },
        });
      }

      ns.push({
        id: exeId,
        type: "role",
        position: { x: laneRight, y },
        data: buildRoleData(detail, r, "executor", now, handleSelect, {
          target: Position.Left,
          source: Position.Bottom,
        }),
      });

      if (idx > 0) {
        const prevExp = `r${detail.rounds[idx - 1].number}-expert`;
        es.push({
          id: `e-${prevExp}-${expId}`,
          source: prevExp,
          target: expId,
          className: "cv-edge-next",
          markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 },
        });
      }
    });

    return { nodes: ns, edges: es };
  }, [detail, overview?.control, now, handleSelect]);

  return (
    <div className="cv-shell cv-variant-b">
      <aside className="cv-rail" aria-label="专题与认知摘要">
        <div className="cv-rail-sec">
          <span className="cv-rail-label">专题</span>
          <div className="cv-rail-topics">
            {(overview?.topics ?? [{ topic }]).map((t) => (
              <button
                key={t.topic}
                className={t.topic === topic ? "active" : ""}
                onClick={() => setTopic(t.topic)}
              >
                <span className="cv-rail-tname">{t.topic}</span>
                {t.probe_breakpoint && <span className="cv-dot-warn" />}
              </button>
            ))}
          </div>
        </div>

        <div className="cv-rail-sec">
          <span className="cv-rail-label">状态</span>
          <div className="cv-rail-status">
            <span className={`cv-pill cv-pill-${ph.tone}`}>{ph.label}</span>
            <span className="cv-round-meter">
              R{pad(detail.completed_rounds ?? 0)} / {pad(detail.max_rounds ?? 0)}
            </span>
          </div>
          <CycleSparkline points={series} />
        </div>

        <div className="cv-rail-sec">
          <span className="cv-rail-label">锚点材料</span>
          <button
            className="cv-rail-card"
            onClick={() => handleSelect("goal", "doc")}
          >
            <strong>GOAL</strong>
            <span className="cv-clamp-2">{headline(goalMat, "探索目标")}</span>
          </button>
          <button
            className="cv-rail-card"
            onClick={() => handleSelect("state", "doc")}
          >
            <strong>STATE</strong>
            <span className="cv-clamp-2">{headline(stateMat, "当前认知状态")}</span>
          </button>
        </div>
      </aside>

      <div className="cv-stage">
        <div className="cv-lane-headers" aria-hidden="true">
          <span>Expert · 提出探针</span>
          <span>断点 / 交接</span>
          <span>Executor · 实验结果</span>
        </div>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          onNodeClick={(_, node) => {
            if (node.type !== "breakpoint") handleSelect(node.id, "doc");
          }}
          onPaneClick={() => setSelectedId(null)}
          fitView
          fitViewOptions={{ padding: 0.18, maxZoom: 1.05 }}
          minZoom={0.45}
          maxZoom={1.5}
          proOptions={{ hideAttribution: true }}
        >
          <Background variant={BackgroundVariant.Dots} gap={20} size={1.2} />
          <Controls showInteractive={false} />
        </ReactFlow>
        <InspectorDrawer
          target={target}
          onClose={() => setSelectedId(null)}
          mode="overlay"
        />
      </div>
    </div>
  );
}

/* ---------- Entrypoint & Switcher ---------- */

export function WorkbenchPrototype(props: Props & { variant: string }) {
  const key = props.variant.toUpperCase();
  return (
    <ReactFlowProvider>
      {key === "A" ? (
        <VariantA {...props} />
      ) : key === "B" ? (
        <VariantB {...props} />
      ) : (
        <VariantC {...props} />
      )}
    </ReactFlowProvider>
  );
}

export function PrototypeSwitcher({
  variant,
  setVariant,
  detail,
}: {
  variant: string;
  setVariant: (v: string) => void;
  detail?: TopicDetail;
}) {
  const index = Math.max(
    0,
    variants.findIndex((v) => v.key === variant.toUpperCase()),
  );
  const go = (step: number) =>
    setVariant(
      variants[(index + step + variants.length) % variants.length].key,
    );
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, textarea, select")) return;
      if (e.key === "ArrowLeft") go(-1);
      if (e.key === "ArrowRight") go(1);
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  });
  return (
    <div className="wb-switcher" role="toolbar" aria-label="原型变体">
      <button onClick={() => go(-1)} aria-label="上一个变体">
        ←
      </button>
      <strong>
        {variants[index].key} · {variants[index].name}
      </strong>
      <button onClick={() => go(1)} aria-label="下一个变体">
        →
      </button>
      {detail && (
        <code title="当前专题状态">
          {detail.topic} · {detail.status} · R{pad(detail.current_round ?? 0)}
          {detail.probe_breakpoint ? " · breakpoint" : ""}
          {detail.execution ? ` · ${detail.execution.role}` : ""}
        </code>
      )}
    </div>
  );
}
