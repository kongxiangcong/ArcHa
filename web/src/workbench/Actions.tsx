import { useEffect, useState } from "react";
import { api } from "../api";
import type { TopicDetail } from "../types";
import { phase, roleNames } from "./model";

export function useActions(d: TopicDetail, refresh: () => void) {
  const [debug, setDebug] = useState(!!d.debug_probes);
  useEffect(() => setDebug(!!d.debug_probes), [d.debug_probes]);
  const [rounds, setRounds] = useState("");
  const [editing, setEditing] = useState(false);
  const [feedback, setFeedback] = useState("");
  useEffect(() => {
    setEditing(false);
    setFeedback("");
  }, [d.current_round, d.probe_breakpoint]);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState("");
  const canResume = d.activity === "idle" || d.activity === "stale";
  const busy = pending || d.publishing || !canResume;
  async function submit(request: () => Promise<unknown>) {
    setPending(true);
    setFailure("");
    try {
      await request();
      setRounds("");
      refresh();
    } catch (error) {
      setFailure(String(error));
    } finally {
      setPending(false);
    }
  }
  const resume = (extra?: number) =>
    submit(() => api.resume(d.topic, extra, debug));
  return {
    debug,
    setDebug,
    rounds,
    setRounds,
    busy,
    editing,
    setEditing,
    feedback,
    setFeedback,
    pending,
    failure,
    resume,
    submit,
  };
}
type Actions = ReturnType<typeof useActions>;
export function TopicControls({ d, a }: { d: TopicDetail; a: Actions }) {
  const exhausted = d.status === "BUDGET_EXHAUSTED";
  if (d.status === "COMPLETED") return <p>研究已完成，不能自动重开。</p>;
  return (
    <>
      <fieldset disabled={a.busy}>
        <legend>专题控制</legend>
        <label>
          <input
            type="checkbox"
            checked={a.debug}
            onChange={(e) => a.setDebug(e.target.checked)}
          />{" "}
          探针断点调试
        </label>
        <label className="budget">
          追加轮数{" "}
          <input
            type="number"
            min="1"
            step="1"
            value={a.rounds}
            onChange={(e) => a.setRounds(e.target.value)}
          />
        </label>
        {(!d.probe_breakpoint || a.rounds) && (
          <button
            disabled={
              (exhausted || !!a.rounds) &&
              !(Number.isSafeInteger(+a.rounds) && +a.rounds > 0)
            }
            onClick={() => a.resume(a.rounds ? +a.rounds : undefined)}
          >
            {a.rounds
              ? "追加并继续"
              : d.status === "BLOCKED"
                ? "条件已补齐，继续"
                : "继续"}
          </button>
        )}
        {exhausted && <small>轮数已耗尽，请追加预算后继续。</small>}
      </fieldset>
      {d.publishing &&
        (d.activity === "idle" || d.activity === "stale") &&
        !d.execution && (
          <button
            disabled={a.pending}
            onClick={() => a.submit(() => api.resume(d.topic))}
          >
            恢复未完成的发布并继续
          </button>
        )}
    </>
  );
}
export function Handoff({
  d,
  a,
  writable,
}: {
  d: TopicDetail;
  a: Actions;
  writable: boolean;
}) {
  const { editing, setEditing, feedback, setFeedback } = a;
  const [now, setNow] = useState(Date.now);
  const run = d.execution;
  const active = d.activity === "running" || d.activity === "stopping";
  useEffect(() => {
    if (!run || !active) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [run?.id, active]);
  return (
    <div className="handoff nodrag nopan">
      <strong>{phase(d)}</strong>
      {run && active && (
        <small>
          {roleNames[run.role] || run.role} ·{" "}
          {Math.max(0, Math.floor((now - Date.parse(run.started_at)) / 1000))} s
        </small>
      )}
      {!writable ? (
        <small>只读模式</small>
      ) : run ? (
        <button
          disabled={
            a.pending ||
            d.activity === "stopping" ||
            (d.publishing && d.activity === "running")
          }
          onClick={() => a.submit(() => api.stop(d.topic, run.id))}
        >
          {d.activity === "stale"
            ? "清理遗留执行记录"
            : d.activity === "unknown"
              ? "确认并结束遗留执行"
              : "停止执行"}
        </button>
      ) : (
        d.probe_breakpoint && (
          <>
            <button
              className="primary"
              disabled={a.busy}
              onClick={() => a.resume()}
            >
              批准继续
            </button>
            <button
              aria-expanded={editing}
              disabled={a.busy}
              onClick={() => setEditing(!editing)}
            >
              反馈修订
            </button>
            {editing && (
              <>
                <label>
                  当前探针方向意见
                  <textarea
                    value={feedback}
                    onChange={(e) => setFeedback(e.target.value)}
                  />
                </label>
                <small>只调整当前探针方向。</small>
                <button
                  disabled={!feedback.trim() || a.busy}
                  onClick={() =>
                    a.submit(() => api.revise(d.topic, feedback.trim()))
                  }
                >
                  提交意见并重拟
                </button>
              </>
            )}
          </>
        )
      )}
    </div>
  );
}
