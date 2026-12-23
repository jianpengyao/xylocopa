import { useState, useEffect, useCallback } from "react";
import { applyPalette, BASE_KEY, THEME_EVENT } from "../lib/themes";

function getSystemTheme() {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

// `theme` is the resolved base mode ("light" | "dark"). Which palette that
// base maps to (default, soft-dark, solarized, custom, …) is resolved by
// applyPalette from localStorage — see lib/themes.js. The toggle flips
// between the palette chosen for light and the one chosen for dark.
export default function useTheme() {
  const [theme, setTheme] = useState(() => {
    const stored = localStorage.getItem(BASE_KEY);
    // Migrate old "system" preference to actual system value
    if (!stored || stored === "system") return getSystemTheme();
    return stored;
  });

  useEffect(() => {
    applyPalette(theme);
  }, [theme]);

  // Palette picker (Monitor > Display) may switch the base — stay in sync.
  useEffect(() => {
    const onChange = (e) => setTheme(e.detail.base);
    window.addEventListener(THEME_EVENT, onChange);
    return () => window.removeEventListener(THEME_EVENT, onChange);
  }, []);

  const toggle = useCallback(() => {
    setTheme((prev) => {
      const next = prev === "light" ? "dark" : "light";
      localStorage.setItem(BASE_KEY, next);
      return next;
    });
  }, []);

  return { theme, toggle };
}
