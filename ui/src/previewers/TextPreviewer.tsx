import { extractSafeHttpUrl } from "../utils/url";

export interface TextPreviewerProps {
  content: string;
}

export function TextPreviewer({ content }: TextPreviewerProps) {
  const lines = content.split(/\r?\n/);

  return (
    <div className="overflow-x-auto rounded border border-[var(--border-subtle)] bg-[var(--bg-app)] p-3 font-mono text-xs leading-relaxed text-[var(--text-primary)]">
      <div className="space-y-0.5">
        {lines.map((line, idx) => (
          <div key={idx} className="flex items-start gap-3">
            <span className="w-8 shrink-0 text-right select-none text-[var(--text-tertiary)]">
              {idx + 1}
            </span>
            <span className="flex-1 whitespace-pre-wrap break-all">
              {line.split(/(^|\s)(https?:\/\/\S+)/i).map((part, index) => {
                const href = /^https?:\/\//i.test(part) ? extractSafeHttpUrl(part) : null;
                return href ? (
                  <a
                    key={index}
                    href={href}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="underline text-[var(--color-primary)]"
                  >
                    {part}
                  </a>
                ) : part;
              })}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
