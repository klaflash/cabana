import { useEffect, useState } from 'react';
import type { Task } from '@/api';
import { Grain } from '@/components/sketch';
import { TONE, type Tone } from '@/format';
import { cn } from '@/lib/utils';
import { tonesOf } from '@/sidebar';

/** Color, label, and the word that drops down. A word has at most 8 letters. */
const PANELS: [Tone, string, string][] = [
  ['bad', 'stopped or blocked', 'STUCK'],
  ['need', 'need you', 'NEED YOU'],
  ['work', 'working', 'WORKING'],
  ['mute', 'idle or waiting', 'IDLE'],
];

// Digits use 2.5px squares and letters use 2px squares, both with a 1px gap.
function pixels(shape: string, size: number) {
  const step = size + 1;
  return shape
    .split(' ')
    .flatMap((row, y) => [...row].map((c, x) => (c === '#' ? `M${x * step + 1} ${y * step + 1}h${size}v${size}h-${size}z` : '')))
    .join('');
}

const DIGITS = [
  '#### #..# #..# #..# #..# #..# ####',
  '..## ...# ...# ...# ...# ...# ...#',
  '#### ...# ...# #### #... #... ####',
  '#### ...# ...# .### ...# ...# ####',
  '#..# #..# #..# #### ...# ...# ...#',
  '#### #... #... #### ...# ...# ####',
  '#### #... #... #### #..# #..# ####',
  '#### ...# ...# ...# ...# ...# ...#',
  '#### #..# #..# #### #..# #..# ####',
  '#### #..# #..# #### ...# ...# ####',
].map((shape) => pixels(shape, 2.5));

const LETTERS: Record<string, string> = {
  C: '.### #... #... #... #... #... .###',
  D: '###. #..# #..# #..# #..# #..# ###.',
  E: '#### #... #... ###. #... #... ####',
  G: '.### #... #... #.## #..# #..# .###',
  I: '###. .#.. .#.. .#.. .#.. .#.. ###.',
  K: '#..# #..# #.#. ##.. #.#. #..# #..#',
  L: '#... #... #... #... #... #... ####',
  N: '#..# #..# ##.# ##.# #.## #.## #..#',
  O: '.##. #..# #..# #..# #..# #..# .##.',
  R: '###. #..# #..# ###. #.#. #..# #..#',
  S: '.### #... #... .##. ...# ...# ###.',
  T: '###. .#.. .#.. .#.. .#.. .#.. .#..',
  U: '#..# #..# #..# #..# #..# #..# .##.',
  W: '#...# #...# #...# #.#.# #.#.# ##.## .#.#.',
  Y: '#..# #..# #..# .##. .#.. .#.. .#..',
};

const Digit = ({ value, className }: { value: number; className?: string }) => (
  <svg
    width="15"
    height="25.5"
    shapeRendering="crispEdges"
    aria-hidden="true"
    data-digit
    className="relative shrink-0"
  >
    <path d={DIGITS[value]} fill="currentColor" className={cn('transition-opacity duration-110', className)} />
  </svg>
);

// Hand-drawn outlines. Neighbors differ a little.
const COUNTERS = [
  'M6 1.2Q20 .4 34.4 1.3 39 1.4 38.8 6 39.4 17 38.7 28.4 38.8 32.9 34 32.8 20 33.5 5.8 32.7 1.2 32.9 1.4 28 .7 17 1.3 5.8 1.2 1 7.6 1.4',
  'M6.4.9Q21 1.6 34 .9 39.2 1 38.9 6.4 38.3 17 39 28 38.8 33.2 33.6 32.9 19 32.2 6 33 1 32.8 1.1 27.6 1.7 16 1 6.2 1.4 1.2 8 .8',
];
const WORD =
  'M6 1.2Q90 .3 172 1.4 177 1.3 176.8 6 177.3 16 176.7 26.4 176.8 31 172 30.8 90 31.6 6 30.7 1.2 30.9 1.4 26 .8 16 1.3 6 1.2 1 8 1.4';
// As wide as its longest word, because a phone has less room.
const PHONE_WORD =
  'M6 1.2Q68 .3 129 1.4 134 1.3 133.8 6 134.3 16 133.7 26.4 133.8 31 129 30.8 68 31.6 6 30.7 1.2 30.9 1.4 26 .8 16 1.3 6 1.2 1 8 1.4';

