import { useSyncExternalStore } from 'react';

/** Chrome's own event. Only Chrome and browsers built on it have it, and only while the app is not installed. */
interface InstallEvent extends Event {
  prompt(): Promise<unknown>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

let offer: InstallEvent | null = null;
let installed = matchMedia('(display-mode: standalone)').matches; // this window is the app
const listeners = new Set<() => void>();
const change = () => listeners.forEach((run) => run());

// Main.tsx loads this before the page is drawn, because Chrome says it only once.
addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  offer = e as InstallEvent;
  change();
});
addEventListener('appinstalled', () => {
  installed = true;
  offer = null;
  change();
});

/** Chrome's window for it. It opens only once per offer. */
export async function install(): Promise<void> {
  const now = offer;
  if (!now) return;
  await now.prompt();
  await now.userChoice;
  offer = null;
  change();
}

export type Install = 'done' | 'button' | 'safari' | 'chrome' | 'other';

const how = (): Install => {
  if (installed) return 'done';
  if (offer) return 'button';
  if (navigator.vendor.startsWith('Apple')) return 'safari';
  return /Chrome\//.test(navigator.userAgent) ? 'chrome' : 'other';
};

export const useInstall = () =>
  useSyncExternalStore((run) => {
    listeners.add(run);
    return () => listeners.delete(run);
  }, how);
