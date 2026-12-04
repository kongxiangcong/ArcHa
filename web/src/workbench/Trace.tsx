import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { poll } from "../poll";
import type { AgentEvent, Role } from "../types";

const badges: Record<string, string> = {
  command: "CMD",
  tool: "TOOL",
  message: "MSG",
  error: "ERR",
  diagnostic: "ERR",
};
export function Trace({
  topic,
  step,
  role,
  attempt,
  logPath,
  raw,
}: {
  topic: string;
  step: number;
  role: Role;
  attempt?: string;
  logPath?: string;
  raw: boolean;
}) {
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [log, setLog] = useState("");
  const [diagnostic, setDiagnostic] = useState("");
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const output = useRef<HTMLPreElement>(null);
  const following = useRef(true);
  useEffect(() => {
    let active = true,
      seq = 0,
      offset = 0,
      stream: string | null = null;
    let fileId: string | undefined;
    const cancel = poll(async () => {
      try {
        let more = true;
        while (active && more) {
          const batch = await api.events(
            topic,
            step,
            role,
            seq,
            stream,
            attempt,
          );
          if (!active) return;
          if (batch.reset) {
            offset = 0;
            setLog("");
          }
          stream = batch.stream;
          seq = batch.next_seq;
          more = batch.more;
          if (!raw && (batch.reset || batch.events.length))
            setEvents((old) =>
              batch.reset ? batch.events : [...old, ...batch.events],
            );
          setDiagnostic(batch.diagnostic || "");
        }
        if (raw && logPath && active) {
          const chunk = await api.material(logPath, offset);
          if (!active) return;
          if (offset && chunk.offset && fileId !== chunk.file_id) {
            offset = 0;
            setLog("");
            return;
          }
          fileId = chunk.file_id;
          if (chunk.text || chunk.offset !== offset) {
            const check = await api.events(
              topic,
              step,
              role,
              seq,
              stream,
              attempt,
            );
            if (!active || check.reset) return;
            setLog((old) => (chunk.offset ? old + chunk.text : chunk.text));
            offset = chunk.next_offset;
          }
        }
        if (active) {
          setLoaded(true);
          setError("");
        }
      } catch (e) {
        if (active) setError(String(e));
      }
    }, 700);
    return () => {
      active = false;
      cancel();
    };
  }, [topic, step, role, attempt, raw, logPath]);
  useEffect(() => {
    if (output.current && following.current)
      output.current.scrollTop = output.current.scrollHeight;
  }, [log]);
  const start = Date.parse(events[0]?.ts);
  return (
    <>
      {error && <p role="alert">{error}</p>}
      {diagnostic && <p role="alert">{diagnostic}</p>}
      {!loaded && !error && <p role="status">读取角色调用…</p>}
      {raw ? (
        <pre
          className="plain-output"
          ref={output}
          onScroll={(e) => {
            const el = e.currentTarget;
            following.current =
              el.scrollHeight - el.scrollTop - el.clientHeight < 4;
          }}
          aria-label="角色原始日志"
        >
          {log || "尚无输出"}
        </pre>
      ) : (
        <>
          {loaded && !events.length && <p>此调用无结构化事件</p>}
          <ol className="timeline" aria-label="调用事件">
            {events.map((event) => {
              const elapsed = (Date.parse(event.ts) - start) / 1000;
              return (
                <li key={event.seq}>
                  <small>
                    {event.status === "error"
                      ? "ERR"
                      : badges[event.kind] || "SYS"}
                  </small>{" "}
                  <strong>{event.title}</strong>{" "}
                  <time title={event.ts}>
                    {Number.isFinite(elapsed)
                      ? "+" + elapsed.toFixed(1) + "s"
                      : event.ts}
                  </time>
                  <div>{event.status}</div>
                  {event.detail && <p>{event.detail}</p>}
                </li>
              );
            })}
          </ol>
        </>
      )}
    </>
  );
}
