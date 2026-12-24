import { useState, useEffect, useCallback, useRef, useLayoutEffect } from "react";
import { Share } from "lucide-react";
import { fetchProjectTree, browseProjectFile, downloadFile as dlFile } from "../lib/api";
import { isIOSWebApp } from "../lib/fileShare";
import { useFileExists, withCacheBust } from "../lib/mediaState";
import { useVideoSrc } from "../lib/videoSrc";
import { renderMarkdown } from "../lib/formatters";
import { fileUrl } from "../lib/urls";
import { SCROLL_SAVE_DEBOUNCE } from "../lib/constants";
import LoadError from "./LoadError";
import MissingFileCard from "./MissingFileCard";

/* ---- one-time cleanup of old project-scoped filebrowser cache ---- */
const FB_MIGRATED_KEY = "filebrowser:v2-migrated";
if (!localStorage.getItem(FB_MIGRATED_KEY)) {
  const stale = [];
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    // Old format: filebrowser:PROJECT:expanded|viewing|scroll  (3 segments)
    // New format: filebrowser:PROJECT:AGENTID:expanded|...     (4 segments)
    if (k && /^filebrowser:[^:]+:(expanded|viewing|scroll)$/.test(k)) stale.push(k);
  }
  stale.forEach((k) => localStorage.removeItem(k));
  localStorage.setItem(FB_MIGRATED_KEY, "1");
}

/* ---- tiny helpers ---- */

function extFromName(name) {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
}

const VIDEO_EXTS = new Set(["mp4", "webm", "mov", "m4v", "ogv"]);
const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "ico", "avif"]);
const AUDIO_EXTS = new Set(["mp3", "wav", "ogg", "m4a", "flac", "aac", "opus"]);
const PDF_EXTS = new Set(["pdf"]);

function langFromExt(ext) {
  const map = {
    js: "javascript", jsx: "javascript", ts: "typescript", tsx: "typescript",
    py: "python", rb: "ruby", rs: "rust", go: "go", java: "java",
    c: "c", cpp: "cpp", h: "c", hpp: "cpp", cs: "csharp",
    sh: "bash", bash: "bash", zsh: "bash",
    json: "json", yaml: "yaml", yml: "yaml", toml: "toml",
    html: "html", css: "css", scss: "scss", sql: "sql",
    md: "markdown", mdx: "markdown",
  };
  return map[ext] || "";
}

const downloadFile = (project, path, filename) =>
  dlFile(fileUrl(project, path), filename);

/* ---- folder / file icons (inline SVG) ---- */

function FolderIcon({ open }) {
  return open ? (
    <svg className="w-4 h-4 icon-gold text-amber-400 shrink-0" fill="currentColor" viewBox="0 0 20 20">
      <path d="M2 6a2 2 0 012-2h5l2 2h5a2 2 0 012 2v1H2V6z" />
      <path fillRule="evenodd" d="M2 9h16l-2 7H4L2 9z" clipRule="evenodd" />
    </svg>
  ) : (
    <svg className="w-4 h-4 icon-gold text-amber-400 shrink-0" fill="currentColor" viewBox="0 0 20 20">
      <path d="M2 6a2 2 0 012-2h5l2 2h5a2 2 0 012 2v6a2 2 0 01-2 2H4a2 2 0 01-2-2V6z" />
    </svg>
  );
}

function FileIcon() {
  return (
    <svg className="w-4 h-4 text-zinc-400 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.5} viewBox="0 0 24 24">
      <path strokeLinecap="round" strokeLinejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m2.25 0H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z" />
    </svg>
  );
}

/* ---- recursive tree node ---- */

