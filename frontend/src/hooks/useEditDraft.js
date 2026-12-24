import { useEffect, useState } from "react";
import useDraft from "./useDraft";
import { safeSetItem } from "../lib/safeStorage";

const REMEMBER = 20;

/** A draft of an earlier version that is the bare text, not JSON. */
function adoptPlainText(storageKey) {
  const stored = localStorage.getItem(storageKey);
  if (stored === null) return;
  try { JSON.parse(stored); } catch { safeSetItem(storageKey, JSON.stringify(stored)); }
}

/**
 * What the user typed over a text of the server, until the server has it.
 * Kept across navigation and refresh like useDraft, together with the text it
 * was typed over, so that a draft of last week doesn't replace what an agent
 * or another device wrote since.
 *
 * saved: the server's text as the page has it, null while it is still loading.
 * plainText: earlier versions stored this draft as bare text, not as JSON.
 *
 * Returns
 *   text:     what was typed, or null: show `saved`
 *   outdated: somebody else changed the server's text after this one was typed:
 *             settle() before saving
 */
export default function useEditDraft(key, saved, { plainText = false } = {}) {
  useState(() => { if (key && plainText) adoptPlainText(`draft:${key}`); }); // once, before it is read
  // An inbox draft of v0.21.0 is only the text: nobody knows what it was typed over.
  const [draft, setDraft, removeDraft] = useDraft(key, null);
  const text = typeof draft === "string" ? draft : draft?.text ?? null;
  const base = draft?.base;
  // The texts that were there when the user began to type, and those that were sent:
  // `saved` lags behind a save, so it can be any of them without a change from
  // elsewhere. The draft has them too, for a second window that shows it.
  const [known] = useState(() => new Set());
  const own = () => [...known].slice(-REMEMBER);

  const unsaved = text !== null && text !== base;
  const outdated = unsaved && saved !== base && saved !== text && !known.has(saved) && !draft?.own?.includes(saved);

  // setDraft() has no effect once the component is gone, removeDraft() has.
  const drop = () => { setDraft(null); removeDraft(); };

  // The page has caught up with the server.
  useEffect(() => {
    if (saved !== null && (text === saved || text === base)) drop();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [saved]);

  return {
    text,
    outdated,
    drop,
    setText: (next) => {
      if (text === null) known.add(saved);
      setDraft((d) => ({ text: next, base: d?.base ?? saved, own: d?.own ?? own() }));
    },
    /** Call before `sent` goes to the server, and after the server has it. */
    sending: (sent) => {
      known.add(sent);
      setDraft((d) => d?.own ? { ...d, own: [...d.own, sent].slice(-REMEMBER) } : d);
    },
    markSaved: (sent) => {
      if (text === null) return;
      setDraft((d) => d && { ...d, base: sent });
      if (text === sent) removeDraft();
    },
    /** The text to save, or null. Of an outdated one and the server's, the user chooses. */
    settle: () => {
      if (!unsaved || text === saved) return null;
      if (!outdated) return text;
      const mine = text.length > 300 ? `${text.slice(0, 300)}…` : text;
      if (window.confirm(`This was changed elsewhere after you typed here. Replace it with yours?\n\n${mine}`)) {
        known.add(saved);
        setDraft({ text, base: saved, own: own() });
        return text;
      }
      drop();
      return null;
    },
  };
}
