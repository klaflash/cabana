import type { Item } from '@/api';
import { Kbd } from '@/components/text';
import { Larger, Visual } from '@/components/visual';
import { cn } from '@/lib/utils';
import { act, choice, useUi } from '@/state';

/** Picking on an answered card, to change its answer. */
export interface Pick {
  key: string | null;
  on: (key: string) => void;
}

/** The answers to pick from. Not shadcn's radio group, because picking one again goes back to the
    recommended one and the arrow keys only move (arrows.ts). With `chosen` the card is answered, so
    nothing can be picked, unless `pick` changes that answer. */
export function Options({ item, chosen, pick }: { item: Item; chosen?: string | null; pick?: Pick }) {
  useUi();
  const past = !pick && chosen !== undefined;
  const picked = pick ? pick.key : past ? chosen : choice(item);
  if (!item.options.length) return null;
  const cards = item.options.some((o) => o.visual);
  const columns = item.options.length === 4 ? 2 : item.options.length;
  return (
    <div
      role={past ? 'list' : 'radiogroup'}
      aria-label="Options"
      style={{ '--columns': columns } as React.CSSProperties}
      className={cn('mt-8 grid gap-2', cards && 'gap-2.5 md:grid-cols-[repeat(var(--columns),1fr)]')}
    >
      {item.options.map((o) => {
        const on = picked === o.key;
        return (
          <div
            key={o.key}
            {...(past
              ? { role: 'listitem', 'aria-current': on }
              : {
                  role: 'radio',
                  tabIndex: 0,
                  'aria-checked': on,
                  'data-option': o.key,
                  onClick: (e: React.MouseEvent) => {
                    if ((e.target as Element).closest('a')) return;
                    if (pick) pick.on(o.key);
                    else act.pick(item, o.key);
                  },
                })}
            className={cn(
              'flex w-full items-start gap-2.5 rounded-2xl border bg-card px-4 py-3',
              !past && 'hover:bg-accent',
              cards && 'flex-col',
              on && 'border-choice inset-ring inset-ring-choice',
            )}
          >
            {o.visual && <Visual key={o.visual} url={o.visual} title={o.label} option />}
            <span className="flex w-full items-start gap-3">
              <Kbd className={cn('mt-0.5', on && 'border-primary bg-primary text-primary-foreground')}>{o.key}</Kbd>
              <span className="flex-1">
                <b className="mr-3 text-lg/[27px] font-semibold wrap-anywhere">{o.label}</b>
                {pick && o.key === chosen ? (
                  <span className="inline-block text-xs/5 text-muted-foreground max-sm:block">Your choice until now</span>
                ) : (
                  o.recommended && <span className="inline-block text-xs/5 font-semibold text-ok max-sm:block">Recommended</span>
                )}
                <span className={cn('mt-0.5 block font-serif text-read text-pretty wrap-anywhere', cards && 'text-lg')}>{o.detail}</span>
              </span>
            </span>
            {o.visual && <Larger url={o.visual} className="mt-auto" />}
          </div>
        );
      })}
    </div>
  );
}
