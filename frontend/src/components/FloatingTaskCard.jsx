import { useState, useCallback, useEffect, useRef, useMemo } from "react";
import { useNavigate, useLocation } from "react-router-dom";
import { fetchTaskV2, updateTaskV2 } from "../lib/api";
import { renderMarkdown, splitAttachments } from "../lib/formatters";
import { modelDisplayName } from "../lib/constants";
import { uploadUrl } from "../lib/urls";
import ImageLightbox from "./ImageLightbox";
import LoadError from "./LoadError";
import useEditDraft from "../hooks/useEditDraft";
import { useProjectName } from "../contexts/FoldersContext";
import { useToast } from "../contexts/ToastContext";
import { forwardState } from "../lib/nav";
import { sayWhy } from "../lib/sayWhy";

const STATUS_DOT = {
  inbox: "bg-slate-400",
  pending: "bg-blue-500",
  executing: "bg-accent",
  complete: "bg-ok",
  failed: "bg-red-500",
  cancelled: "bg-gray-400",
  timeout: "bg-orange-500",
};

const STATUS_LABEL = {
  inbox: "Inbox",
  pending: "Waiting",
  executing: "Working",
  complete: "Done",
  failed: "Failed",
  cancelled: "Dropped",
  timeout: "Timed out",
  review: "Review",
  merging: "Merging",
  conflict: "Conflict",
  planning: "Planning",
  rejected: "Rejected",
};

function fileName(p) { return p.split("/").pop() || p; }
function isImagePath(p) { return /\.(png|jpe?g|gif|webp|svg|bmp|ico)$/i.test(p); }

