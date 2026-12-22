import { useState } from "react";
import { relativeTime } from "../lib/formatters";

// The short review on a card that asks for the user's consent: what a call is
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

const FEW = 5; // items that are shown without a click

function Toggle({ open, setOpen, children }) {
  return (
    <button
      type="button"
      aria-expanded={open}
      onClick={() => setOpen(!open)}
      className="w-full flex items-start gap-2 text-left text-xs text-dim"
    >
      <span className="min-w-0 break-words">{children}</span>
      <span className="shrink-0 ml-auto">{open ? "Hide" : "Show"}</span>
    </button>
  );
}

// What a command does for one reason: "total" sums up several deletes.
function Group({ group, startOpen }) {
  const [open, setOpen] = useState(startOpen);
  return (
    <li className="rounded-lg bg-inset p-2.5 space-y-1.5">
      <p className="text-sm text-heading whitespace-pre-line break-words">{group.reason}</p>
      {group.total && <Toggle open={open} setOpen={setOpen}>{group.total}</Toggle>}
      {(open || !group.total) && group.targets.length > 0 && (
        <ul className="max-h-60 overflow-y-auto space-y-1.5 text-xs text-dim">
          {group.targets.map((t, i) => (
            <li key={i}>
              <p className="font-mono text-body break-all">{t.path}</p>
              {t.size ? `${t.size}, last changed ${relativeTime(new Date(t.changed * 1000).toISOString())}` : t.note}
            </li>
          ))}
          {group.more > 0 && <li>and {group.more} more</li>}
        </ul>
      )}
    </li>
  );
}

function Command({ review, startOpen }) {
  const [open, setOpen] = useState(startOpen && review.show_command);
  const few = review.groups.reduce((n, g) => n + g.targets.length, 0) <= FEW;
  return (
    <>
      <ul className="space-y-2">
        {review.groups.map((group) => <Group key={group.reason} group={group} startOpen={startOpen && few} />)}
      </ul>
      <Toggle open={open} setOpen={setOpen}>The whole command</Toggle>
      {open && (
        <pre className="max-h-40 overflow-y-auto rounded-lg bg-inset p-2 font-mono text-[11px] leading-snug text-body whitespace-pre-wrap break-words">
          {review.command}
        </pre>
      )}
    </>
  );
}

function outcome({ answer, done, changed, review }) {
  if (changed) return changed.length === 1 ? "Changed so far:" : `Changed so far, ${changed.length} files:`;
  if (answer != null && answer !== "Allow" && answer !== "Always allow") return "Nothing was changed.";
  if (done == null) return null;
  if (review.files) return done ? "Changed:" : "The edit failed, nothing was changed.";
  if (review.header !== "Delete") return done ? "Done:" : "The command failed:";
  return done ? "Deleted:" : "The command failed, so this may be only partly deleted:";
}

export default function ChangeReview({ item }) {
  const { review, changed, answer, left = [] } = item;
  const files = changed || review.files;
  const result = outcome(item);
  return (
    <div className="mb-2.5 space-y-2">
      {result && <p className="text-xs text-heading">{result}</p>}
      {files
        ? files.map((file) => <File key={file.path} file={file} showPath={!!changed} startOpen={answer == null} />)
        : <Command review={review} startOpen={answer == null} />}
      {left.length > 0 && (
        <p className="text-xs text-danger break-all">
          Still there: {left.slice(0, FEW).join(", ")}{left.length > FEW && ` and ${left.length - FEW} more`}
        </p>
      )}
    </div>
  );
}
