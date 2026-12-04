import { useEffect, useRef, useState } from "react";
import { displayValue } from "./SubmittedStageInputs";

export const excerpt = (text: string) => text.length > 320 ? text.slice(0, 320) + "…" : text;

export function StageTextExcerpt({ url, filename }: { url: string; filename?: string }) {
  const paragraph = useRef<HTMLParagraphElement>(null);
  const [text, setText] = useState<string>();
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(url, { headers: { Range: "bytes=0-1283" }, signal: controller.signal });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        // Only read a bounded response, even if a server ignores the range.
        if (response.status !== 206 && Number(response.headers.get("Content-Length") ?? Infinity) > 1284) return;
        setText(displayValue(excerpt(await response.text())));
      } catch (error) {
        if (!controller.signal.aborted) setText(`Preview unavailable (${String(error)})`);
      }
    }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) {
        observer.disconnect();
        void load();
      }
    });
    if (paragraph.current) observer.observe(paragraph.current);
    return () => { observer.disconnect(); controller.abort(); };
  }, [url]);
  return <p ref={paragraph} className="min-h-px whitespace-pre-wrap">{text ?? (filename && <code>{filename}</code>)}</p>;
}
