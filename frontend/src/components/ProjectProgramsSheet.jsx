import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { ShieldAlert } from "lucide-react";
import { allowProjectPrograms } from "../lib/api";
import { answerPrograms, subscribeProjectPrograms } from "../lib/projectPrograms";
import { useProjectName } from "../contexts/FoldersContext";

const cancel = () => answerPrograms(false);

/** Mounted once (App.jsx). Shows the dialog for the current askToAllow() call. */
export function ProjectProgramsHost() {
  const [request, setRequest] = useState(null);
  useEffect(() => subscribeProjectPrograms(setRequest), []);
  if (!request) return null;
  return <ProjectProgramsSheet key={request.id} project={request.project} programs={request.programs} />;
}

function ProjectProgramsSheet({ project, programs }) {
  const projectName = useProjectName();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") cancel(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const allow = async () => {
    setSaving(true);
    setError("");
    try {
      await allowProjectPrograms(project, programs.map((p) => p.key));
      answerPrograms(true);
    } catch (err) {
      setError(err.message);
      setSaving(false);
    }
  };

  // Above DivergePrompt (z-index 9998), which stays open while it launches.
  return createPortal(
    <div data-overlay className="fixed inset-0 z-[9999] flex items-end sm:items-center justify-center">
      <div className="absolute inset-0 bg-black/40" style={{ touchAction: "none" }} onClick={saving ? undefined : cancel} />
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`Allow programs from ${projectName(project)}`}
        className="relative w-full sm:max-w-md max-h-[85vh] flex flex-col bg-page rounded-t-[20px] sm:rounded-2xl shadow-2xl"
        style={{ paddingBottom: "env(safe-area-inset-bottom, 0px)" }}
      >
        <div className="shrink-0 flex items-start gap-3 px-5 pt-4 pb-3">
          <ShieldAlert className="shrink-0 w-6 h-6 text-accent" />
          <div className="min-w-0">
            <h3 className="text-base font-semibold text-heading break-words">Allow programs from {projectName(project)}?</h3>
            <p className="text-sm text-dim mt-1">
              Files in this project start these on your computer whenever an agent starts,
              without asking. Allow them only if you trust where the project comes from.
            </p>
          </div>
        </div>
        <ul className="min-h-0 overflow-y-auto px-5 space-y-2">
          {programs.map((p) => (
            <li key={p.key} className="rounded-lg bg-surface px-3 py-2">
              <p className="text-sm font-medium text-heading break-words">{p.title}</p>
              {p.detail && (
                <pre className="mt-1 max-h-40 overflow-y-auto text-xs font-mono text-body whitespace-pre-wrap break-all">{p.detail}</pre>
              )}
              <p className="mt-1 text-xs text-dim break-all">{p.file}</p>
            </li>
          ))}
        </ul>
        <div className="shrink-0 px-5 pt-3 pb-5">
          {error && <p className="text-sm text-danger mb-3">{error}</p>}
          <div className="flex gap-3">
            <button
              type="button"
              onClick={cancel}
              disabled={saving}
              className="flex-1 min-h-[44px] rounded-lg bg-surface text-body text-sm font-medium hover:bg-input transition-colors disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={allow}
              disabled={saving}
              className="flex-1 min-h-[44px] rounded-lg bg-accent text-accent-ink text-sm font-semibold hover:opacity-90 transition-opacity disabled:opacity-50"
            >
              Allow and start
            </button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}
