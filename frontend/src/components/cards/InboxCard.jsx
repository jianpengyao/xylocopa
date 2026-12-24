import { memo, useState, useRef, useEffect, useLayoutEffect, useCallback, useMemo } from "react";
import { Bell, Hourglass } from "lucide-react";
import { modelDisplayName, MODEL_OPTIONS, worktreeLoss } from "../../lib/constants";
import { relativeTime, splitAttachments } from "../../lib/formatters";
import { updateTaskV2, uploadFile, cancelTask, dispatchTask, regenerateTaskSummary } from "../../lib/api";
import useVoiceRecorder from "../../hooks/useVoiceRecorder";
import useEditDraft from "../../hooks/useEditDraft";
import useLongPress from "../../hooks/useLongPress";
import useProjects from "../../hooks/useProjects";
import { useProjectName } from "../../contexts/FoldersContext";
import { useToast } from "../../contexts/ToastContext";
import CardShell, { cardPadding, isCollapseZone } from "./CardShell";
import TagPicker from "./TagPicker";
import ImageLightbox from "../ImageLightbox";
import LoadError from "../LoadError";
import SendLaterPicker from "../SendLaterPicker";
import WorktreePill from "../WorktreePill";
import { uploadUrl } from "../../lib/urls";
import { sayWhy } from "../../lib/sayWhy";

const MODEL_PICKER = MODEL_OPTIONS.map(m => ({ value: m.value, label: m.version, group: m.family }));
const EFFORT_PICKER = [
  { value: "low", label: "Low" },
  { value: "medium", label: "Medium" },
  { value: "high", label: "High" },
  { value: "xhigh", label: "XHigh" },
  { value: "max", label: "Max" },
  { value: "ultracode", label: "Ultracode" },
];
const WT_PICKER = [
  { value: true, label: "On" },
  { value: false, label: "Off" },
];
const AUTO_PICKER = [
  { value: true, label: "On" },
  { value: false, label: "Off" },
];

function fileName(path) {
  return path.split("/").pop() || path;
}

function isImagePath(path) {
  return /\.(png|jpe?g|gif|webp|svg|bmp|ico)$/i.test(path);
}

/** Place the caret inside `el` at the document point (x, y). Falls back to end-of-content. */
function placeCaretAtPoint(el, x, y) {
  const sel = window.getSelection();
  if (!sel) return;
  let range = null;
  if (x != null && y != null) {
    if (document.caretPositionFromPoint) {
      const pos = document.caretPositionFromPoint(x, y);
      if (pos && el.contains(pos.offsetNode)) {
        range = document.createRange();
        range.setStart(pos.offsetNode, pos.offset);
        range.collapse(true);
      }
    } else if (document.caretRangeFromPoint) {
      const r = document.caretRangeFromPoint(x, y);
      if (r && el.contains(r.startContainer)) range = r;
    }
  }
  if (!range) {
    range = document.createRange();
    range.selectNodeContents(el);
    range.collapse(false);
  }
  sel.removeAllRanges();
  sel.addRange(range);
}

