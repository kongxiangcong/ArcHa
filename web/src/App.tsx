import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { poll } from "./poll";
import type { Overview, TopicDetail } from "./types";
import { Canvas } from "./workbench/Canvas";
import { Inspector } from "./workbench/Inspector";
import { useActions, TopicControls, Handoff } from "./workbench/Actions";
import { metrics, phase, type Selection } from "./workbench/model";

function Sparkline({ detail }: { detail: TopicDetail }) {
  const observations = detail.rounds
    .filter((r) => r.completed)
    .map((r) => metrics(r).cycles);
  const metric = observations.find((values) => values.length)?.[0].name;
  const values = observations.flatMap((row) =>
    row
      .filter((c) => c.name === metric)
      .slice(0, 1)
      .map((c) => c.value),
  );
  if (!values.length) return null;
  const min = Math.min(...values),
    max = Math.max(...values);
  const points = values.map((v, i) => [
    4 + (i * 180) / Math.max(1, values.length - 1),
    32 - (26 * (v - min)) / (max - min || 1),
  ]);
  return (
    <figure>
      <figcaption>
        {metric} <b>{values.at(-1)?.toLocaleString()}</b>
      </figcaption>
      <svg
        viewBox="0 0 188 38"
        role="img"
        aria-label={metric + " 按完成轮次变化：" + values.join("、")}
      >
        <polyline points={points.map((p) => p.join(",")).join(" ")} />
        {points.map(([x, y], i) => (
          <circle key={i} cx={x} cy={y} r="2" />
        ))}
      </svg>
    </figure>
  );
}

function TopicProgress({ detail }: { detail: TopicDetail }) {
  const activity = phase(detail);
  const badge = detail.publishing ? "发布中" : activity;
  const verdict = detail.verdict
    ? detail.verdict.decision === "accept"
      ? "已接受"
      : "已拒绝"
    : detail.pending_verdict == null
      ? "未知"
      : detail.pending_verdict
        ? "待审"
        : "无待审候选";
  return (
    <section aria-label="专题运行态摘要">
      <h2>运行态</h2>
      <div className="spread">
        <span className="badge">{badge}</span>
        {badge !== activity && <small>{activity}</small>}
      </div>
      <dl className="topic-progress">
        <div>
          <dt>已执行</dt>
          <dd>
            {detail.completed_rounds} / {detail.max_rounds} 轮
          </dd>
        </div>
        <div>
          <dt>已审核</dt>
          <dd>{detail.reviewed_rounds ?? "未知"}</dd>
        </div>
        <div>
          <dt>正式基线</dt>
          <dd>{detail.baseline_ref ?? "未知"}</dd>
        </div>
        <div>
          <dt>候选裁决</dt>
          <dd>{verdict}</dd>
        </div>
        {detail.policy_state &&
          Object.entries(detail.policy_state).map(([key, value]) => (
            <div key={key}>
              <dt>{key === "low_gain_streak" ? "连续低收益轮次" : key}</dt>
              <dd>
                {typeof value === "string" ? value : JSON.stringify(value)}
              </dd>
            </div>
          ))}
      </dl>
      {detail.status === "COMPLETED" && <p>主目标达成</p>}
      {detail.handoff ? (
        <details>
          <summary>最近实验 Handoff</summary>
          <p className="progress-note">{detail.handoff}</p>
        </details>
      ) : (
        !!detail.completed_rounds && <p>最近实验 Handoff 未知</p>
      )}
      {detail.verdict && (
        <details>
          <summary>裁决理由</summary>
          <p className="progress-note">{detail.verdict.reason}</p>
        </details>
      )}
      <Sparkline detail={detail} />
    </section>
  );
}

