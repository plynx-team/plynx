import { useMemo } from "react";

const REPORT_POLICY = [
  "default-src 'none'",
  "script-src 'unsafe-inline'",
  "style-src 'unsafe-inline'",
  "img-src data:",
  "form-action 'none'",
  "base-uri 'none'",
].join("; ");

export function HtmlPreviewer({ content }: { content: string }) {
  const document = useMemo(() => {
    const report = `<!doctype html><meta http-equiv="Content-Security-Policy" content="${REPORT_POLICY}">${content}`;
    const escaped = report.replaceAll("&", "&amp;").replaceAll('"', "&quot;").replaceAll("<", "&lt;");
    // The wrapper's policy also blocks navigation of the report frame to network URLs.
    return `<!doctype html>
<meta http-equiv="Content-Security-Policy" content="frame-src 'none'">
<style>html,body,iframe{width:100%;height:100%;margin:0;border:0;display:block}</style>
<iframe title="Report" sandbox="allow-scripts" referrerpolicy="no-referrer" srcdoc="${escaped}"></iframe>`;
  }, [content]);

  return (
    <iframe className="block h-full w-full border-0 bg-white"
      title="Interactive HTML preview" srcDoc={document} />
  );
}