export default memo(function InboxCard({ task, selecting, selected, onToggle, onEnterSelect, expanded, onExpand, onRefresh, dragHandleProps }) {
  const projColor = "accent-tint-15 text-accent";
  const isExpanded = expanded && !selecting;
  const { projects, error: projectsError, retry: retryProjects } = useProjects();
  const projectName = useProjectName();
  const toast = useToast();
  const projectPicker = useMemo(() => [
    { value: "", label: "None" },
    ...projects.map(p => ({ value: p.name, label: p.display_name || p.name })),
  ], [projects]);

  const savedDesc = task.description || "";
  const parsed = useMemo(() => splitAttachments(savedDesc), [savedDesc]);
  // The attached files, with those that were just saved and that the list doesn't have yet
  const filesRef = useRef(parsed.files);
  useLayoutEffect(() => { filesRef.current = parsed.files; }, [parsed]);

  // The worktree name as typed, until the task has it
  const [worktreeName, setWorktreeName] = useState(null);
  useEffect(() => { setWorktreeName(null); }, [task.worktree_name]);

  const [dispatching, setDispatching] = useState(false);
  const [previewIndex, setPreviewIndex] = useState(null);

  // After tap-to-expand, the browser dispatches a synthesized mousedown/click
  // at the original tap coordinate — which now lands on the freshly-rendered
  // contentEditable title/description. On mobile that focuses the field and
  // pops the soft keyboard, even though the user only meant to expand. This
  // ref is armed when handleClick triggers a collapsed→expanded transition,
  // and the title/desc editors ignore the trailing events: the mousedown
  // (preventDefault) and then the click (no caret), which also disarms it. So
  // editing requires a second deliberate tap.
  const justExpandedRef = useRef(false);
  const justExpandedTimerRef = useRef(null);
  const armExpandFocusGuard = useCallback(() => {
    justExpandedRef.current = true;
    clearTimeout(justExpandedTimerRef.current);
    justExpandedTimerRef.current = setTimeout(() => {
      justExpandedRef.current = false;
    }, 700);
  }, []);
  const disarmExpandFocusGuard = useCallback(() => {
    justExpandedRef.current = false;
    clearTimeout(justExpandedTimerRef.current);
  }, []);
  useEffect(() => () => clearTimeout(justExpandedTimerRef.current), []);

  /** Say why something was not saved. */
  const orSay = useCallback((saving) => saving.catch((err) => toast.error(`Save failed: ${err.message}`)), [toast]);

  // --- inline title editing ---
  // Title uses a contentEditable state-toggle to avoid iOS Safari's
  // word-snap two-step caret placement. The first click stashes the click
  // coordinates in a ref and flips `titleEditing` to true. A
  // useLayoutEffect (which runs synchronously after the React commit but
  // *before* the browser paints — the same primitive use-editable relies
  // on) then focuses the element and places the caret. No paint happens
  // between contentEditable becoming true and the caret landing, so iOS
  // never has a frame to render a default-position or word-snap caret.
  const titleRef = useRef(null);
  const [titleEditing, setTitleEditing] = useState(false);
  const titleCaretRef = useRef(null);

  const handleCardEmptyClick = (e) => {
    if (!isExpanded) return;
    if (!isCollapseZone(e, e.currentTarget)) return;
    onExpand?.(task.id);
  };

  // The title as typed, until the server has it
  const titleDraft = useEditDraft(`inbox-title:${task.id}`, task.title, { plainText: true });
  const titleText = titleDraft.outdated ? task.title : titleDraft.text ?? task.title;
  const titleDraftRef = useRef(null);
  titleDraftRef.current = titleDraft;

  const saveTitle = useCallback(async () => {
    setTitleEditing(false);
    const draft = titleDraftRef.current;
    const text = draft.settle();
    if (text === null) return;
    if (!text) { draft.drop(); return; }
    draft.sending(text);
    await updateTaskV2(task.id, { title: text });
    draft.markSaved(text);
    onRefresh?.();
  }, [task.id, onRefresh]);

  // --- inline description editing ---
  // Same state-toggle + useLayoutEffect pattern as the title. Content is
  // set imperatively (innerText) so React doesn't fight the user's typing.
  const editRef = useRef(null);
  const [descEditing, setDescEditing] = useState(false);
  const descCaretRef = useRef(null);
  const fileInputRef = useRef(null);
  const filePickerOpenRef = useRef(false);

  // Draft-based description persistence (same pattern as chat input)
  const draft = useEditDraft(`inbox-desc:${task.id}`, parsed.text);
  const { outdated } = draft;
  const saveTimerRef = useRef(null);

  // Effective description text: draft overrides server state, unless that is newer
  const descText = outdated ? parsed.text : draft.text ?? parsed.text;
  const descRef = useRef(null);
  descRef.current = { draft, descText };

  /** Save text + attached files as the description */
  const saveDesc = useCallback(async (text, files = filesRef.current) => {
    filesRef.current = files;
    const parts = [text.trim(), ...files.map((f) => `[Attached file: ${f}]`)];
    // A file goes along with a newer text from elsewhere: that one isn't the user's.
    const own = text === descRef.current.draft.text;
    if (own) descRef.current.draft.sending(text);
    await updateTaskV2(task.id, { description: parts.filter(Boolean).join("\n") || null });
    if (own) descRef.current.draft.markSaved(text);
    onRefresh?.();
  }, [task.id, onRefresh]);

  // Flush pending description to server immediately
  const flushServerSave = useCallback(async () => {
    clearTimeout(saveTimerRef.current);
    const text = descRef.current.draft.settle();
    if (text !== null) await saveDesc(text);
  }, [saveDesc]);

  // Debounced server save (800ms after last keystroke)
  const debouncedServerSave = useCallback(() => {
    clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      if (!descRef.current.draft.outdated) flushServerSave();
    }, 800);
  }, [flushServerSave]);

  // Cleanup debounce timer on unmount
  useEffect(() => () => clearTimeout(saveTimerRef.current), []);

  // Collapse: exit edit mode
  useEffect(() => {
    if (isExpanded) return;
    setTitleEditing(false);
    setDescEditing(false);
  }, [isExpanded]);

  useEffect(() => {
    if (isExpanded && !titleEditing && titleDraft.outdated) titleDraftRef.current.settle();
  }, [isExpanded, titleEditing, titleDraft.outdated]);

  // Not typing (any more): flush what the server doesn't have. If somebody else
  // changed the description meanwhile, ask as soon as the card is open.
  useEffect(() => {
    if (descEditing) return;
    if (!outdated) flushServerSave();
    else if (isExpanded) descRef.current.draft.settle();
  }, [isExpanded, descEditing, outdated, flushServerSave]);

  // Show the draft or the server state, but never change it under the user's hands
  useLayoutEffect(() => {
    if (isExpanded && !titleEditing) titleRef.current.innerText = titleText;
  }, [isExpanded, titleEditing, titleText]);

  useLayoutEffect(() => {
    if (isExpanded && !descEditing) editRef.current.innerText = descText;
  }, [isExpanded, descEditing, descText]);

  // Sync caret placement on the very same paint frame that flips
  // contentEditable=true. Runs after React commits the DOM (so the
  // attribute is live and focus() can take) but *before* the browser
  // paints (so iOS never gets a chance to render a default-position
  // caret in between). This is the same trick `use-editable` uses.
  useLayoutEffect(() => {
    if (!titleEditing) return;
    const coords = titleCaretRef.current;
    if (!coords) return;
    titleCaretRef.current = null;
    const el = titleRef.current;
    if (!el) return;
    el.focus();
    placeCaretAtPoint(el, coords.x, coords.y);
  }, [titleEditing]);

  useLayoutEffect(() => {
    if (!descEditing) return;
    const coords = descCaretRef.current;
    if (!coords) return;
    descCaretRef.current = null;
    const el = editRef.current;
    if (!el) return;
    if (!el.innerText) el.innerText = descText;
    el.focus();
    placeCaretAtPoint(el, coords.x, coords.y);
    // descText is intentionally read from closure (only a fallback when
    // the existing useLayoutEffect above hasn't populated innerText yet).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [descEditing]);

  useEffect(() => {
    if (!isExpanded) return;
    const titleEl = titleRef.current;
    const descEl = editRef.current;
    const handleTitleInput = () => titleDraftRef.current.setText(titleEl?.innerText?.trim() || "");
    const handleDescInput = () => {
      descRef.current.draft.setText(descEl?.innerText?.trim() || "");
      debouncedServerSave();
    };
    titleEl?.addEventListener("input", handleTitleInput);
    descEl?.addEventListener("input", handleDescInput);
    return () => {
      titleEl?.removeEventListener("input", handleTitleInput);
      descEl?.removeEventListener("input", handleDescInput);
    };
  }, [isExpanded, debouncedServerSave]);

  // Clear filePickerOpen flag when the file picker is cancelled (no file selected)
  useEffect(() => {
    const el = fileInputRef.current;
    if (!el) return;
    const onCancel = () => { filePickerOpenRef.current = false; };
    el.addEventListener("cancel", onCancel);
    return () => el.removeEventListener("cancel", onCancel);
  }, []);

  const handleDescClick = (e) => {
    e.stopPropagation();
    if (justExpandedRef.current) {
      // Trailing click after tap-to-expand — consume without focusing.
      disarmExpandFocusGuard();
      return;
    }
    // Preserve native text selection: drag, dblclick word, triple-click line.
    // Otherwise placeCaretAtPoint below collapses it on every click.
    const sel = window.getSelection();
    if (e.detail > 1 || (sel && !sel.isCollapsed)) return;
    const { clientX, clientY } = e;
    if (!descEditing) {
      // First edit-tap: stash coords + flip state. The useLayoutEffect
      // does the actual focus+placeCaret synchronously between commit
      // and paint (see comment near the effect).
      descCaretRef.current = { x: clientX, y: clientY };
      setDescEditing(true);
    } else if (editRef.current) {
      // Already editing — synchronously override iOS word-snap.
      placeCaretAtPoint(editRef.current, clientX, clientY);
    }
  };

  const handleDescMouseDown = (e) => {
    // Block native focus from the trailing synthesized mousedown that
    // follows tap-to-expand.
    if (justExpandedRef.current) e.preventDefault();
  };

  // --- voice recording ---
  const appendToDesc = useCallback((text) => {
    const { draft, descText } = descRef.current;
    const updated = [draft.text ?? descText, text].filter(Boolean).join("\n");
    if (editRef.current) editRef.current.innerText = updated;
    draft.setText(updated);
    if (!draft.outdated) saveDesc(updated);
  }, [saveDesc]);

  const voice = useVoiceRecorder({
    onTranscript: appendToDesc,
    onError: (msg) => toast.error(msg),
    persistKey: `voice:inbox:${task.id}`,
  });

  // Collapsing the card hides the mic button — without this, an in-flight
  // recording would keep going invisibly until the 5-min timeout. Stop on
  // collapse so the user has UI affordance for what's running. Pipeline
  // still runs in the background; transcript appends via recovery on next
  // expand (or wherever onTranscript routes).
  useEffect(() => {
    if (!isExpanded && voice.recording) voice.stopRecording();
  }, [isExpanded, voice]);

  // --- file upload ---
  const [uploads, setUploads] = useState(0);
  const addFiles = useCallback(async (fileList) => {
    const uploadedPaths = [];
    setUploads((n) => n + 1);
    for (const file of fileList) {
      try {
        const result = await uploadFile(file, task.project_name || null);
        uploadedPaths.push(result.path);
      } catch (err) {
        toast.error(`Upload failed: ${err.message}`);
      }
    }
    if (uploadedPaths.length > 0) await orSay(saveDesc(descRef.current.descText, [...filesRef.current, ...uploadedPaths]));
    setUploads((n) => n - 1);
  }, [task.project_name, saveDesc, toast, orSay]);

  const handleFileSelect = async (e) => {
    e.stopPropagation();
    filePickerOpenRef.current = false;
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    await addFiles(files);
  };

  const handlePaste = (e) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    const files = [];
    for (const item of items) { if (item.kind === "file") { const f = item.getAsFile(); if (f) files.push(f); } }
    if (files.length > 0) {
      e.preventDefault();
      addFiles(files);
    }
  };

  const removeFile = useCallback(async (filePath) => {
    await orSay(saveDesc(descRef.current.descText, filesRef.current.filter(f => f !== filePath)));
  }, [saveDesc, orSay]);

  // --- notify_at ---
  const [showRemindPicker, setShowRemindPicker] = useState(false);

  const handleRemindSelect = async (iso) => {
    setShowRemindPicker(false);
    await change("notify_at", iso);
  };
  const handleRemindClear = async () => {
    setShowRemindPicker(false);
    await change("notify_at", null);
  };

  // --- deferred_to ---
  const [showDeferPicker, setShowDeferPicker] = useState(false);

  const handleDeferSelect = async (iso) => {
    setShowDeferPicker(false);
    await change("deferred_to", iso);
  };
  const handleDeferClear = async () => {
    setShowDeferPicker(false);
    await change("deferred_to", null);
  };

  // --- dispatch (launch agent) ---
  const handleDispatch = async (e) => {
    e.stopPropagation();
    setDispatching(true);
    try {
      // Flush any pending edits to server before dispatch
      await saveTitle();
      await flushServerSave();
      await saveWorktreeName();
      await dispatchTask(task.id);
      onRefresh?.();
    } catch (err) {
      toast.error(sayWhy("Couldn't start", err));
      setDispatching(false);
    }
  };

  // --- card actions ---
  const handleClick = () => {
    if (filePickerOpenRef.current) return;
    if (selecting) {
      onToggle?.(task.id);
      return;
    }
    if (!isExpanded) armExpandFocusGuard();
    onExpand?.(task.id);
  };

  // Long-press → enter multi-select mode (only when not already selecting,
  // and only when the press starts on a non-interactive area). Tap on inner
  // interactive elements should not trigger the parent's click logic either.
  const isInteractiveTarget = (e) =>
    !!e?.target?.closest?.("button, input, textarea, [contenteditable='true'], [data-no-longpress]");
  const longPressHandlers = useLongPress((e) => {
    if (selecting) return;
    if (isInteractiveTarget(e)) return;
    if (navigator.vibrate) navigator.vibrate(15);
    onEnterSelect?.(task.id);
  }, (e) => {
    if (isInteractiveTarget(e)) return;
    handleClick();
  });

  const update = async (field, value) => {
    await updateTaskV2(task.id, { [field]: value });
    onRefresh?.();
  };
  const change = (field, value) => orSay(update(field, value));
  const saveWorktreeName = async () => {
    if (worktreeName !== null && worktreeName !== (task.worktree_name || "")) await update("worktree_name", worktreeName);
  };

  // collapsed preview: draft text if editing, otherwise server text
  const preview = descText || null;

  return (
    // Hidden, not removed, while the task starts: its text is set and read directly in the page.
    <div className="relative" data-popup-bounds hidden={dispatching}>
      <CardShell taskId={task.id} expanded={expanded} selecting={selecting} selected={selected}>
        <div
          className={`flex items-start gap-3 px-5 cursor-pointer transition-[padding] duration-400 ease-[cubic-bezier(0.22,1.15,0.36,1)] ${
            expanded && !selecting ? "pt-5 pb-3" : cardPadding(expanded, selecting)
          }`}
          {...(isExpanded ? { onClick: handleCardEmptyClick } : longPressHandlers)}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => { if (e.key === "Enter") handleClick(); }}
          style={{ WebkitTapHighlightColor: "transparent" }}
        >
          {dragHandleProps && (
            <button
              type="button"
              {...dragHandleProps.listeners}
              {...dragHandleProps.attributes}
              aria-label="Move"
              data-collapse-zone
              className="touch-none p-1 -ml-2 mr-0 rounded text-ghost hover:text-faint transition-colors cursor-grab active:cursor-grabbing self-center"
            >
              <svg className="w-3.5 h-3.5" viewBox="0 0 16 16" fill="currentColor">
                <rect x="3" y="4" width="10" height="1.5" rx="0.75" />
                <rect x="3" y="8" width="10" height="1.5" rx="0.75" />
                <rect x="3" y="12" width="10" height="1.5" rx="0.75" />
              </svg>
            </button>
          )}
          <div className={`flex-1 min-w-0 ${isExpanded ? "flex flex-col" : ""}`}>
            {/* Title + time — pinned to top.
                Outer flex row collapses card on click. Title is inline-block
                inside a flex-1 wrapper so the editable element only spans the
                actual text — clicks on the surrounding empty space bubble up
                to the row's onClick. Native browser cursor placement handles
                clicks on the text (between letters works as expected). */}
            <div className="flex items-start justify-between gap-3 shrink-0">
              {isExpanded ? (
                <div className="flex-1 min-w-0">
                  <div
                    ref={titleRef}
                    contentEditable={titleEditing}
                    suppressContentEditableWarning
                    onMouseDown={(e) => {
                      // Block native focus from the trailing synthesized
                      // mousedown that follows tap-to-expand.
                      if (justExpandedRef.current) e.preventDefault();
                    }}
                    onClick={(e) => {
                      e.stopPropagation();
                      if (justExpandedRef.current) {
                        // Trailing click after tap-to-expand — consume it
                        // without placing the caret (which would re-focus).
                        disarmExpandFocusGuard();
                        return;
                      }
                      // Preserve native text selection: drag, dblclick word,
                      // triple-click line. Otherwise placeCaretAtPoint below
                      // collapses it on every click.
                      const sel = window.getSelection();
                      if (e.detail > 1 || (sel && !sel.isCollapsed)) return;
                      const { clientX, clientY } = e;
                      if (!titleEditing) {
                        // First edit-tap: stash coords + flip state. The
                        // useLayoutEffect handles the actual focus +
                        // placeCaret synchronously between React's commit
                        // and the browser's next paint, so iOS never has a
                        // chance to draw a default-position caret.
                        titleCaretRef.current = { x: clientX, y: clientY };
                        setTitleEditing(true);
                      } else if (titleRef.current) {
                        placeCaretAtPoint(titleRef.current, clientX, clientY);
                      }
                    }}
                    onBlur={() => orSay(saveTitle())}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        e.stopPropagation();
                        titleRef.current?.blur();
                      }
                    }}
                    className="inline-block max-w-full text-base font-semibold leading-snug whitespace-pre-wrap outline-none text-heading cursor-text"
                  />
                </div>
              ) : (
                <p className="text-base font-medium leading-snug text-heading truncate">
                  {task.title}
                </p>
              )}
              <span data-collapse-zone className="text-[11px] text-faint shrink-0 mt-0.5">
                {relativeTime(task.created_at)}
              </span>
            </div>

            {/* Description — contentEditable toggles on first click via
                `descEditing` state so iOS Safari skips its word-snap caret
                placement on touchend (see title block above). Content is
                set imperatively (innerText) to avoid React reconciling
                user-typed text. Placeholder is a sibling overlay so the
                editable's hit-area maps cleanly to its own bounds. */}
            {isExpanded ? (
              <div className="mt-1.5 relative">
                <div
                  ref={editRef}
                  contentEditable={descEditing}
                  suppressContentEditableWarning
                  onMouseDown={handleDescMouseDown}
                  onClick={handleDescClick}
                  onBlur={() => setDescEditing(false)}
                  onPaste={handlePaste}
                  onKeyDown={(e) => { if (e.key === "Enter") e.stopPropagation(); }}
                  className="text-sm leading-relaxed outline-none whitespace-pre-wrap min-h-[60px] cursor-text text-body"
                />
                {!descText && (
                  <span className="pointer-events-none absolute top-0 left-0 text-sm leading-relaxed text-faint">
                    Tap to add details
                  </span>
                )}
                {voice.refining && (
                  <div className="px-1 pb-1 text-sm text-accent italic animate-pulse">
                    Refining…
                  </div>
                )}
              </div>
            ) : (
              <>
                {preview && (
                  <p className="text-sm text-dim leading-relaxed mt-1 line-clamp-2">
                    {preview.slice(0, 200)}
                  </p>
                )}
                <div className="flex flex-wrap items-center gap-1 mt-1.5">
                  {task.attempt_number > 1 && (
                    <span className="text-[10px] font-semibold px-1.5 py-px rounded-full bg-orange-500/15 text-orange-500 dark:text-orange-400">
                      Redo #{task.attempt_number}
                    </span>
                  )}
                  <span className={`text-[10px] font-medium rounded-full px-1.5 py-px ${projColor}`}>
                    {projectName(task.project_name) || "Pick a project"}
                  </span>
                  {task.use_worktree !== false && (
                    <WorktreePill name={task.worktree_name} />
                  )}
                  {task.skip_permissions && (
                    <span className="text-[10px] font-medium px-1.5 py-px rounded-full tag-quiet bg-amber-500/15 text-amber-500 dark:text-amber-400">
                      Auto
                    </span>
                  )}
                  {task.model && (
                    <span className="text-[10px] font-medium px-1.5 py-px rounded-full bg-elevated text-dim">
                      {modelDisplayName(task.model)}
                    </span>
                  )}
                  {task.effort && (
                    <span className="text-[10px] font-medium px-1.5 py-px rounded-full bg-elevated text-dim">
                      {task.effort.charAt(0).toUpperCase() + task.effort.slice(1)}
                    </span>
                  )}
                  {task.notify_at && (
                    <span className="text-[10px] text-amber-500 dark:text-amber-400 flex items-center gap-0.5">
                      <Bell className="w-2.5 h-2.5" strokeWidth={2} />
                      {relativeTime(task.notify_at)}
                    </span>
                  )}
                  {task.deferred_to && (
                    <span className="text-[10px] text-indigo-400 flex items-center gap-0.5">
                      <Hourglass className="w-2.5 h-2.5" strokeWidth={2} />
                      {relativeTime(task.deferred_to)}
                    </span>
                  )}
                </div>
              </>
            )}

            {/* Why the queue could not start it */}
            {task.error_message && (
              <p className="shrink-0 mt-1.5 text-xs text-red-400/80 leading-relaxed">{task.error_message}</p>
            )}

            {/* Bottom area — pinned to bottom */}
            {isExpanded ? (
              <div className="shrink-0 mt-1.5 space-y-3">
                {/* Agent summary from previous attempt */}
                {task.attempt_number > 1 && (
                  <div className="rounded-lg bg-surface border border-edge/30 px-3 py-2">
                    <div className="flex items-center justify-between mb-0.5">
                      <p className="text-[10px] font-semibold text-dim">
                        What the last agent did
                      </p>
                      {task.agent_summary && task.agent_summary !== ":::generating:::" && (
                        <button
                          className="text-[10px] text-faint px-1 hover:text-accent"
                          onClick={(e) => { e.stopPropagation(); regenerateTaskSummary(task.id); }}
                        >refresh</button>
                      )}
                    </div>
                    {task.agent_summary === ":::generating:::" ? (
                      <p className="text-xs text-dim italic">Writing a summary…</p>
                    ) : task.agent_summary ? (
                      <p className="text-xs text-dim whitespace-pre-wrap">{task.agent_summary}</p>
                    ) : (
                      <button
                        className="text-xs text-accent hover:opacity-80"
                        onClick={(e) => { e.stopPropagation(); regenerateTaskSummary(task.id); }}
                      >Write a summary</button>
                    )}
                  </div>
                )}
                {/* User feedback from previous attempt */}
                {task.attempt_number > 1 && task.retry_context && (
                  <div className="rounded-lg bg-orange-500/10 border border-orange-500/20 px-3 py-2">
                    <p className="text-[10px] font-semibold text-orange-500 dark:text-orange-400 mb-0.5">
                      Your notes
                    </p>
                    <p className="text-xs text-dim whitespace-pre-wrap">{task.retry_context.replace(/^User feedback:\s*/i, "")}</p>
                  </div>
                )}
                {/* Attachment chips */}
                {parsed.files.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {parsed.files.map((f, i) => (
                      <div key={f} className="flex items-center gap-1 px-2 py-1 rounded-lg bg-elevated text-xs max-w-[160px] cursor-pointer"
                        onClick={(e) => { e.stopPropagation(); setPreviewIndex(i); }}>
                        {isImagePath(f) ? (
                          <img src={uploadUrl(fileName(f))} alt="" className="w-6 h-6 rounded object-cover shrink-0" />
                        ) : (
                          <svg className="w-3.5 h-3.5 text-dim shrink-0" fill="none" stroke="currentColor" strokeWidth={1.5} viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m2.25 0H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z" />
                          </svg>
                        )}
                        <span className="truncate flex-1 min-w-0 text-dim">{fileName(f)}</span>
                        <button type="button" onClick={(e) => { e.stopPropagation(); removeFile(f); }} aria-label={`Remove ${fileName(f)}`}
                          className="shrink-0 text-faint hover:text-heading">
                          <svg className="w-3 h-3" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
                          </svg>
                        </button>
                      </div>
                    ))}
                  </div>
                )}

                {/* Tags row: Project → WT → Auto → Priority → Model → Effort → notify(last) */}
                <div className="flex flex-wrap items-center gap-1.5">
                  {task.attempt_number > 1 && (
                    <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-orange-500/15 text-orange-500 dark:text-orange-400">
                      Redo #{task.attempt_number}
                    </span>
                  )}
                  <TagPicker options={projectPicker} value={task.project_name || ""} onSelect={(v) => change("project_name", v)}
                    extra={projectsError && <LoadError what="the projects" error={projectsError} onRetry={retryProjects} />}
                    className={`text-[11px] font-medium rounded-full px-2 py-0.5 cursor-pointer active:scale-90 transition-transform ${projColor}`}>
                    {projectName(task.project_name) || "Pick a project"}
                  </TagPicker>
                  <TagPicker options={WT_PICKER} value={task.use_worktree !== false} onSelect={(v) => change("use_worktree", v)}
                    keepOpenOnSelect={(v) => v === true}
                    className={`text-[11px] font-medium px-1.5 py-0.5 rounded-full cursor-pointer active:scale-90 transition-all ${
                      task.use_worktree !== false ? "bg-purple-500/15 text-purple-500 dark:text-purple-400" : "bg-elevated text-faint"
                    }`}
                    extra={task.use_worktree !== false ? (
                      <input
                        type="text"
                        placeholder="name (empty = random)"
                        value={worktreeName ?? (task.worktree_name || "")}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) => { e.stopPropagation(); setWorktreeName(e.target.value); }}
                        onBlur={() => orSay(saveWorktreeName())}
                        onKeyDown={(e) => { if (e.key === "Enter") { e.stopPropagation(); e.target.blur(); } }}
                        className="w-full mt-1 px-2 py-1.5 rounded-lg text-xs bg-elevated text-heading placeholder-hint outline-none border border-edge/30 focus:border-accent transition-colors"
                      />
                    ) : null}>
                    <span className="flex items-center gap-0.5">
                      <svg className="w-3 h-3" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" d="M6 3v12M18 9a3 3 0 100-6 3 3 0 000 6zm0 0v3a3 3 0 01-3 3H9m-3 0a3 3 0 100 6 3 3 0 000-6z" />
                      </svg>
                      {task.worktree_name || "Worktree"}
                    </span>
                  </TagPicker>
                  <TagPicker options={AUTO_PICKER} value={!!task.skip_permissions} onSelect={(v) => change("skip_permissions", v)}
                    className={`text-[11px] font-medium px-1.5 py-0.5 rounded-full cursor-pointer active:scale-90 transition-all ${
                      task.skip_permissions ? "tag-quiet bg-amber-500/15 text-amber-500 dark:text-amber-400" : "bg-elevated text-faint"
                    }`}>
                    Auto
                  </TagPicker>
                  {task.model && (
                    <TagPicker options={MODEL_PICKER} value={task.model} onSelect={(v) => change("model", v)}
                      className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-elevated text-dim cursor-pointer active:scale-90 transition-transform">
                      {modelDisplayName(task.model)}
                    </TagPicker>
                  )}
                  {task.effort && (
                    <TagPicker options={EFFORT_PICKER} value={task.effort} onSelect={(v) => change("effort", v)}
                      className="text-[11px] font-medium px-1.5 py-0.5 rounded-full bg-elevated text-dim cursor-pointer active:scale-90 transition-transform">
                      {task.effort.charAt(0).toUpperCase() + task.effort.slice(1)}
                    </TagPicker>
                  )}
                  {task.notify_at && (
                    <span className="text-[11px] text-amber-500 dark:text-amber-400 flex items-center gap-0.5">
                      <Bell className="w-3 h-3" strokeWidth={2} />
                      {relativeTime(task.notify_at)}
                    </span>
                  )}
                  {task.deferred_to && (
                    <span className="text-[11px] text-indigo-400 flex items-center gap-0.5">
                      <Hourglass className="w-3 h-3" strokeWidth={2} />
                      {relativeTime(task.deferred_to)}
                    </span>
                  )}
                </div>

                {/* Action toolbar */}
                <div className="flex items-center gap-2">
                  <input ref={fileInputRef} type="file" multiple className="hidden" onClick={(e) => e.stopPropagation()} onChange={handleFileSelect} />
                  <button type="button" onClick={(e) => { e.stopPropagation(); filePickerOpenRef.current = true; fileInputRef.current?.click(); }}
                    className="w-8 h-8 rounded-full bg-elevated flex items-center justify-center text-dim hover:text-heading active:scale-90 transition-all"
                    title="Attach file">
                    <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M12 4v16m8-8H4" />
                    </svg>
                  </button>
                  <button type="button" onClick={async (e) => {
                      e.stopPropagation();
                      if (!confirm("Delete this task?" + worktreeLoss(task))) return;
                      await orSay(cancelTask(task.id));
                      onRefresh?.();
                    }}
                    className="w-8 h-8 rounded-full bg-elevated flex items-center justify-center text-dim hover:text-red-500 active:scale-90 transition-all"
                    title="Delete task">
                    <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0" />
                    </svg>
                  </button>

                  <div className="flex-1" />

                  {voice.recording && voice.remainingSeconds != null && (
                    <span className="text-[9px] text-red-400 font-medium tabular-nums">
                      {Math.floor(voice.remainingSeconds / 60)}:{String(Math.floor(voice.remainingSeconds % 60)).padStart(2, "0")}
                    </span>
                  )}
                  <button type="button" onClick={(e) => { e.stopPropagation(); voice.toggleRecording(); }}
                    disabled={voice.voiceLoading}
                    className={`w-8 h-8 rounded-full flex items-center justify-center transition-all active:scale-90 ${
                      voice.recording ? "bg-red-500 text-white"
                        : voice.voiceLoading ? "bg-elevated cursor-wait"
                        : "bg-elevated text-dim hover:text-heading"
                    }`}
                    title={voice.recording ? "Stop recording" : "Voice input"}>
                    {voice.voiceLoading ? (
                      <svg className="animate-spin w-4 h-4 text-body" viewBox="0 0 24 24" fill="none">
                        <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                        <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                      </svg>
                    ) : (
                      <svg className="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z" />
                        <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
                        <line x1="12" y1="19" x2="12" y2="23" />
                        <line x1="8" y1="23" x2="16" y2="23" />
                      </svg>
                    )}
                  </button>

                  <button type="button" onClick={(e) => { e.stopPropagation(); setShowRemindPicker(v => !v); }}
                    className={`w-8 h-8 rounded-full flex items-center justify-center transition-all active:scale-90 ${
                      task.notify_at ? "bg-amber-500 text-white" : "bg-elevated text-dim hover:text-heading"
                    }`}
                    title="Remind me">
                    <Bell className="w-4 h-4" strokeWidth={2} />
                  </button>
                  {showRemindPicker && (
                    <SendLaterPicker
                      onSelect={handleRemindSelect}
                      onClose={() => setShowRemindPicker(false)}
                      onClear={task.notify_at ? handleRemindClear : undefined}
                    />
                  )}

                  <button type="button" onClick={(e) => { e.stopPropagation(); setShowDeferPicker(v => !v); }}
                    className={`w-8 h-8 rounded-full flex items-center justify-center transition-all active:scale-90 ${
                      task.deferred_to ? "bg-indigo-500 text-white" : "bg-elevated text-dim hover:text-heading"
                    }`}
                    title="Set aside">
                    <Hourglass className="w-4 h-4" strokeWidth={2} />
                  </button>
                  {showDeferPicker && (
                    <SendLaterPicker
                      title="Set aside until"
                      onSelect={handleDeferSelect}
                      onClose={() => setShowDeferPicker(false)}
                      onClear={task.deferred_to ? handleDeferClear : undefined}
                    />
                  )}

                  <button type="button" onClick={handleDispatch}
                    disabled={!task.project_name || uploads > 0 || voice.recording || voice.voiceLoading || voice.refining}
                    className={`h-8 px-3 rounded-full flex items-center justify-center shrink-0 text-xs font-medium active:scale-90 transition-all ${
                      task.project_name ? "bg-accent text-accent-ink hover:opacity-90" : "bg-elevated text-faint cursor-not-allowed"
                    }`}
                    title={task.project_name ? "Start" : "Pick a project first"}>
                    Start
                  </button>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      </CardShell>
      {previewIndex != null && parsed.files.length > 0 && (
        <ImageLightbox
          media={parsed.files.map(f => ({
            src: uploadUrl(fileName(f)),
            filename: fileName(f),
            type: isImagePath(f) ? "image" : "file",
          }))}
          initialIndex={previewIndex}
          onClose={() => setPreviewIndex(null)}
        />
      )}
    </div>
  );
});
