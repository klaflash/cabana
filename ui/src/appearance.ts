// How the page looks, kept in this browser. Applied before the first render, without waiting for the
// server, as data attributes on the root that theme.css and the classes read.

export const THEMES = [
  ['claude-code', 'Claude'],
  ['medium', 'Medium'],
] as const;

/** How the closed sidebar shows its counts. */
export const COUNTS = [
  ['horizontal', 'Horizontal'],
  ['vertical', 'Vertical'],
] as const;

const KEYS = { theme: 'cabana.theme', counts: 'cabana.counts' };
type Look = keyof typeof KEYS;

const root = document.documentElement;
try {
  if (localStorage.getItem(KEYS.theme) === 'medium') root.dataset.theme = 'medium';
  if (localStorage.getItem(KEYS.counts) === 'vertical') root.dataset.counts = 'vertical';
} catch {
  // Storage may be blocked. The defaults still work.
}

export const lookOf = (look: Look) => root.dataset[look];

export function setLook(look: Look, value: string): void {
  root.dataset[look] = value;
  try {
    localStorage.setItem(KEYS[look], value);
  } catch {
    // Keep the choice for this page when it can't be saved.
  }
}
