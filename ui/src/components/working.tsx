import type { ReactNode } from 'react';

// A front of lit squares that moves to the right. Each number is a square's delay in ms.
const SQUARES = [90, 180, 270, 0, 90, 180, 90, 180, 270];

/** An agent at work. Adapted from Beautiful UI's Loading State (MIT, beautifului.dev). The time in
    the text comes from the server, so reloading the page does not reset it. */
export const Working = ({ children }: { children: ReactNode }) => (
  <span className="flex items-center gap-2.25 py-0.5 text-work">
    <span aria-hidden="true" className="grid shrink-0 grid-cols-3 gap-0.5">
      {SQUARES.map((delay, n) => (
        <span
          key={n}
          style={{ animationDelay: `${delay}ms` }}
          className="size-1 animate-pixel rounded-[1px] bg-work opacity-20 group-data-stale/app:animate-none"
        />
      ))}
    </span>
    <span className="animate-shimmer bg-[linear-gradient(90deg,var(--work)_35%,var(--foreground)_50%,var(--work)_65%)] bg-size-[200%_100%] bg-clip-text font-semibold text-transparent tabular-nums group-data-stale/app:animate-none">
      {children}
    </span>
  </span>
);
