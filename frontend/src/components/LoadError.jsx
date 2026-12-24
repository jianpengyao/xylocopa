import { useState } from "react";
import { sayWhy } from "../lib/sayWhy";

/** `what` couldn't be loaded: why, and a way to try again. Not for something that is gone (a 404). */
export default function LoadError({ what, error, onRetry, className = "" }) {
  const [trying, setTrying] = useState(false);
  const retry = async () => {
    setTrying(true);
    try { await onRetry(); } finally { setTrying(false); }
  };
  return (
    <div className={`danger-tint-10 border danger-edge-40 rounded-xl p-4 ${className}`}>
      <p className="text-danger text-sm">{sayWhy(`Couldn't load ${what}`, error)}</p>
      <button type="button" onClick={retry} disabled={trying} className="mt-2 text-xs text-danger underline hover:opacity-80">
        {trying ? "Retrying…" : "Retry"}
      </button>
    </div>
  );
}
