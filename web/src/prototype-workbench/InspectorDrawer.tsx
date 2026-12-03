// PROTOTYPE — 3-tab Inspector Drawer (正文 / 动作时间线 / 原始日志) for canvas nodes.
import { useEffect, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../api";
import { poll } from "../poll";
import type { AgentEvent, Material, Role } from "../types";
import { pad, roleShort } from "./metrics";

export type InspectorTab = "doc" | "timeline" | "log";

export type InspectorTarget = {
  id: string;
  title: string;
  subtitle: string;
  materialPath?: string;
  evidence?: Material[];
  topic: string;
  step?: number;
  role?: Role;
  availableRoles?: Role[];
  defaultTab?: InspectorTab;
};

function kindBadge(kind: string): { label: string; cls: string } {
  switch (kind) {
    case "command":
      return { label: "CMD", cls: "cmd" };
    case "tool":
      return { label: "TOOL", cls: "tool" };
    case "message":
      return { label: "MSG", cls: "msg" };
    case "error":
      return { label: "ERR", cls: "err" };
    default:
      return { label: "SYS", cls: "sys" };
  }
}

function formatOffset(ts: string, t0: number): string {
  const ms = Date.parse(ts) - t0;
  if (!Number.isFinite(ms) || ms < 0) return "+0s";
  const sec = Math.floor(ms / 1000);
  if (sec < 60) return `+${sec}s`;
  return `+${Math.floor(sec / 60)}m${String(sec % 60).padStart(2, "0")}s`;
}

export function InspectorDrawer({
  target,
  onClose,
  mode = "overlay",
}: {
  target: InspectorTarget | null;
  onClose: () => void;
  mode?: "overlay" | "docked";
}) {
  const [tab, setTab] = useState<InspectorTab>(target?.defaultTab ?? "doc");
  const [activePath, setActivePath] = useState<string>(target?.materialPath ?? "");
  const [role, setRole] = useState<Role>(target?.role ?? "expert");
  const [docText, setDocText] = useState<string>("");
  const [docLoading, setDocLoading] = useState(false);
  const [docErr, setDocErr] = useState("");

  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [eventsLoaded, setEventsLoaded] = useState(false);
  const [eventsDiag, setEventsDiag] = useState("");
  const [eventsErr, setEventsErr] = useState("");

  const [logText, setLogText] = useState("");
  const [logErr, setLogErr] = useState("");
  const [copied, setCopied] = useState(false);

  const hasTrace = target?.step !== undefined && target?.role !== undefined;

  useEffect(() => {
    if (!target) return;
    setTab(target.defaultTab ?? (target.materialPath ? "doc" : "timeline"));
    setActivePath(target.materialPath ?? "");
    setRole(target.role ?? "expert");
    setCopied(false);
  }, [target?.id, target?.materialPath, target?.role, target?.defaultTab]);

  // Load markdown / evidence document
  useEffect(() => {
    if (!target || tab !== "doc" || !activePath) return;
    let active = true;
    setDocLoading(true);
    setDocErr("");
    api
      .material(activePath)
      .then((res) => {
        if (active) {
          setDocText(res.text);
          setDocLoading(false);
        }
      })
      .catch((err) => {
        if (active) {
          setDocErr(String(err));
          setDocLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, [target?.id, tab, activePath]);

  // Poll structured action timeline events
  useEffect(() => {
    if (!target || !hasTrace || tab !== "timeline") return;
    let active = true;
    let seq = 0;
    let stream: string | null = null;
    let collected: AgentEvent[] = [];
    setEvents([]);
    setEventsLoaded(false);
    setEventsDiag("");
    setEventsErr("");

    const cancel = poll(async () => {
      try {
        let more = true;
        while (active && more) {
          const batch = await api.events(
            target.topic,
            target.step!,
            role,
            seq,
            stream,
          );
          if (!active) return;
          if (batch.reset) collected = [];
          stream = batch.stream;
          seq = batch.next_seq;
          collected = [...collected, ...batch.events];
          more = batch.more;
          setEvents(collected);
          setEventsDiag(batch.diagnostic || "");
          setEventsLoaded(true);
        }
        setEventsErr("");
      } catch (err) {
        if (active) setEventsErr(String(err));
      }
    }, 900);

    return () => {
      active = false;
      cancel();
    };
  }, [target?.id, target?.topic, target?.step, role, tab, hasTrace]);

  // Poll raw log
  useEffect(() => {
    if (!target || !hasTrace || tab !== "log") return;
    let active = true;
    let offset = 0;
    let text = "";
    setLogText("");
    setLogErr("");
    const logPath = `.archa/topics/${target.topic}/steps/step-${pad(target.step!)}/.${role}.log`;

    const cancel = poll(async () => {
      try {
        const chunk = await api.material(logPath, offset);
        if (!active) return;
        text = chunk.offset > 0 ? text + chunk.text : chunk.text;
        offset = chunk.next_offset;
        setLogText(text);
        setLogErr("");
      } catch (err) {
        if (active) setLogErr(String(err));
      }
    }, 900);

    return () => {
      active = false;
      cancel();
    };
  }, [target?.id, target?.topic, target?.step, role, tab, hasTrace]);

  if (!target) {
    if (mode === "docked") {
      return (
        <aside className="cv-inspector cv-inspector-docked cv-inspector-empty">
          <div className="cv-empty-hint">
            <span className="cv-empty-icon">◇</span>
            <p>点击画布上的任意节点</p>
            <small>查看正文、动作时间线或原始日志</small>
          </div>
        </aside>
      );
    }
    return null;
  }

  const t0 = events.length ? Date.parse(events[0].ts) : 0;
  const totalSec =
    events.length >= 2
      ? Math.max(
          0,
          Math.round((Date.parse(events[events.length - 1].ts) - t0) / 1000),
        )
      : null;

  return (
    <aside
      className={`cv-inspector ${mode === "docked" ? "cv-inspector-docked" : "cv-inspector-overlay"}`}
      aria-label="节点检视器"
    >
      <div className="cv-insp-head">
        <div className="cv-insp-title-wrap">
          <span className="cv-insp-sub">{target.subtitle}</span>
          <h2 className="cv-insp-title">{target.title}</h2>
        </div>
        <button
          className="cv-icon-btn"
          onClick={onClose}
          aria-label="关闭检视器"
          title="关闭 (Esc)"
        >
          ✕
        </button>
      </div>

      <div className="cv-tabs" role="tablist">
        <button
          role="tab"
          aria-selected={tab === "doc"}
          className={tab === "doc" ? "active" : ""}
          onClick={() => setTab("doc")}
          disabled={!target.materialPath}
        >
          正文
        </button>
        <button
          role="tab"
          aria-selected={tab === "timeline"}
          className={tab === "timeline" ? "active" : ""}
          onClick={() => setTab("timeline")}
          disabled={!hasTrace}
        >
          动作时间线
          {events.length > 0 && <span className="cv-tab-count">{events.length}</span>}
        </button>
        <button
          role="tab"
          aria-selected={tab === "log"}
          className={tab === "log" ? "active" : ""}
          onClick={() => setTab("log")}
          disabled={!hasTrace}
        >
          原始日志
        </button>
      </div>

      {hasTrace && tab !== "doc" && (target.availableRoles?.length ?? 0) > 1 && (
        <div className="cv-role-bar">
          <span>调用记录</span>
          <div className="cv-role-pills">
            {target.availableRoles!.map((r) => (
              <button
                key={r}
                className={r === role ? "active" : ""}
                onClick={() => setRole(r)}
              >
                {roleShort[r]}
              </button>
            ))}
          </div>
          {totalSec !== null && <span className="cv-dur">耗时 {totalSec}s</span>}
        </div>
      )}

      <div className="cv-insp-body">
        {tab === "doc" && (
          <div className="cv-doc-pane">
            {target.evidence && target.evidence.length > 0 && (
              <div className="cv-ev-bar">
                <button
                  className={`cv-ev-chip ${activePath === target.materialPath ? "active" : ""}`}
                  onClick={() => setActivePath(target.materialPath ?? "")}
                >
                  主文档
                </button>
                {target.evidence.map((ev) => (
                  <button
                    key={ev.path}
                    className={`cv-ev-chip ${activePath === ev.path ? "active" : ""}`}
                    onClick={() => setActivePath(ev.path)}
                  >
                    {ev.name}
                  </button>
                ))}
              </div>
            )}

            <div className="cv-path-row">
              <code>{activePath}</code>
              <button
                className="cv-tiny-btn"
                onClick={() => {
                  navigator.clipboard?.writeText(activePath).catch(() => {});
                  setCopied(true);
                }}
              >
                {copied ? "已复制" : "复制"}
              </button>
            </div>

            {docLoading && <p className="cv-muted">加载中…</p>}
            {docErr && <p className="cv-err">{docErr}</p>}
            {!docLoading && !docErr && (
              activePath.endsWith(".md") ? (
                <div className="cv-md">
                  <Markdown remarkPlugins={[remarkGfm]} skipHtml>
                    {docText || "（空文档）"}
                  </Markdown>
                </div>
              ) : (
                <pre className="cv-pre">{docText || "（无内容）"}</pre>
              )
            )}
          </div>
        )}

        {tab === "timeline" && (
          <div className="cv-tl-pane">
            {eventsErr && <p className="cv-err">{eventsErr}</p>}
            {eventsDiag && <p className="cv-warn-box">Trace 提示：{eventsDiag}</p>}
            {!eventsLoaded && !eventsErr && <p className="cv-muted">读取动作流…</p>}
            {eventsLoaded && events.length === 0 && !eventsDiag && (
              <p className="cv-muted">此角色调用暂无结构化动作事件。</p>
            )}
            <ol className="cv-timeline">
              {events.map((ev) => {
                const badge = kindBadge(ev.kind);
                return (
                  <li key={ev.seq} className={`cv-tl-item cv-tl-${badge.cls}`}>
                    <div className="cv-tl-rail">
                      <span className="cv-tl-dot" />
                    </div>
                    <div className="cv-tl-card">
                      <div className="cv-tl-meta">
                        <span className={`cv-kind cv-kind-${badge.cls}`}>
                          {badge.label}
                        </span>
                        <span className="cv-tl-status">{ev.status}</span>
                        <time className="cv-tl-time">{formatOffset(ev.ts, t0)}</time>
                      </div>
                      <div className="cv-tl-title">{ev.title}</div>
                      {ev.detail && <div className="cv-tl-detail">{ev.detail}</div>}
                    </div>
                  </li>
                );
              })}
            </ol>
          </div>
        )}

        {tab === "log" && (
          <div className="cv-log-pane">
            {logErr ? (
              <p className="cv-muted">暂无原始日志（{logErr}）</p>
            ) : (
              <pre className="cv-pre">{logText || "尚无输出…"}</pre>
            )}
          </div>
        )}
      </div>
    </aside>
  );
}
