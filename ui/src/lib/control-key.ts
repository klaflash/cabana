import type { KeyboardEvent } from 'react';

/** Ctrl+A selects all the text and Ctrl+C clears it, as in a terminal. True if that was the key. */
export function controlKey(e: KeyboardEvent<HTMLTextAreaElement | HTMLInputElement>, clear: () => void): boolean {
  const key = e.key.toLowerCase();
  if (!e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || (key !== 'a' && key !== 'c')) return false;
  const { selectionStart, selectionEnd, value } = e.currentTarget;
  // Outside a Mac, Ctrl+C copies what is selected.
  if (key === 'c' && selectionStart !== selectionEnd && !/Mac/.test(navigator.platform)) return true;
  e.preventDefault();
  if (key === 'a') e.currentTarget.select();
  else if (value) clear();
  return true;
}