function Workbench({
  d,
  writable,
  refresh,
  nav,
  navOpen,
  hideNav,
}: {
  d: TopicDetail;
  writable: boolean;
  refresh: () => void;
  nav: React.ReactNode;
  navOpen: boolean;
  hideNav: () => void;
}) {
  const [selection, setSelection] = useState<Selection | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const a = useActions(d, refresh);
  function open(s: Selection) {
    opener.current = navOpen
      ? document.querySelector(".nav-toggle")
      : (document.activeElement as HTMLElement);
    setSelection(s);
    hideNav();
  }
  const close = useCallback(() => {
    setSelection(null);
    opener.current?.focus();
  }, []);
  return (
    <>
      <aside
        className={"rail " + (navOpen ? "expanded" : "")}
        aria-label="专题导航"
      >
        {nav}
        <TopicProgress detail={d} />
        <section>
          <h2>锚点材料</h2>
          {[
            "GOAL.md",
            "STATE.md",
            ...d.materials
              .map((m) => m.name)
              .filter((n) => n !== "GOAL.md" && n !== "STATE.md"),
          ].map((name) => {
            const m = d.materials.find((m) => m.name === name);
            return (
              <button
                className="anchor"
                disabled={!m}
                key={name}
                onClick={() => open({ path: m?.path, tab: "正文" })}
              >
                <b>{name}</b>
                {name !== "PROGRESS_LOG.md" && (
                  <span className="clamp">
                    {m
                      ? m.sections?.find((section) => !section.empty)?.text ||
                        m.excerpt?.text ||
                        "正文为空"
                      : "材料缺失"}
                  </span>
                )}
              </button>
            );
          })}
        </section>
        {writable && <TopicControls d={d} a={a} />}
      </aside>
      <main id="main" tabIndex={-1}>
        <div className="headline">
          <div>
            <small>探索专题</small>
            <h1>{d.topic}</h1>
          </div>
          <span>{writable ? "" : "只读模式"}</span>
        </div>
        {(a.failure || d.error) && <p role="alert">{a.failure || d.error}</p>}
        {a.pending && <p role="status">控制请求处理中…</p>}
        <Canvas
          d={d}
          open={open}
          close={() => {
            if (selection) close();
            hideNav();
          }}
          handoff={
            <Handoff
              key={String(d.current_round) + phase(d)}
              d={d}
              a={a}
              writable={writable}
            />
          }
        />
      </main>
      {selection && (
        <Inspector
          key={[
            selection.path,
            selection.step,
            selection.role,
            selection.tab,
          ].join("/")}
          target={selection}
          d={d}
          close={close}
        />
      )}
    </>
  );
}
export default function App() {
  const [overview, setOverview] = useState<Overview>();
  const [topic, setTopic] = useState(
    new URLSearchParams(location.search).get("topic") || "",
  );
  const [detail, setDetail] = useState<TopicDetail>();
  const [overviewError, setOverviewError] = useState("");
  const [readError, setReadError] = useState("");
  const [revision, refresh] = useState(0);
  const [navOpen, setNavOpen] = useState(false);
  useEffect(() => {
    if (!navOpen) return;
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setNavOpen(false);
        document.querySelector<HTMLButtonElement>(".nav-toggle")?.focus();
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [navOpen]);
  const [theme, setTheme] = useState(
    localStorage.getItem("archa-theme") || "system",
  );
  useEffect(() => {
    const media = matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.theme =
        theme === "system" ? (media.matches ? "dark" : "light") : theme;
    };
    apply();
    media.addEventListener("change", apply);
    localStorage.setItem("archa-theme", theme);
    return () => media.removeEventListener("change", apply);
  }, [theme]);
  useEffect(() => {
    let active = true;
    const cancel = poll(async () => {
      try {
        const v = await api.topics();
        if (active) {
          setOverview(v);
          setOverviewError("");
          setTopic((t) => t || v.topics[0]?.topic || "");
        }
      } catch (e) {
        if (active) setOverviewError(String(e));
      }
    }, 2000);
    return () => {
      active = false;
      cancel();
    };
  }, []);
  useEffect(() => {
    if (!topic) return;
    const url = new URL(location.href);
    url.searchParams.set("topic", topic);
    history.replaceState(null, "", url);
    let active = true;
    const cancel = poll(async () => {
      try {
        const d = await api.topic(topic);
        if (active) {
          setDetail(d);
          setReadError("");
        }
      } catch (e) {
        if (active) setReadError(String(e));
      }
    }, 700);
    return () => {
      active = false;
      cancel();
    };
  }, [topic, revision]);
  const nav = (
    <section>
      <h2>探索专题</h2>
      <nav aria-label="探索专题列表">
        {overview?.topics.map((t) => (
          <button
            className="topic"
            key={t.topic}
            aria-current={topic === t.topic ? "page" : undefined}
            onClick={() => {
              setReadError("");
              setTopic(t.topic);
              setNavOpen(false);
            }}
          >
            <b>{t.topic}</b>
            <small data-state={t.publishing ? "发布中" : phase(t)}>
              {t.publishing ? "发布中" : phase(t)}
            </small>
          </button>
        ))}
      </nav>
    </section>
  );
  return (
    <>
      <a className="skip-link" href="#main">
        跳至内容
      </a>
      <header>
        <div>
          <button
            className="nav-toggle"
            aria-expanded={navOpen}
            onClick={() => setNavOpen(!navOpen)}
          >
            专题导航
          </button>
          <strong>ArcHa</strong> 探索工作台{" "}
          {overview?.demo && <span className="badge">离线演示</span>}
        </div>
        <select
          aria-label="主题"
          value={theme}
          onChange={(e) => setTheme(e.target.value)}
        >
          <option value="system">跟随系统</option>
          <option value="light">浅色</option>
          <option value="dark">深色</option>
        </select>
      </header>
      {(overviewError || readError) && (
        <p role="alert">{overviewError || readError}</p>
      )}
      <div className="layout">
        {detail?.topic === topic && detail ? (
          <Workbench
            key={topic}
            d={detail}
            writable={
              !!overview?.control &&
              !overview.demo &&
              !readError &&
              !overviewError
            }
            refresh={() => refresh((n) => n + 1)}
            nav={nav}
            navOpen={navOpen}
            hideNav={() => setNavOpen(false)}
          />
        ) : (
          <>
            <aside
              aria-label="专题导航"
              className={"rail " + (navOpen ? "expanded" : "")}
            >
              {nav}
            </aside>
            <main
              id="main"
              tabIndex={-1}
              ref={(loading) => {
                if (!loading) return;
                return () => {
                  if (document.activeElement === loading)
                    queueMicrotask(() =>
                      document.getElementById("main")?.focus(),
                    );
                };
              }}
            >
              <p className="empty">
                {readError
                  ? "专题读取失败"
                  : overview && !overview.topics.length
                    ? "暂无探索专题"
                    : "正在读取专题…"}
              </p>
            </main>
          </>
        )}
      </div>
    </>
  );
}
