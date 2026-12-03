import { createContext, useContext, useEffect, useRef, useState } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../api";
import type { Content } from "../types";
const ReaderNavigation = createContext({
  path: "",
  onOpen: (_path: string) => {},
});
const markdownComponents: Components = {
  code: ({ className, children }) => (
    <code className={className}>
      {className?.startsWith("language-")
        ? String(children)
            .split(
              /("[^"\n]*"|'[^'\n]*'|\b(?:def|class|return|import|from|if|else|for|while|const|let|function|true|false|None|True|False)\b)/g,
            )
            .map((part, index) => (
              <span
                key={index}
                className={
                  /^['"]/.test(part)
                    ? "code-string"
                    : /^(def|class|return|import|from|if|else|for|while|const|let|function|true|false|None|True|False)$/.test(
                          part,
                        )
                      ? "code-keyword"
                      : undefined
                }
              >
                {part}
              </span>
            ))
        : children}
    </code>
  ),
  img: ({ alt }) => <span>[图片：{alt}]</span>,
  a: function MaterialLink({ href, children }) {
    const { path, onOpen } = useContext(ReaderNavigation);
    if (!href) return <span>{children}</span>;
    if (/^https?:\/\//i.test(href))
      return (
        <a href={href} target="_blank" rel="noreferrer">
          {children}
        </a>
      );
    if (/^[a-z]+:/i.test(href) || href.startsWith("//"))
      return <span>{children}</span>;
    return (
      <button
        className="text-link"
        onClick={() => {
          const parent = path.slice(0, path.lastIndexOf("/") + 1);
          onOpen(
            decodeURIComponent(
              href.startsWith("/") ? href : parent + href.split("#")[0],
            ),
          );
        }}
      >
        {children}
      </button>
    );
  },
};
export default function Reader({
  path,
  onOpen,
}: {
  path: string;
  onOpen: (path: string) => void;
}) {
  const [content, setContent] = useState<Content>();
  const [error, setError] = useState("");
  const generation = useRef(0);
  useEffect(() => {
    const requested = generation.current;
    api
      .material(path)
      .then((value) => {
        if (generation.current === requested) setContent(value);
      })
      .catch((error) => {
        if (generation.current === requested) setError(String(error));
      });
    return () => {
      generation.current++;
    };
  }, [path]);
  const more = async () => {
    if (!content) return;
    const requestedGeneration = generation.current;
    try {
      const next = await api.material(path, content.next_offset);
      if (generation.current === requestedGeneration) {
        setContent({ ...next, text: content.text + next.text });
        setError("");
      }
    } catch (error) {
      if (generation.current === requestedGeneration) setError(String(error));
    }
  };
  return (
    <>
      {error && <p role="alert">{error}</p>}
      {!content && !error && <p role="status">读取材料…</p>}
      {content && (
        <>
          {!/\.md$/i.test(path) ? (
            <pre className="plain-output">{content.text || "尚无输出"}</pre>
          ) : (
            <div className="markdown">
              <ReaderNavigation.Provider value={{ path: content.path, onOpen }}>
                <Markdown
                  remarkPlugins={[remarkGfm]}
                  skipHtml
                  components={markdownComponents}
                >
                  {content.text}
                </Markdown>
              </ReaderNavigation.Provider>
            </div>
          )}
          {content.more && <button onClick={more}>读取更多</button>}
        </>
      )}
    </>
  );
}