export default function FloatingTaskCard({ taskId, onClose, onAction }) {
  const navigate = useNavigate();
  const location = useLocation();
  const [task, setTask] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [editing, setEditing] = useState(null); // "title", "description" or "note"
  const [selectedPill, setSelectedPill] = useState(null);
  const [lightboxIndex, setLightboxIndex] = useState(null);
  const drafts = {
    title: useEditDraft(taskId ? `task-edit:${taskId}:title` : null, task && (task.title || "")),
    description: useEditDraft(taskId ? `task-edit:${taskId}:desc` : null, task && (task.description || "")),
    note: useEditDraft(taskId ? `task-edit:${taskId}:note` : null, task && (task.note || ""), { plainText: true }),
  };
  const draftsRef = useRef(drafts);
  draftsRef.current = drafts;
  const toast = useToast();
  const projectName = useProjectName();
  const cardRef = useRef(null);
  const parsed = useMemo(() => splitAttachments(task?.description), [task?.description]);

  const load = useCallback(() => (
    fetchTaskV2(taskId)
      .then((t) => {
        setTask(t);
        setError(null);
        if (t.attempt_agents?.length) setSelectedPill(t.attempt_agents.length - 1);
      })
      .catch(setError)
      .finally(() => setLoading(false))
  ), [taskId]);
  useEffect(() => {
    if (!taskId) return;
    setLoading(true);
    load();
  }, [taskId, load]);

  const close = () => {
    document.activeElement?.blur(); // saves the open field: once the card is gone, it can't
    onClose();
  };
  const closeRef = useRef(close);
  closeRef.current = close;
  useEffect(() => {
    const handler = (e) => {
      if (cardRef.current && !cardRef.current.contains(e.target)) closeRef.current();
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  const edit = (field) => { drafts[field].settle(); setEditing(field); };
  const value = (field) => drafts[field].text ?? (task[field] || "");

  /** When a field is left. If it can't be saved, it stays open with its text. */
  const save = async (field) => {
    const { text } = drafts[field];
    const next = text?.trim();
    if (text !== null && next !== (task[field] || "")) {
      try {
        setTask(await updateTaskV2(task.id, { [field]: next || null }));
      } catch (e) {
        toast.error(sayWhy("Couldn't save", e));
        return;
      }
      const now = draftsRef.current[field];
      now.markSaved(next);
      if (now.text !== text) return; // the user types again
    }
    leave(field);
  };
  const leave = (field) => {
    drafts[field].drop();
    setEditing((open) => (open === field ? null : open));
  };

  if (!taskId) return null;

  const canEdit = task?.status === "inbox";
  const statusKey = task?.status?.toLowerCase();

  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/40 p-4">
      <div ref={cardRef} className="bg-surface rounded-2xl shadow-[0_8px_30px_rgba(0,0,0,0.12)] dark:shadow-[0_8px_30px_rgba(0,0,0,0.4)] border border-divider max-w-md w-full max-h-[80vh] overflow-y-auto">

        {/* ── Header: close + title ── */}
        <div className="px-5 pt-5 pb-3">
          <div className="flex items-start justify-between gap-3">
            <div className="flex-1 min-w-0">
              {editing === "title" ? (
                <input
                  autoComplete="off"
                  autoFocus
                  aria-label="Title"
                  value={value("title")}
                  onChange={(e) => drafts.title.setText(e.target.value)}
                  onBlur={() => save("title")}
                  onKeyDown={(e) => { if (e.key === "Enter") save("title"); if (e.key === "Escape") leave("title"); }}
                  className="w-full text-lg font-semibold text-heading bg-transparent px-0 py-0 border-0 border-b border-accent focus:outline-none"
                />
              ) : (
                <h3
                  onClick={() => { if (canEdit) edit("title"); }}
                  className={`text-lg font-semibold text-heading leading-snug ${canEdit ? "cursor-pointer hover:text-accent" : ""}`}
                >
                  {task ? task.title || "Untitled" : ""}
                </h3>
              )}
            </div>
            <button type="button" onClick={close} aria-label="Close"
              className="shrink-0 w-7 h-7 flex items-center justify-center rounded-full text-faint hover:text-body hover:bg-input transition-colors -mt-0.5">
              <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
        </div>

        {loading ? (
          <div className="px-5 pb-5 text-center text-dim text-sm">Loading…</div>
        ) : task ? (
          <>
            {/* ── Tags (matches InboxCard style) ── */}
            <div className="px-5 flex flex-wrap items-center gap-1.5">
              {/* Status dot + label */}
              <span className="text-[10px] font-medium px-1.5 py-px rounded-full bg-elevated text-dim inline-flex items-center gap-1">
                <span className={`w-1.5 h-1.5 rounded-full ${STATUS_DOT[statusKey] || "bg-gray-400"} ${statusKey === "executing" ? "animate-pulse" : ""}`} />
                {STATUS_LABEL[statusKey] || task.status}
              </span>
              {/* Project */}
              {task.project_name && (
                <span className="text-[10px] font-medium px-1.5 py-px rounded-full accent-tint-15 text-accent">
                  {projectName(task.project_name)}
                </span>
              )}
              {/* Worktree */}
              {task.use_worktree !== false && (
                <span className="text-[10px] font-medium px-1.5 py-px rounded-full bg-purple-500/15 text-purple-500 dark:text-purple-400 inline-flex items-center gap-0.5">
                  <svg className="w-3 h-3" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M6 3v12M18 9a3 3 0 100-6 3 3 0 000 6zm0 0v3a3 3 0 01-3 3H9m-3 0a3 3 0 100 6 3 3 0 000-6z" />
                  </svg>
                  {task.worktree_name || "Worktree"}
                </span>
              )}
              {/* Auto */}
              {task.skip_permissions && (
                <span className="text-[10px] font-medium px-1.5 py-px rounded-full tag-quiet bg-amber-500/15 text-amber-500 dark:text-amber-400">
                  Auto
                </span>
              )}
              {/* Model */}
              {task.model && (
                <span className="text-[10px] font-medium px-1.5 py-px rounded-full bg-elevated text-dim">
                  {modelDisplayName(task.model)}
                </span>
              )}
              {/* Effort */}
              {task.effort && (
                <span className="text-[10px] font-medium px-1.5 py-px rounded-full bg-elevated text-dim">
                  {task.effort.charAt(0).toUpperCase() + task.effort.slice(1)}
                </span>
              )}
              {/* Retry */}
              {task.attempt_number > 1 && (
                <span className="text-[10px] font-semibold px-1.5 py-px rounded-full bg-orange-500/15 text-orange-500 dark:text-orange-400">
                  Redo #{task.attempt_number}
                </span>
              )}
            </div>

            {/* ── Description section ── */}
            <div className="px-5 pt-4">
              <p className="text-[11px] font-medium text-dim uppercase tracking-wider mb-2">Description</p>
              {editing === "description" ? (
                <textarea
                  autoFocus
                  value={value("description")}
                  onChange={(e) => drafts.description.setText(e.target.value)}
                  onBlur={() => save("description")}
                  rows={4}
                  className="w-full text-sm text-body bg-transparent px-0 py-0 resize-none focus:outline-none border-0 placeholder-hint"
                  placeholder="Add details"
                />
              ) : (
                <div
                  onClick={() => { if (canEdit) edit("description"); }}
                  className={canEdit ? "cursor-pointer" : ""}
                >
                  {parsed.text ? (
                    <p className="text-sm text-body leading-relaxed whitespace-pre-wrap">{parsed.text}</p>
                  ) : !parsed.files.length ? (
                    <p className="text-sm text-hint">Add details</p>
                  ) : null}
                </div>
              )}
              {/* Attachment thumbnails */}
              {editing !== "description" && parsed.files.length > 0 && (
                <div className="flex flex-wrap gap-2 mt-2">
                  {parsed.files.map((f, i) => {
                    const name = fileName(f);
                    const isImg = isImagePath(f);
                    const src = uploadUrl(name);
                    return (
                      <div
                        key={f}
                        className="flex items-center gap-1.5 px-2 py-1 rounded-lg bg-elevated text-xs max-w-[180px] cursor-pointer hover:bg-hover transition-colors"
                        onClick={(e) => { e.stopPropagation(); if (isImg) setLightboxIndex(i); }}
                      >
                        {isImg ? (
                          <img src={src} alt="" className="w-8 h-8 rounded object-cover shrink-0" />
                        ) : (
                          <svg className="w-4 h-4 text-dim shrink-0" fill="none" stroke="currentColor" strokeWidth={1.5} viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m2.25 0H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z" />
                          </svg>
                        )}
                        <span className="truncate flex-1 min-w-0 text-dim">{name}</span>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* ── Attempts section ── */}
            {task.attempt_agents?.length > 0 && (() => {
              const total = task.attempt_agents.length;
              const sel = selectedPill ?? total - 1;
              const showSummary = sel < total - 1 && sel === total - 2 && task.agent_summary;
              const showUserFeedback = sel < total - 1 && sel === total - 2 && task.retry_context;

              return (
                <div className="px-5 pt-4">
                  <p className="text-[11px] font-medium text-dim uppercase tracking-wider mb-2">Tries</p>
                  <div className="flex items-center gap-1.5 flex-wrap">
                    {task.attempt_agents.map((a, i) => (
                      <button
                        key={a.agent_id}
                        type="button"
                        onClick={() => setSelectedPill(i)}
                        className={`px-2.5 py-1 rounded-full text-[11px] font-medium transition-colors ${
                          i === sel
                            ? "bg-accent text-accent-ink"
                            : "bg-input text-dim hover:text-body"
                        }`}
                      >
                        #{i + 1}
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => { close(); navigate(`/agents/${task.attempt_agents[sel].agent_id}`, { state: forwardState(location) }); }}
                      className="ml-auto text-[11px] font-medium text-accent hover:opacity-80 transition-colors"
                    >
                      Open chat &rarr;
                    </button>
                  </div>

                  {showSummary && (
                    <div className="mt-3">
                      <p className="text-[11px] font-medium text-dim mb-1">Summary</p>
                      {task.agent_summary === ":::generating:::" ? (
                        <p className="text-xs text-faint italic">Writing a summary…</p>
                      ) : (
                        <p className="text-xs text-body leading-relaxed whitespace-pre-wrap">{task.agent_summary}</p>
                      )}
                    </div>
                  )}

                  {showUserFeedback && (
                    <div className="mt-3">
                      <p className="text-[11px] font-medium text-dim mb-1">Your feedback</p>
                      <p className="text-xs text-body leading-relaxed whitespace-pre-wrap">{task.retry_context}</p>
                    </div>
                  )}
                </div>
              );
            })()}

            {/* ── Note — personal memo, not sent to model ── */}
            <div className="px-5 pt-4">
              <p className="text-[11px] font-medium text-dim uppercase tracking-wider mb-2">Note</p>
              {editing === "note" || !task.note ? (
                <textarea
                  autoFocus={editing === "note"}
                  value={value("note")}
                  onChange={(e) => drafts.note.setText(e.target.value)}
                  onFocus={() => setEditing("note")}
                  onBlur={() => save("note")}
                  onKeyDown={(e) => { if (e.key === "Escape") leave("note"); }}
                  rows={2}
                  className="w-full text-sm text-body bg-transparent px-0 py-0 resize-none focus:outline-none border-0 placeholder-hint"
                  placeholder="Write something down…"
                />
              ) : (
                <div
                  onClick={() => edit("note")}
                  className="cursor-pointer"
                >
                  <div className="text-sm text-body leading-relaxed prose-sm">{renderMarkdown(task.note, task.project_name)}</div>
                </div>
              )}
            </div>

            {/* ── Actions ── */}
            {task.status === "executing" && onAction && (
              <div className="px-5 pt-4 flex gap-2">
                <button
                  type="button"
                  onClick={() => onAction("complete")}
                  className="flex-1 px-3 py-2 rounded-lg text-xs font-semibold bg-green-600 text-white hover:bg-green-500 transition-colors"
                >
                  Done
                </button>
                <button
                  type="button"
                  onClick={() => onAction("incomplete")}
                  className="flex-1 px-3 py-2 rounded-lg text-xs font-semibold bg-transparent border border-edge text-dim hover:text-body hover:border-ring-hover transition-colors"
                >
                  Redo
                </button>
              </div>
            )}

            {/* Bottom spacing */}
            <div className="h-5" />

            {/* Image lightbox */}
            {lightboxIndex != null && (() => {
              const imageFiles = parsed.files.filter(isImagePath);
              const media = imageFiles.map((f) => ({
                type: "image",
                src: uploadUrl(fileName(f)),
                filename: fileName(f),
              }));
              // Map clicked index in parsed.files to index in imageFiles
              const imgIdx = imageFiles.indexOf(parsed.files[lightboxIndex]);
              return media.length > 0 ? (
                <ImageLightbox
                  media={media}
                  initialIndex={imgIdx >= 0 ? imgIdx : 0}
                  onClose={() => setLightboxIndex(null)}
                />
              ) : null;
            })()}
          </>
        ) : error && error.status !== 404 ? (
          <div className="px-5 pb-5"><LoadError what="this task" error={error} onRetry={load} /></div>
        ) : (
          <div className="px-5 pb-5 text-center text-dim text-sm">Task not found</div>
        )}
      </div>
    </div>
  );
}
