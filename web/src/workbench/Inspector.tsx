import { lazy, Suspense, useEffect, useRef, useState } from "react";
import type { TopicDetail, Role } from "../types";
import { roleNames, stepName, type Selection, type Tab } from "./model";
const Reader = lazy(() => import("./Reader"));
import { Trace } from "./Trace";

const tabs: Tab[] = ["正文", "动作时间线", "原始日志"];
export function Inspector({
  target,
  d,
  close,
}: {
  target: Selection;
  d: TopicDetail;
  close: () => void;
}) {
  const [tab, setTab] = useState(target.tab);
  const [selectedPath, setPath] = useState(target.path);
  const [role, setRole] = useState<Role>(target.role || "expert");
  const [selectedAttempt, setAttempt] = useState<string>();
  const [copied, setCopied] = useState("");
  const panel = useRef<HTMLElement>(null);
  const round = d.rounds.find((r) => r.number === target.step);
  const path =
    selectedPath ??
    round?.materials.find(
      (m) => m.name === (target.role === "executor" ? "result.md" : "probe.md"),
    )?.path;
  const open = (next: string) => {
    setPath(next);
    setCopied("");
    panel.current?.scrollTo(0, 0);
  };
  useEffect(() => {
    panel.current?.focus();
  }, [target]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        close();
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [close]);
  const roles = new Set(
    [target.role, ...(round?.logs.map((l) => l.role) || [])].filter(
      (r): r is Role => !!r,
    ),
  );
  const attempts = round?.attempts.filter((item) => item.role === role) ?? [];
  const attempt =
    attempts.find((item) => item.id === selectedAttempt) ?? attempts.at(-1);
  const openAttemptMaterial = (next: string) => {
    open(next);
    setTab("正文");
  };
  return (
    <aside
      id="material-reader"
      ref={panel}
      tabIndex={-1}
      onKeyDown={(e) => {
        if (e.key !== "Tab") return;
        const items = e.currentTarget.querySelectorAll<HTMLElement>(
          "button:enabled, a[href]",
        );
        const first = items[0],
          last = items[items.length - 1];
        if (
          e.shiftKey &&
          (e.target === first || e.target === e.currentTarget)
        ) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && e.target === last) {
          e.preventDefault();
          first.focus();
        }
      }}
      role="dialog"
      aria-label="材料检视"
      className="reader-drawer"
    >
      <div className="drawer-actions">
        <strong>
          {target.step ? stepName(target.step) : "锚点材料"} ·{" "}
          {target.role ? roleNames[target.role] : path?.split("/").pop()}
        </strong>
        <button onClick={close}>关闭材料</button>
      </div>
      <div role="tablist" aria-label="检视内容">
        {tabs.map((t) => (
          <button
            role="tab"
            key={t}
            aria-selected={t === tab}
            disabled={t !== "正文" && !target.step}
            onClick={() => setTab(t)}
          >
            {t}
          </button>
        ))}
      </div>
      <div role="tabpanel" aria-label={tab}>
        {tab === "正文" ? (
          <>
            {round && (
              <nav aria-label="轮次材料">
                {round.materials.map((m) => (
                  <button
                    key={m.path}
                    aria-pressed={path === m.path}
                    onClick={() => open(m.path)}
                  >
                    {m.name}
                  </button>
                ))}
              </nav>
            )}
            {path ? (
              <>
                <div className="material-path">{path}</div>
                <button
                  onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(path);
                      setCopied("已复制路径");
                    } catch (e) {
                      setCopied(String(e));
                    }
                  }}
                >
                  {copied || "复制路径"}
                </button>
                <Suspense fallback={<p role="status">读取材料…</p>}>
                  <Reader key={path} path={path} onOpen={open} />
                </Suspense>
              </>
            ) : (
              <p>尚无轮次材料</p>
            )}
          </>
        ) : (
          <>
            <nav aria-label="角色调用">
              {Array.from(roles, (r) => (
                <button
                  key={r}
                  aria-pressed={r === role}
                  onClick={() => {
                    setRole(r);
                    setAttempt(undefined);
                  }}
                >
                  {roleNames[r]}
                </button>
              ))}
            </nav>
            {attempt && (
              <>
                <nav aria-label="调用尝试">
                  {attempts.map((item, index) => (
                    <button
                      key={item.id}
                      aria-pressed={item.id === attempt.id}
                      onClick={() => setAttempt(item.id)}
                    >
                      {index + 1} · {item.repair ? "补交" : "调用"}
                    </button>
                  ))}
                </nav>
                <nav aria-label="尝试材料">
                  <button
                    onClick={() => openAttemptMaterial(attempt.prompt.path)}
                  >
                    Prompt
                  </button>
                  <button
                    onClick={() => openAttemptMaterial(attempt.receipt.path)}
                  >
                    退出与发布回执
                  </button>
                  {attempt.drafts.map((material) => (
                    <button
                      key={material.path}
                      onClick={() => openAttemptMaterial(material.path)}
                    >
                      草稿 · {material.name}
                    </button>
                  ))}
                  {attempt.published.map((material) => (
                    <button
                      key={material.path}
                      onClick={() => openAttemptMaterial(material.path)}
                    >
                      正式 · {material.name}
                    </button>
                  ))}
                </nav>
              </>
            )}
            {round ? (
              <Trace
                key={[round.number, role, attempt?.id, tab].join("/")}
                topic={d.topic}
                step={round.number}
                role={role}
                attempt={attempt?.id}
                raw={tab === "原始日志"}
                logPath={
                  tab === "原始日志"
                    ? (attempt?.log.path ??
                      round.logs.find((l) => l.role === role)?.path)
                    : undefined
                }
              />
            ) : (
              <p>尚无轮次材料</p>
            )}
          </>
        )}
      </div>
    </aside>
  );
}
