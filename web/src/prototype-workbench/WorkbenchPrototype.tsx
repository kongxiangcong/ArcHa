// PROTOTYPE — throwaway. Three structurally different first-screen layouts for a
// topic, switchable via `?variant=A|B|C` on the existing Observer route. Data comes
// from the existing detail() projection; only current/previous probe and result
// documents are read in full to try out a client-side "readable round summary".
import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api";
import type { Material, Overview, Role, Round, TopicDetail } from "../types";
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
  { key: "A", name: "研究日志" },
  { key: "B", name: "问答账本" },
  { key: "C", name: "焦点与轨迹" },
];

/* ---------- reading: summaries from documents ---------- */

type Doc = { title: string; lead: string; sections: [string, string][] };
const plain = (text: string) =>
  text
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/`|\*\*/g, "")
    .replace(/\s+/g, " ")
    .trim();
function parse(text: string): Doc {
  const parts = text.split(/^(#{1,6} +.+)$/m);
  let title = "";
  let lead = parts[0];
  const sections: [string, string][] = [];
  for (let i = 1; i < parts.length; i += 2) {
    const heading = parts[i].replace(/^#+\s+/, "");
    if (!title && parts[i].startsWith("# ")) {
      title = heading;
      lead = parts[i + 1] ?? "";
    } else sections.push([heading, plain(parts[i + 1] ?? "")]);
  }
  return { title, lead: plain(lead), sections };
}
const pick = (doc: Doc | undefined, pattern: RegExp) =>
  doc?.sections.find(([title]) => pattern.test(title))?.[1];
const HYPOTHESIS = /假设|hypothes/i;
const MEASURE = /测量|measure|对象/i;
const CONDITION = /适用条件|条件|范围|scope|limit/i;
const GENERIC = /^(探针|结果|probe|result)\s*[:：·\-—]?\s*/i;

function useDoc(item?: Material) {
  const [doc, setDoc] = useState<Doc>();
  const version = item && item.path + (item.excerpt?.text ?? "");
  useEffect(() => {
    if (!item) return setDoc(undefined);
    let active = true;
    api
      .material(item.path)
      .then((value) => active && setDoc(parse(value.text)))
      .catch(() => active && setDoc(undefined));
    return () => {
      active = false;
    };
  }, [version]);
  return doc;
}

/** Headline of a probe or result: the H1 if it says something, else a labelled excerpt. */
function headline(item: Material | undefined) {
  const title = (item?.excerpt?.title ?? "").replace(GENERIC, "").trim();
  if (title && item?.excerpt?.title !== item?.name)
    return { text: title, summary: false };
  const text = item?.excerpt?.text ?? "";
  return { text: text.split(/(?<=[。.!?！？])/)[0] || "（空）", summary: true };
}
const doc = (round: Round | undefined, name: string) =>
  round?.materials.find((item) => item.name === name);

/* ---------- state: what is happening, who is waited on ---------- */

type Tone = "wait" | "run" | "done" | "block" | "idle";
const roleLabel: Record<Role, string> = {
  expert: "Expert · 提出探针",
  executor: "Executor · 执行",
  expert_revise: "Expert · 重拟",
  expert_finalize: "Expert · 收尾消化",
};
const runningLabel: Record<Role, string> = {
  expert: "Expert 正在拟定探针",
  executor: "Executor 正在执行探针",
  expert_revise: "Expert 正在按你的意见重拟",
  expert_finalize: "Expert 正在收尾消化",
};
function phase(d: TopicDetail): { label: string; tone: Tone; next: string } {
  if (d.activity === "stopping")
    return { label: "停止中", tone: "run", next: "等待进程结束" };
  if (d.execution)
    return {
      label:
        d.execution.role === "executor"
          ? "执行中"
          : d.execution.role === "expert_revise"
            ? "重拟中"
            : "专家工作中",
      tone: "run",
      next: runningLabel[d.execution.role],
    };
  if (d.status === "COMPLETED")
    return { label: "研究完成", tone: "done", next: "专家判断目标已回答" };
  if (d.status === "BLOCKED")
    return { label: "专题阻塞", tone: "block", next: "等你补齐条件后继续" };
  if (d.status === "BUDGET_EXHAUSTED")
    return { label: "轮数已用完", tone: "block", next: "追加轮数后可继续" };
  if (d.probe_breakpoint)
    return {
      label: "等待你确认探针",
      tone: "wait",
      next: "等你决定：执行，或提意见让专家重拟",
    };
  if (d.next_action === "executor")
    return {
      label: "已暂停 · 探针待执行",
      tone: "idle",
      next: "继续后由 Executor 执行",
    };
  return {
    label: "已暂停",
    tone: "idle",
    next: "继续后由 Expert 拟定下一份探针",
  };
}
function view(d: TopicDetail) {
  const done = d.rounds.filter((r) => r.completed).reverse();
  const current = d.rounds.find(
    (r) => r.number === d.current_round && !r.completed,
  );
  return {
    current,
    previous: done[0],
    earlier: done.slice(1),
    phase: phase(d),
  };
}
const pad = (n: number) => String(n).padStart(2, "0");

/* ---------- shared pieces ---------- */

function useNow() {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return now;
}

function Status({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`wb-status wb-${tone}`}>{children}</span>;
}

function RoleTag({ role }: { role: Role }) {
  return (
    <span
      className={`wb-role ${role === "executor" ? "wb-exec" : "wb-expert"}`}
    >
      {role === "executor" ? "Executor" : "Expert"}
    </span>
  );
}

function Activities({ round, open }: { round: Round; open: Open }) {
  if (!round.logs.length) return null;
  return (
    <div className="wb-activities" aria-label={`第 ${round.number} 轮角色活动`}>
      <span className="wb-meta">活动</span>
      {round.logs.map((log) => (
        <button
          key={log.path}
          className="wb-chip"
          onClick={() => open(log.path, true)}
        >
          <span
            className={
              log.role === "executor" ? "wb-dot-exec" : "wb-dot-expert"
            }
          />
          {roleLabel[log.role]}
        </button>
      ))}
    </div>
  );
}

function Evidence({ round, open }: { round: Round; open: Open }) {
  const extra = round.materials.filter(
    (m) => !["probe.md", "result.md"].includes(m.name),
  );
  if (!extra.length) return null;
  return (
    <div className="wb-activities">
      <span className="wb-meta">材料</span>
      {extra.map((m) => (
        <button
          key={m.path}
          className="wb-chip wb-mono"
          onClick={() => open(m.path)}
        >
          {m.name}
        </button>
      ))}
    </div>
  );
}

function RunningLine({ d, open }: { d: TopicDetail; open: Open }) {
  const now = useNow();
  const e = d.execution;
  if (!e) return null;
  const log = d.rounds
    .find((r) => r.number === e.round)
    ?.logs.find((l) => l.role === e.role);
  const seconds = Math.max(
    0,
    Math.floor((now - Date.parse(e.started_at)) / 1000),
  );
  return (
    <p className="wb-running" role="status">
      <span className="wb-pulse" />
      {runningLabel[e.role]} · 已 {seconds} 秒
      {log && (
        <button className="wb-link" onClick={() => open(log.path, true)}>
          查看活动
        </button>
      )}
    </p>
  );
}

/** Mirrors the existing Controls rules, placed where the decision happens. */
function Decision({
  d,
  control,
  compact = false,
}: {
  d: TopicDetail;
  control: boolean;
  compact?: boolean;
}) {
  const [pending, setPending] = useState("");
  const [message, setMessage] = useState("");
  const [failure, setFailure] = useState("");
  const [editing, setEditing] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [rounds, setRounds] = useState("");
  const [debug, setDebug] = useState(!!d.debug_probes);
  useEffect(() => setDebug(!!d.debug_probes), [d.debug_probes]);
  useEffect(() => {
    setFeedback("");
    setEditing(false);
  }, [d.current_round]);
  const active = d.activity === "running" || d.activity === "stopping";
  const exhausted = d.status === "BUDGET_EXHAUSTED";
  const canRevise = d.debug_probes && d.next_action === "executor" && !active;
  if (!control)
    return d.probe_breakpoint ? (
      <p className="wb-meta">
        只读模式：在终端用 archa 继续，或以 --control 启动工作台。
      </p>
    ) : null;
  if (d.status === "COMPLETED") return null;
  const submit = async (action: "resume" | "revise" | "stop") => {
    setPending(action);
    setFailure("");
    setMessage("");
    try {
      if (action === "stop" && d.execution) {
        await api.stop(d.topic, d.execution.id);
        setMessage("停止请求已处理。");
      } else if (action === "revise") {
        await api.revise(d.topic, feedback);
        setEditing(false);
        setFeedback("");
        setMessage("意见已交给 Expert；重拟后会再次停下等你确认。");
      } else {
        await api.resume(d.topic, rounds ? Number(rounds) : undefined, debug);
        setRounds("");
        setMessage("");
      }
    } catch (error) {
      setFailure(String(error));
    } finally {
      setPending("");
    }
  };
  const badRounds =
    !!rounds && (!Number.isInteger(Number(rounds)) || Number(rounds) <= 0);
  const primary = rounds
    ? "追加轮数并继续"
    : d.status === "BLOCKED"
      ? "条件已补齐，继续"
      : d.probe_breakpoint
        ? "执行当前探针"
        : d.next_action === "executor"
          ? "执行当前探针"
          : "继续";
  return (
    <div className={`wb-decision ${compact ? "wb-compact" : ""}`}>
      {active ? (
        d.execution && (
          <button
            className="wb-btn"
            disabled={!!pending || d.activity === "stopping"}
            onClick={() => submit("stop")}
          >
            停止
          </button>
        )
      ) : (
        <div className="wb-row">
          <button
            className="wb-btn wb-primary"
            disabled={!!pending || (exhausted && !rounds) || badRounds}
            onClick={() => submit("resume")}
          >
            {primary}
          </button>
          {canRevise && (
            <button
              className="wb-btn"
              aria-expanded={editing}
              onClick={() => setEditing(!editing)}
            >
              提出修改意见
            </button>
          )}
          <details className="wb-settings">
            <summary>运行设置</summary>
            <label>
              <input
                type="checkbox"
                checked={debug}
                onChange={(e) => setDebug(e.target.checked)}
              />{" "}
              每份新探针提出后停下等我确认
            </label>
            <label>
              追加轮数{" "}
              <input
                type="number"
                min="1"
                value={rounds}
                onChange={(e) => setRounds(e.target.value)}
              />
            </label>
          </details>
        </div>
      )}
      {editing && canRevise && (
        <div className="wb-feedback">
          <textarea
            autoFocus
            aria-label="当前探针修改意见"
            placeholder="说明方向即可，例如：先只测 dma_wait_cycles，暂不改 SRAM 布局。具体方案由 Expert 设计。"
            value={feedback}
            onChange={(e) => setFeedback(e.target.value)}
          />
          <div className="wb-row">
            <button
              className="wb-btn wb-primary"
              disabled={!feedback.trim() || !!pending}
              onClick={() => submit("revise")}
            >
              交给 Expert 重拟
            </button>
            <button
              className="wb-btn wb-ghost"
              onClick={() => setEditing(false)}
            >
              取消
            </button>
            <span className="wb-meta">
              重拟后仍是第 {pad(d.current_round ?? 0)} 轮，会再次停下。
            </span>
          </div>
        </div>
      )}
      {exhausted && !rounds && (
        <p className="wb-meta">轮数已用完：在运行设置里追加轮数后继续。</p>
      )}
      {message && (
        <p className="wb-meta" role="status">
          {message}
        </p>
      )}
      {failure && <p role="alert">{failure}</p>}
    </div>
  );
}

function ProbeBody({ round, big = true }: { round: Round; big?: boolean }) {
  const probe = doc(round, "probe.md");
  const full = useDoc(probe);
  const head = headline(probe);
  const hypothesis = pick(full, HYPOTHESIS);
  const measure = pick(full, MEASURE);
  return (
    <>
      {big ? (
        <h2 className="wb-question">{head.text}</h2>
      ) : (
        <h3 className="wb-question-s">{head.text}</h3>
      )}
      {head.summary && <span className="wb-tag">摘要</span>}
      {hypothesis ? (
        <p className="wb-hypo">
          <span className="wb-meta">假设</span> {hypothesis}
        </p>
      ) : (
        probe?.excerpt && (
          <p className="wb-hypo wb-clamp">{probe.excerpt.text}</p>
        )
      )}
      {measure && (
        <p className="wb-small">
          <span className="wb-meta">测量</span> {measure}
        </p>
      )}
    </>
  );
}

function ResultBody({ round, open }: { round: Round; open: Open }) {
  const result = doc(round, "result.md");
  const full = useDoc(result);
  const head = headline(result);
  const condition = pick(full, CONDITION);
  if (!result) return <p className="wb-meta">结果尚未发布</p>;
  return (
    <button
      className="wb-result"
      onClick={() => open(result.path)}
      title="打开 result.md"
    >
      <strong className="wb-answer">{head.text}</strong>
      {head.summary && <span className="wb-tag">摘要</span>}
      {full?.lead && <span className="wb-small wb-clamp">{full.lead}</span>}
      {condition && (
        <span className="wb-small">
          <span className="wb-meta">条件</span> {condition}
        </span>
      )}
      <span className="wb-open">阅读 result.md →</span>
    </button>
  );
}

function Header({
  d,
  overview,
  topic,
  setTopic,
  open,
  children,
}: Omit<Props, "detail"> & { d: TopicDetail; children?: ReactNode }) {
  const goal = d.materials.find((m) => m.name === "GOAL.md");
  const state = d.materials.find((m) => m.name === "STATE.md");
  const total = d.max_rounds ?? 0;
  return (
    <header className="wb-head">
      <div className="wb-head-top">
        <select
          aria-label="切换专题"
          className="wb-topic"
          value={topic}
          onChange={(e) => setTopic(e.target.value)}
        >
          {overview?.topics.map((t) => (
            <option key={t.topic} value={t.topic}>
              {t.topic}
            </option>
          ))}
        </select>
        <span
          className="wb-progress"
          aria-label={`已完成 ${d.completed_rounds} / ${total} 轮`}
        >
          {Array.from({ length: total }, (_, i) => (
            <i
              key={i}
              className={
                i < (d.completed_rounds ?? 0)
                  ? "on"
                  : i + 1 === d.current_round
                    ? "now"
                    : ""
              }
            />
          ))}
          <span>
            {d.completed_rounds} / {total} 轮
          </span>
        </span>
        {state && (
          <button className="wb-link" onClick={() => open(state.path)}>
            当前认知
          </button>
        )}
      </div>
      {goal && (
        <button
          className="wb-goal"
          onClick={() => open(goal.path)}
          title="阅读完整目标"
        >
          {goal.excerpt?.text}
        </button>
      )}
      {children}
    </header>
  );
}

/** Shown in place of the current round when there is no pending probe. */
function NoProbe({ d, open }: { d: TopicDetail; open: Open }) {
  const p = phase(d);
  const state = d.materials.find((m) => m.name === "STATE.md");
  const latest = state?.sections?.at(-1);
  return (
    <>
      <div className="wb-kicker">
        <Status tone={p.tone}>{p.label}</Status>
        <span className="wb-meta">{p.next}</span>
      </div>
      {d.execution?.role === "expert" && (
        <h2 className="wb-question wb-ghosttext">
          第 {pad(d.execution.round)} 轮探针拟定中…
        </h2>
      )}
      {latest && !d.execution && state && (
        <button className="wb-result" onClick={() => open(state.path)}>
          <span className="wb-meta">最新认知更新</span>
          <strong className="wb-answer">{latest.text}</strong>
          <span className="wb-open">阅读当前认知 →</span>
        </button>
      )}
    </>
  );
}

/* ---------- Variant A: research log (current expanded, previous side by side) ---------- */

function VariantA(props: Props) {
  const { detail: d, open, overview } = props;
  const v = view(d);
  const control = !!overview?.control;
  return (
    <div className="wb wb-a">
      <Header {...props} d={d} />
      <article
        className={`wb-current wb-tone-${v.phase.tone}`}
        aria-label="当前轮"
      >
        {v.current && doc(v.current, "probe.md") ? (
          <>
            <div className="wb-kicker">
              <span className="wb-round">第 {pad(v.current.number)} 轮</span>
              <Status tone={v.phase.tone}>{v.phase.label}</Status>
              <span className="wb-meta">{v.phase.next}</span>
            </div>
            <ProbeBody round={v.current} />
            <RunningLine d={d} open={open} />
            <Decision d={d} control={control} />
            <div className="wb-foot">
              <button
                className="wb-link"
                onClick={() => open(doc(v.current, "probe.md")!.path)}
              >
                阅读完整探针
              </button>
              <Activities round={v.current} open={open} />
            </div>
          </>
        ) : (
          <>
            <NoProbe d={d} open={open} />
            <RunningLine d={d} open={open} />
            <Decision d={d} control={control} />
          </>
        )}
      </article>
      {v.previous && (
        <article className="wb-prev" aria-label="上一轮">
          <div className="wb-kicker">
            <span className="wb-round">第 {pad(v.previous.number)} 轮</span>
            <Status tone="done">已完成</Status>
          </div>
          <div className="wb-pair">
            <div>
              <span className="wb-col">问题</span>
              <ProbeBody round={v.previous} big={false} />
            </div>
            <div>
              <span className="wb-col">结果</span>
              <ResultBody round={v.previous} open={open} />
            </div>
          </div>
          <div className="wb-foot">
            <Evidence round={v.previous} open={open} />
            <Activities round={v.previous} open={open} />
          </div>
        </article>
      )}
      {v.earlier.length > 0 && (
        <div className="wb-earlier" aria-label="更早轮次">
          {v.earlier.map((r) => (
            <details key={r.number} className="wb-line">
              <summary>
                <span className="wb-round">第 {pad(r.number)} 轮</span>
                <span className="wb-q">
                  {headline(doc(r, "probe.md")).text}
                </span>
                <span className="wb-a-text">
                  {headline(doc(r, "result.md")).text}
                </span>
              </summary>
              <div className="wb-line-body">
                <button
                  className="wb-link"
                  onClick={() => open(doc(r, "probe.md")!.path)}
                >
                  probe.md
                </button>
                <button
                  className="wb-link"
                  onClick={() => open(doc(r, "result.md")!.path)}
                >
                  result.md
                </button>
                <Evidence round={r} open={open} />
                <Activities round={r} open={open} />
              </div>
            </details>
          ))}
        </div>
      )}
    </div>
  );
}

/* ---------- Variant B: ledger (question | answer; the decision fills the empty answer) ---------- */

function VariantB(props: Props) {
  const { detail: d, open, overview } = props;
  const v = view(d);
  const control = !!overview?.control;
  const rows = [...d.rounds].reverse();
  const [expanded, setExpanded] = useState<number | null>(null);
  return (
    <div className="wb wb-b">
      <Header {...props} d={d} />
      {!v.current && (
        <div className="wb-ledger-note">
          <NoProbe d={d} open={open} />
          <RunningLine d={d} open={open} />
          <Decision d={d} control={control} compact />
        </div>
      )}
      <div className="wb-ledger" role="table" aria-label="探索轮次">
        <div className="wb-lhead" role="row">
          <span role="columnheader">轮次</span>
          <span role="columnheader">探针要回答的问题</span>
          <span role="columnheader">得到的结果</span>
        </div>
        {rows.map((r) => {
          const isCurrent = r === v.current;
          const isOpen = isCurrent || expanded === r.number || r === v.previous;
          return (
            <div
              key={r.number}
              role="row"
              className={`wb-lrow ${isCurrent ? "wb-lcur" : ""} ${isOpen ? "wb-lopen" : ""}`}
            >
              <button
                className="wb-lnum"
                aria-expanded={isOpen}
                disabled={isCurrent || r === v.previous}
                onClick={() =>
                  setExpanded(expanded === r.number ? null : r.number)
                }
              >
                {pad(r.number)}
              </button>
              <div role="cell" className="wb-lq">
                {isOpen && doc(r, "probe.md") ? (
                  <ProbeBody round={r} big={isCurrent} />
                ) : (
                  <span>{headline(doc(r, "probe.md")).text}</span>
                )}
                {isOpen && (
                  <div className="wb-foot">
                    {doc(r, "probe.md") && (
                      <button
                        className="wb-link"
                        onClick={() => open(doc(r, "probe.md")!.path)}
                      >
                        阅读探针
                      </button>
                    )}
                    <Activities round={r} open={open} />
                  </div>
                )}
              </div>
              <div role="cell" className="wb-la">
                {isCurrent ? (
                  <div className="wb-slot">
                    <Status tone={v.phase.tone}>{v.phase.label}</Status>
                    <RunningLine d={d} open={open} />
                    <Decision d={d} control={control} compact />
                  </div>
                ) : isOpen ? (
                  <>
                    <ResultBody round={r} open={open} />
                    <Evidence round={r} open={open} />
                  </>
                ) : (
                  <button
                    className="wb-link wb-left"
                    onClick={() => open(doc(r, "result.md")!.path)}
                  >
                    {headline(doc(r, "result.md")).text}
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/* ---------- Variant C: focus + trail (master–detail; the trail is the history) ---------- */

function VariantC(props: Props) {
  const { detail: d, open, overview } = props;
  const v = view(d);
  const control = !!overview?.control;
  const [selected, setSelected] = useState<number | null>(null);
  useEffect(() => setSelected(null), [d.topic, d.current_round]);
  const focus = d.rounds.find((r) => r.number === selected) ?? v.current;
  const viewingPast = !!focus && focus !== v.current;
  return (
    <div className="wb wb-c">
      <Header {...props} d={d} />
      <div className="wb-split">
        <article
          className={`wb-focus wb-tone-${viewingPast ? "done" : v.phase.tone}`}
          aria-label={viewingPast ? `第 ${focus!.number} 轮` : "现在"}
        >
          {viewingPast && (
            <button className="wb-link" onClick={() => setSelected(null)}>
              ← 回到现在
            </button>
          )}
          {focus && doc(focus, "probe.md") ? (
            <>
              <div className="wb-kicker">
                <span className="wb-round">第 {pad(focus.number)} 轮</span>
                {viewingPast ? (
                  <Status tone="done">已完成</Status>
                ) : (
                  <Status tone={v.phase.tone}>{v.phase.label}</Status>
                )}
                {!viewingPast && (
                  <span className="wb-meta">{v.phase.next}</span>
                )}
              </div>
              <ProbeBody round={focus} />
              {viewingPast ? (
                <div className="wb-answerbox">
                  <span className="wb-col">结果</span>
                  <ResultBody round={focus} open={open} />
                </div>
              ) : (
                <>
                  <RunningLine d={d} open={open} />
                  <Decision d={d} control={control} />
                </>
              )}
              <div className="wb-foot">
                <Evidence round={focus} open={open} />
                <Activities round={focus} open={open} />
              </div>
            </>
          ) : (
            <>
              <NoProbe d={d} open={open} />
              <RunningLine d={d} open={open} />
              <Decision d={d} control={control} />
            </>
          )}
          {!viewingPast && v.previous && (
            <div className="wb-context">
              <span className="wb-col">
                上一轮（第 {pad(v.previous.number)} 轮）告诉我们
              </span>
              <p className="wb-small">
                {headline(doc(v.previous, "probe.md")).text}
              </p>
              <ResultBody round={v.previous} open={open} />
            </div>
          )}
        </article>
        <nav className="wb-trail" aria-label="轮次轨迹">
          <span className="wb-col">轨迹</span>
          <ol>
            {[...d.rounds].reverse().map((r) => (
              <li key={r.number} className={r === focus ? "sel" : ""}>
                <button
                  onClick={() => setSelected(r === v.current ? null : r.number)}
                >
                  <span className="wb-trail-n">
                    {pad(r.number)}{" "}
                    {r.completed
                      ? "· 已完成"
                      : r === v.current
                        ? `· ${v.phase.label}`
                        : ""}
                  </span>
                  <span className="wb-trail-q">
                    {headline(doc(r, "probe.md")).text}
                  </span>
                  {r.completed && (
                    <span className="wb-trail-a">
                      → {headline(doc(r, "result.md")).text}
                    </span>
                  )}
                </button>
              </li>
            ))}
          </ol>
        </nav>
      </div>
    </div>
  );
}

export function WorkbenchPrototype(props: Props & { variant: string }) {
  return props.variant === "B" ? (
    <VariantB {...props} />
  ) : props.variant === "C" ? (
    <VariantC {...props} />
  ) : (
    <VariantA {...props} />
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
    variants.findIndex((v) => v.key === variant),
  );
  const go = (step: number) =>
    setVariant(
      variants[(index + step + variants.length) % variants.length].key,
    );
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, textarea, select")) return;
      if (e.key === "ArrowLeft") go(-1);
      if (e.key === "ArrowRight") go(1);
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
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
          {detail.status} · {detail.activity} · next={detail.next_action} ·
          round={detail.current_round}
          {detail.probe_breakpoint ? " · breakpoint" : ""}
          {detail.execution ? ` · ${detail.execution.role}` : ""}
        </code>
      )}
    </div>
  );
}
