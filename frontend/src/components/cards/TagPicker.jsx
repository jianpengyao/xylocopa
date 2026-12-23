import { Fragment, useState, useRef, useEffect, useCallback } from "react";
import { createPortal } from "react-dom";

/** Group options by their `group` key, keeping first-seen order. */
function groupOptions(options) {
  const map = new Map();
  for (const opt of options) {
    const key = opt.group || "";
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(opt);
  }
  return [...map.entries()];
}

/**
 * A tag badge that, when tapped, shows a floating pill-selector popover.
 * Uses portal + absolute positioning (page coords) to avoid both
 * stacking-context clipping and iOS keyboard viewport issues.
 */
export default function TagPicker({ options, value, onSelect, className, children, extra, keepOpenOnSelect, placement = "bottom" }) {
  const [open, setOpen] = useState(false);
  const [visible, setVisible] = useState(false);
  const [pos, setPos] = useState(null);
  const ref = useRef(null);
  const popRef = useRef(null);
  const closeTimer = useRef(null);

  const handleOpen = (e) => {
    e.stopPropagation();
    if (open) { handleClose(); return; }
    setOpen(true);
    requestAnimationFrame(() => requestAnimationFrame(() => setVisible(true)));
  };

  const handleClose = useCallback(() => {
    // An open field in `extra` is left now: once the popover is gone, it gets no blur.
    if (popRef.current?.contains(document.activeElement)) document.activeElement.blur();
    setVisible(false);
    clearTimeout(closeTimer.current);
    closeTimer.current = setTimeout(() => setOpen(false), 250);
  }, []);

  const handleSelect = (optValue) => (e) => {
    e.stopPropagation();
    onSelect(optValue);
    if (!keepOpenOnSelect?.(optValue)) handleClose();
  };

  // Close on click/touch outside
  useEffect(() => {
    if (!open) return;
    const onOutside = (e) => {
      if (ref.current?.contains(e.target)) return;
      if (popRef.current?.contains(e.target)) return;
      handleClose();
    };
    document.addEventListener("pointerdown", onOutside, true);
    return () => document.removeEventListener("pointerdown", onOutside, true);
  }, [open, handleClose]);

  const [popMaxW, setPopMaxW] = useState(undefined);

  useEffect(() => {
    if (!open) return;
    let raf;
    const track = () => {
      const el = ref.current;
      const pop = popRef.current;
      if (el) {
        const rect = el.getBoundingClientRect();
        const popW = pop?.offsetWidth ?? 0;
        const margin = 12;
        const top = placement === "top" && pop
          ? rect.top + window.scrollY - pop.offsetHeight - 6
          : rect.bottom + window.scrollY + 6;

        const bounds = el.closest("[data-popup-bounds]");
        const boundsRect = bounds?.getBoundingClientRect();
        const rightEdge = boundsRect ? boundsRect.right : window.innerWidth;
        const leftEdge = boundsRect ? boundsRect.left : 0;

        const rawLeft = rect.left;
        const maxLeft = Math.max(leftEdge + margin, rightEdge - popW - margin);
        const left = Math.min(rawLeft, maxLeft) + window.scrollX;

        if (boundsRect) {
          setPopMaxW(boundsRect.width - margin * 2);
        }

        setPos(prev => {
          if (prev && Math.abs(prev.top - top) < 0.5 && Math.abs(prev.left - left) < 0.5) return prev;
          return { top, left };
        });
      }
      raf = requestAnimationFrame(track);
    };
    raf = requestAnimationFrame(track);
    return () => cancelAnimationFrame(raf);
  }, [open]);

  useEffect(() => () => clearTimeout(closeTimer.current), []);

  // Options that carry a `group` render as labelled rows (in first-seen
  // order) instead of one wrapping run.
  const groups = options.some((o) => o.group) ? groupOptions(options) : null;
  const groupCols = groups ? Math.max(...groups.map(([, opts]) => opts.length)) : 0;

  const renderOption = (opt, extraClass = "") => (
    <button
      key={opt.value}
      type="button"
      className={`px-2.5 py-1.5 rounded-lg text-xs font-medium whitespace-nowrap transition-all duration-150 ${extraClass} ${
        String(opt.value) === String(value)
          ? "bg-accent text-accent-ink shadow-sm"
          : "text-dim hover:text-heading hover:bg-elevated active:scale-95"
      }`}
      onClick={handleSelect(opt.value)}
    >
      {opt.label}
    </button>
  );

  return (
    <>
      <span ref={ref} className={className} onClick={handleOpen} data-no-longpress>
        {children}
      </span>
      {open && pos && createPortal(
        <div
          ref={popRef}
          className={`absolute z-[9999] rounded-xl bg-surface shadow-lg ring-1 ring-edge/40 p-1 transform-gpu transition-[transform,opacity] duration-250 ease-[cubic-bezier(0.22,1.15,0.36,1)] ${
            placement === "top" ? "origin-bottom-left" : "origin-top-left"
          } ${visible ? "opacity-100 scale-100" : "opacity-0 scale-95"}`}
          style={{
            top: pos.top,
            left: pos.left,
            width: extra ? "min(180px, 70vw)" : undefined,
            maxWidth: extra ? undefined : popMaxW ? `${popMaxW}px` : "calc(100vw - 1.5rem)",
          }}
          onClick={(e) => e.stopPropagation()}
        >
          {groups ? (
            // One row per group (label column + options), columns aligned
            // across rows so e.g. every family's newest version lines up.
            <div
              className="grid items-center gap-0.5"
              style={{ gridTemplateColumns: `max-content repeat(${groupCols}, max-content)` }}
            >
              {groups.map(([name, opts]) => (
                <Fragment key={name}>
                  <span className="pl-2 pr-2.5 text-[10px] font-semibold uppercase tracking-wider text-faint">
                    {name}
                  </span>
                  {opts.map((opt) => renderOption(opt, "min-w-[2.75rem] text-center"))}
                  {opts.length < groupCols && (
                    <span style={{ gridColumn: `span ${groupCols - opts.length}` }} />
                  )}
                </Fragment>
              ))}
            </div>
          ) : (
            <div className="flex flex-wrap gap-0.5">
              {options.map((opt) => renderOption(opt))}
            </div>
          )}
          {extra}
        </div>,
        document.body
      )}
    </>
  );
}