function TreeNode({ node, depth, project, onFileClick, expandedDirs, toggleDir }) {
  const isDir = node.type === "dir";
  const isOpen = expandedDirs.has(node.path);

  return (
    <>
      <div
        onClick={() => isDir ? toggleDir(node.path) : onFileClick(node)}
        className="w-full flex items-center gap-1.5 py-1.5 px-2 rounded-lg hover:bg-input transition-colors text-left cursor-pointer group"
        style={{ paddingLeft: `${depth * 16 + 8}px` }}
      >
        {isDir ? <FolderIcon open={isOpen} /> : <FileIcon />}
        <span className={`text-sm truncate ${isDir ? "font-medium text-heading" : "text-body group-hover:text-heading"}`}>
          {node.name}
        </span>
        {isDir && node.children?.length > 0 && (
          <span className="text-[10px] text-dim ml-auto shrink-0">{node.children.length}</span>
        )}
        {!isDir && (
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); downloadFile(project, node.path, node.name); }}
            title="Download"
            className="ml-auto p-0.5 rounded hover:bg-hover transition-colors text-dim hover:text-label opacity-0 group-hover:opacity-100 shrink-0"
          >
            <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5M16.5 12L12 16.5m0 0L7.5 12m4.5 4.5V3" />
            </svg>
          </button>
        )}
      </div>
      {isDir && isOpen && node.children?.map((child) => (
        <TreeNode
          key={child.path}
          node={child}
          depth={depth + 1}
          project={project}
          onFileClick={onFileClick}
          expandedDirs={expandedDirs}
          toggleDir={toggleDir}
        />
      ))}
    </>
  );
}

/* ---- file viewer panel ---- */

function FileViewer({ project, node }) {
  const ext = extFromName(node.name);
  const isVideo = VIDEO_EXTS.has(ext);
  const isImage = IMAGE_EXTS.has(ext);
  const isAudio = AUDIO_EXTS.has(ext);
  const isPDF = PDF_EXTS.has(ext);
  const isBinary = isVideo || isImage || isAudio || isPDF;
  const isMarkdown = ext === "md" || ext === "mdx";

  const [content, setContent] = useState(null);
  const [message, setMessage] = useState(null); // why the server shows no content, e.g. too large
  const [loading, setLoading] = useState(!isBinary);
  const [error, setError] = useState(null);

  // Stat the binary file so we can show a "missing" card if it's been
  // deleted server-side. `refreshStat` lets the missing card re-probe
  // (retry-after-deploy). Cache-bust applies only to image/pdf — changing
  // <video>/<audio> src on stat-resolve restarts playback.
  const url = fileUrl(project, node.path);
  const { stat: fileStat, refresh: refreshStat } = useFileExists(isBinary ? url : null);
  const isMissing = isBinary && fileStat?.exists === false;
  const stableSrc = withCacheBust(url, fileStat?.mtime ?? null);
  const video = useVideoSrc(isVideo ? url : null);

  const load = useCallback(() => (
    browseProjectFile(project, node.path)
      .then((res) => {
        setMessage(res.message || null);
        setContent(res.content);
        setError(null);
      })
      .catch(setError)
      .finally(() => setLoading(false))
  ), [project, node.path]);
  useEffect(() => {
    if (isBinary) return;
    setLoading(true);
    load();
  }, [load, isBinary]);

  if (isMissing) {
    return (
      <div className="p-4 flex items-center justify-center">
        <MissingFileCard filename={node.name} originalPath={node.path} onRetry={refreshStat} />
      </div>
    );
  }
  if (isVideo) {
    return (
      <div className="p-4 flex flex-col items-center justify-center gap-2">
        <video controls className="max-w-full max-h-[80vh] rounded-lg" {...video.props} />
        {video.converting && (
          <p role="status" className="text-sm text-label">Converting it for this device. This can take a minute.</p>
        )}
      </div>
    );
  }
  if (isImage) {
    return (
      <div className="p-4 flex items-center justify-center">
        <img alt={node.name} className="max-w-full max-h-[80vh] rounded-lg" src={stableSrc} />
      </div>
    );
  }
  if (isAudio) {
    return (
      <div className="p-4 flex items-center justify-center">
        <audio controls className="w-full max-w-md" src={url} />
      </div>
    );
  }
  if (isPDF) {
    return (
      <iframe title={node.name} className="w-full h-[85vh] border-0" src={stableSrc} />
    );
  }

  if (loading) return <div className="flex items-center justify-center h-40 text-label text-sm">Loading…</div>;
  if (error) return <div className="p-4"><LoadError what={node.name} error={error} onRetry={load} /></div>;
  if (message) return <div className="p-4 text-label text-sm">{message}</div>;
  if (isMarkdown) return <div className="p-4 max-w-3xl mx-auto">{renderMarkdown(content, project)}</div>;
  return (
    <pre className="p-4 text-sm text-body font-mono leading-relaxed overflow-x-auto whitespace-pre">
      <code>{content}</code>
    </pre>
  );
}