const Outline = ({ d, className }: { d: string; className?: string }) => (
  <svg aria-hidden="true" className="absolute inset-0 size-full overflow-visible">
    <path
      d={d}
      filter="url(#board-pencil)"
      strokeWidth="1.1"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={cn('fill-sidebar stroke-board-border transition-[stroke]', className)}
    />
  </svg>
);

/** Hover, tap or focus a count to see its status below the four counters, or left of them on a phone. */
export function Scoreboard({ tasks, className }: { tasks: Task[]; className?: string }) {
  const [at, setAt] = useState(0); // stays when the word closes, so it can slide away
  const [open, setOpen] = useState(false);
  const show = (n: number) => {
    setAt(n);
    setOpen(true);
  };

  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => {
      if (!(e.target as Element).closest('#scoreboard')) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  const [shownTone, , word] = PANELS[at];
  return (
    <ul
      id="scoreboard"
      aria-label="Unfinished tasks"
      onPointerLeave={(e) => e.pointerType === 'mouse' && setOpen(false)}
      onBlur={(e) => !e.currentTarget.contains(e.relatedTarget) && setOpen(false)}
      className={cn('relative mt-3 flex shrink-0 gap-1.5 scheme-dark group-data-stale/app:opacity-50', className)}
    >
      {PANELS.map(([tone, label], i) => {
        const n = tasks.filter((t) => tonesOf(t).has(tone)).length;
        const shown = Math.min(n, 99); // there is room for two digits
        const active = open && at === i;
        return (
          <li key={tone} className={TONE[tone]}>
            {/* Extend the hit area halfway across each gap. */}
            <button
              type="button"
              onPointerEnter={(e) => e.pointerType === 'mouse' && show(i)}
              onFocus={(e) => e.currentTarget.matches(':focus-visible') && show(i)}
              onClick={(e) => {
                const touch = (e.nativeEvent as PointerEvent).pointerType === 'touch';
                if (touch && open && at === i) setOpen(false);
                else show(i);
              }}
              className={cn(
                'relative flex h-8.5 w-10 touch-manipulation items-center justify-center gap-0.5 rounded-md before:absolute before:-inset-x-1 before:-inset-y-0.75',
                open && !active && '[&_[data-digit]]:opacity-55',
              )}
            >
              <Outline d={COUNTERS[i % 2]} className={active ? 'stroke-current' : undefined} />
              <span className="sr-only">{`${n} ${label}`}</span>
              <Digit value={Math.floor(shown / 10)} className={shown < 10 ? 'opacity-13' : undefined} />
              <Digit value={shown % 10} className={!active && shown === 0 ? 'opacity-30' : undefined} />
            </button>
          </li>
        );
      })}
      {/* Padding bridges the gap so the pointer can move into the label. */}
      <li
        aria-hidden="true"
        className={cn(
          'absolute inset-x-0 top-full pt-1.5 transition-[visibility] duration-0',
          'max-sm:pointer-events-none max-sm:inset-y-0 max-sm:right-full max-sm:left-auto max-sm:flex max-sm:items-center max-sm:pt-0 max-sm:pr-1.5',
          open ? 'visible' : 'invisible delay-140',
        )}
      >
        <svg className="absolute size-0">
          <Grain id="board-pencil" seed={8} />
        </svg>
        <div
          className={cn(
            'relative flex h-8 items-center justify-center gap-0.75 rounded-md shadow-popover transition-[translate,opacity] duration-140 ease-out',
            'max-sm:w-33.75 max-sm:shadow-none @max-[375px]:w-auto @max-[375px]:[zoom:calc(2/3)]', // the frame needs 371px
            !open && '-translate-y-1.25 opacity-0 max-sm:translate-x-1.25 max-sm:translate-y-0',
            TONE[shownTone],
          )}
        >
          <Outline d={WORD} className="max-sm:hidden" />
          <Outline d={PHONE_WORD} className="sm:hidden @max-[375px]:hidden" />
          {[...word].map((c, i) =>
            c === ' ' ? (
              <span key={i} className="w-1.75" />
            ) : (
              <svg key={i} className="relative" width={c === 'W' ? 16 : 13} height="22" shapeRendering="crispEdges" fill="currentColor">
                <path d={pixels(LETTERS[c], 2)} />
              </svg>
            ),
          )}
        </div>
      </li>
    </ul>
  );
}
