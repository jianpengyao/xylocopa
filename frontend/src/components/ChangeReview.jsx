import { useState } from "react";
import { relativeTime } from "../lib/formatters";

// The short review on a card about a change outside the project: what a call is
// about to change or, once it ran, what was changed (orchestrator/outside_changes.py).

const TINTS = { "+": "ok-tint-15 text-body", "-": "danger-tint-15 text-body", "@": "text-faint" };

function File({ file, showPath, startOpen }) {
  const [open, setOpen] = useState(startOpen);
  const hasDiff = file.diff.length > 0;
  return (
    <div className="space-y-1">
      <button
        type="button"
        disabled={!hasDiff}
        aria-expanded={hasDiff ? open : undefined}
        onClick={() => setOpen(!open)}
        className="w-full flex items-start gap-2 text-left text-xs text-dim"
      >
        {showPath && <span className="min-w-0 flex-1 font-mono text-body break-all">{file.path}</span>}
        {file.edits > 1 && <span className="shrink-0">{file.edits} edits</span>}
        {file.new && <span className="shrink-0">new</span>}
        {file.added != null && (
          <span className="shrink-0 font-mono">
            <span className="text-ok">+{file.added}</span> <span className="text-danger">−{file.removed}</span>
          </span>
        )}
        {hasDiff && <span className="shrink-0 ml-auto">{open ? "Hide" : "Show"}</span>}
      </button>
      {file.note && <p className="text-xs text-dim">{file.note}</p>}
      {hasDiff && open && (
        <div className="max-h-72 overflow-y-auto rounded-lg bg-inset py-1.5 font-mono text-[11px] leading-snug">
          {file.diff.map((line, i) => (
            <div key={i} className={`px-2 whitespace-pre-wrap break-words ${TINTS[line[0]] || "text-body"}`}>
              {line.startsWith("@@") ? line.slice(3) : line}
            </div>
          ))}
          {file.cut > 0 && <div className="px-2 text-faint">… {file.cut} more lines</div>}
        </div>
      )}
    </div>
  );
}

function Deletes({ review }) {
  return (
    <>
      <ul className="space-y-1.5">
        {review.targets.map((t) => (
          <li key={t.path} className="text-xs">
            <p className="font-mono text-body break-all">{t.path}</p>
            <p className="text-dim">
              {t.size ? `${t.size}, last changed ${relativeTime(new Date(t.changed * 1000).toISOString())}` : t.note}
            </p>
          </li>
        ))}
        {review.more_targets > 0 && <li className="text-xs text-dim">and {review.more_targets} more</li>}
      </ul>
      <p className="text-xs text-dim">The whole command:</p>
      <pre className="max-h-40 overflow-y-auto rounded-lg bg-inset p-2 font-mono text-[11px] leading-snug text-body whitespace-pre-wrap break-words">
        {review.command}
      </pre>
    </>
  );
}

function outcome({ answer, done, changed, review }) {
  if (changed) return changed.length === 1 ? "Changed so far:" : `Changed so far, ${changed.length} files:`;
  if (answer != null && answer !== "Allow" && answer !== "Always allow") return "Nothing was changed.";
  if (done == null) return null;
  if (done) return review.files ? "Changed:" : "Deleted:";
  return review.files ? "The edit failed, nothing was changed." : "The command failed, so this may be only partly deleted:";
}

export default function ChangeReview({ item }) {
  const { review, changed, answer } = item;
  const files = changed || review.files;
  const result = outcome(item);
  return (
    <div className="mb-2.5 space-y-2">
      {result && <p className="text-xs text-heading">{result}</p>}
      {files
        ? files.map((file) => <File key={file.path} file={file} showPath={!!changed} startOpen={answer == null} />)
        : <Deletes review={review} />}
    </div>
  );
}