/* ---- main modal ---- */

export default function ProjectBrowserModal({ project, agentId, onClose, initialFile = null }) {
  // Cache key prefix: scope per-agent when agentId is provided (split-screen),
  // otherwise fall back to project-level caching (ProjectDetailPage).
  const cachePrefix = agentId ? `filebrowser:${project}:${agentId}` : `filebrowser:${project}`;
  const [tree, setTree] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [expandedDirs, setExpandedDirs] = useState(new Set());
  const [viewingFile, setViewingFile] = useState(initialFile);
  const scrollRef = useRef(null);
  const scrollSaveTimer = useRef(null);
  const containerRef = useRef(null);

  // Bottom sheet animation state — drag uses refs (not state) to avoid
  // re-rendering on every touchmove frame.
  const [mounted, setMounted] = useState(false);
  const [isClosing, setIsClosing] = useState(false);
  const sheetRef = useRef(null);
  const sheetYRef = useRef(0);
  const touchStartRef = useRef(null);

  // Initial position: off-screen (before first paint)
  useLayoutEffect(() => {
    const el = sheetRef.current;
    if (el) el.style.transform = 'translateY(100%)';
  }, []);

  // Slide sheet up + fade in backdrop
  useEffect(() => {
    requestAnimationFrame(() => requestAnimationFrame(() => {
      setMounted(true);
      const el = sheetRef.current;
      if (el) {
        el.style.transition = 'transform 0.3s cubic-bezier(0.32, 0.72, 0, 1)';
        el.style.transform = 'translateY(0px)';
      }
    }));
  }, []);

  const dismissing = useRef(false);
  const dismiss = useCallback(() => {
    if (dismissing.current) return;
    dismissing.current = true;
    setIsClosing(true);
    const el = sheetRef.current;
    if (el) {
      el.style.transition = 'transform 0.3s cubic-bezier(0.32, 0.72, 0, 1)';
      el.style.transform = 'translateY(100%)';
    }
    setTimeout(() => onClose(), 300);
  }, [onClose]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchProjectTree(project, 3);
      setTree(res.tree || []);
      // restore cached state or auto-expand root dirs
      let restored = false;
      try {
        const savedExp = localStorage.getItem(`${cachePrefix}:expanded`);
        if (savedExp) { setExpandedDirs(new Set(JSON.parse(savedExp))); restored = true; }
        if (!initialFile) {
          const savedView = localStorage.getItem(`${cachePrefix}:viewing`);
          if (savedView) setViewingFile(JSON.parse(savedView));
        }
      } catch { /* ignore */ }
      if (!restored) {
        const rootDirs = (res.tree || []).filter((n) => n.type === "dir").map((n) => n.path);
        setExpandedDirs(new Set(rootDirs));
      }
    } catch (e) {
      setError(e);
    } finally {
      setLoading(false);
    }
  }, [project, cachePrefix]);

  useEffect(() => { load(); }, [load]);

  // Escape to close
  useEffect(() => {
    const handler = (e) => {
      if (e.key === "Escape") {
        if (viewingFile) setViewingFile(null);
        else dismiss();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [dismiss, viewingFile]);

  // Block scroll on non-body areas within the overlay (native listener —
  // React 18 registers touchmove as passive, so preventDefault is a no-op).
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const block = (e) => {
      if (scrollRef.current?.contains(e.target)) return;
      e.preventDefault();
    };
    el.addEventListener("touchmove", block, { passive: false });
    return () => el.removeEventListener("touchmove", block);
  }, []);

  // Block touchmove on ANY element outside all overlays — catches
  // iOS Safari momentum-scroll bleed from the page behind.
  useEffect(() => {
    const blockBg = (e) => {
      if (e.target.closest('[data-overlay]')) return;
      e.preventDefault();
    };
    document.addEventListener("touchmove", blockBg, { passive: false });
    return () => document.removeEventListener("touchmove", blockBg);
  }, []);

  const toggleDir = useCallback((path) => {
    setExpandedDirs((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  }, []);

  // Save tree scroll before switching to file viewer
  const openFile = useCallback((node) => {
    const el = scrollRef.current;
    if (el) {
      clearTimeout(scrollSaveTimer.current);
      try { localStorage.setItem(`${cachePrefix}:scroll`, String(el.scrollTop)); } catch { /* ignore */ }
    }
    setViewingFile(node);
  }, [cachePrefix]);

  // Persist expandedDirs
  useEffect(() => {
    if (loading) return;
    try { localStorage.setItem(`${cachePrefix}:expanded`, JSON.stringify([...expandedDirs])); } catch { /* ignore */ }
  }, [expandedDirs, cachePrefix, loading]);

  // Persist viewingFile
  useEffect(() => {
    if (loading) return;
    try {
      if (viewingFile) localStorage.setItem(`${cachePrefix}:viewing`, JSON.stringify({ path: viewingFile.path, name: viewingFile.name, type: viewingFile.type }));
      else localStorage.removeItem(`${cachePrefix}:viewing`);
    } catch { /* ignore */ }
  }, [viewingFile, cachePrefix, loading]);

  // Debounced scroll save for tree view
  const handleTreeScroll = useCallback(() => {
    if (viewingFile) return;
    const el = scrollRef.current;
    if (!el) return;
    clearTimeout(scrollSaveTimer.current);
    scrollSaveTimer.current = setTimeout(() => {
      try { localStorage.setItem(`${cachePrefix}:scroll`, String(el.scrollTop)); } catch { /* ignore */ }
    }, SCROLL_SAVE_DEBOUNCE);
  }, [cachePrefix, viewingFile]);

  // Restore tree scroll after render
  useLayoutEffect(() => {
    if (loading || viewingFile) return;
    try {
      const saved = localStorage.getItem(`${cachePrefix}:scroll`);
      if (saved) {
        const el = scrollRef.current;
        if (el) el.scrollTop = Number(saved);
      }
    } catch { /* ignore */ }
  }, [loading, viewingFile, cachePrefix]);

  // Swipe-down gesture — ref-based DOM updates, zero re-renders during drag
  const handleDragStart = (e) => {
    touchStartRef.current = { y: e.touches[0].clientY };
  };
  const handleDragMove = (e) => {
    if (!touchStartRef.current) return;
    const dy = e.touches[0].clientY - touchStartRef.current.y;
    if (dy > 0) {
      sheetYRef.current = dy;
      const el = sheetRef.current;
      if (el) {
        el.style.transition = 'none';
        el.style.transform = `translateY(${dy}px)`;
      }
    }
  };
  const handleDragEnd = () => {
    if (!touchStartRef.current) return;
    const el = sheetRef.current;
    if (sheetYRef.current > 120) {
      if (el) {
        el.style.transition = 'transform 0.3s cubic-bezier(0.32, 0.72, 0, 1)';
        el.style.transform = 'translateY(100%)';
      }
      dismiss();
    } else {
      sheetYRef.current = 0;
      if (el) {
        el.style.transition = 'transform 0.3s cubic-bezier(0.32, 0.72, 0, 1)';
        el.style.transform = 'translateY(0px)';
      }
    }
    touchStartRef.current = null;
  };

  return (
    <div
      ref={containerRef}
      data-overlay
      className="fixed inset-0 z-50 flex flex-col justify-end items-center"
    >
      {/* Backdrop */}
      <div
        className="absolute inset-0 transition-opacity duration-300"
        style={{ backgroundColor: "rgba(0,0,0,0.4)", opacity: mounted && !isClosing ? 1 : 0, touchAction: "none" }}
        onClick={dismiss}
      />

      {/* Bottom sheet — transform/transition managed via sheetRef,
           never via React state, to avoid re-render jank during drag */}
      <div
        ref={sheetRef}
        className="relative z-10 bg-page rounded-t-[20px] shadow-2xl flex flex-col w-full"
        style={{ height: "92vh" }}
      >
        {/* Drag handle */}
        <div
          className="flex justify-center pt-3 pb-1 cursor-grab active:cursor-grabbing shrink-0"
          style={{ touchAction: "none" }}
          onTouchStart={handleDragStart}
          onTouchMove={handleDragMove}
          onTouchEnd={handleDragEnd}
        >
          <div className="w-10 h-1 rounded-full bg-dim/40" />
        </div>

        {/* Header — also responds to swipe-down so the entire top
             strip is draggable, not just the tiny pill handle */}
        <div
          className="shrink-0 flex items-center gap-2 px-4 pb-3 border-b border-divider"
          style={{ touchAction: "none" }}
          onTouchStart={handleDragStart}
          onTouchMove={handleDragMove}
          onTouchEnd={handleDragEnd}
        >
          {viewingFile ? (
            <button
              type="button"
              onClick={() => setViewingFile(null)}
              aria-label="Back to the files"
              className="w-8 h-8 flex items-center justify-center rounded-lg hover:bg-input transition-colors shrink-0"
            >
              <svg className="w-5 h-5 text-label" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M15 19l-7-7 7-7" />
              </svg>
            </button>
          ) : (
            <button
              type="button"
              onClick={dismiss}
              aria-label="Close"
              className="w-8 h-8 flex items-center justify-center rounded-lg hover:bg-input transition-colors shrink-0"
            >
              <svg className="w-5 h-5 text-label" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          )}
          <h2 className="text-base font-bold text-heading flex-1 truncate">
            {viewingFile ? viewingFile.path : "Files"}
          </h2>
          {viewingFile && (
            <button
              type="button"
              onClick={() => downloadFile(project, viewingFile.path, viewingFile.name)}
              title={isIOSWebApp() ? "Share / open in another app" : "Download file"}
              className="w-8 h-8 flex items-center justify-center rounded-lg hover:bg-input transition-colors shrink-0"
            >
              {/* Home-screen app: downloadFile opens the share sheet (lib/fileShare.js). */}
              {isIOSWebApp() ? (
                <Share className="w-4 h-4 text-label" />
              ) : (
                <svg className="w-4 h-4 text-label" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5M16.5 12L12 16.5m0 0L7.5 12m4.5 4.5V3" />
                </svg>
              )}
            </button>
          )}
        </div>

        {/* Body */}
        <div ref={scrollRef} onScroll={handleTreeScroll} className="flex-1 overflow-y-auto" style={{ overscrollBehavior: "none" }}>
          {viewingFile ? (
            <FileViewer project={project} node={viewingFile} />
          ) : loading ? (
            <div className="p-4 text-label text-sm">Loading…</div>
          ) : error ? (
            <div className="p-4"><LoadError what="the files" error={error} onRetry={load} /></div>
          ) : tree.length === 0 ? (
            <div className="p-4 text-label text-sm">No files found</div>
          ) : (
            <div className="p-2">
              {tree.map((node) => (
                <TreeNode
                  key={node.path}
                  node={node}
                  depth={0}
                  project={project}
                  onFileClick={openFile}
                  expandedDirs={expandedDirs}
                  toggleDir={toggleDir}
                />
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
