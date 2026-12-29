import type { Item, Point } from '@/api';
import { Md, Sub } from '@/components/text';
import { cn } from '@/lib/utils';

const Label = (props: { children: string }) => <Sub className="mb-1.5 text-sm/5 font-label" {...props} />;

/** The same parts on every question and push request, so you always know where to look. */
export function CardPoints({ item }: { item: Item }) {
  const lists: [string, Point[] | null][] = [
    ['Risks', item.risks],
    ['Decided without you', item.decided?.length ? item.decided : null], // agents always send it, so no list means none
  ];
  return (
    <>
      {item.undo && (
        <div className="mt-8">
          <Label>If wrong</Label>
          <Md html={item.undo} />
        </div>
      )}
      {lists.map(
        ([name, points]) =>
          points && (
            <div key={name} className="mt-8">
              <Label>{name}</Label>
              {points.length ? <Points items={points} /> : <span className="font-serif text-read">None</span>}
            </div>
          ),
      )}
    </>
  );
}

export const Points = ({ items, className = '' }: { items: Point[]; className?: string }) => (
  <ul className={`max-w-reading font-serif text-read wrap-anywhere ${className}`}>
    {items.map((x, n) => (
      <li key={x.code} className="mt-1.75 flex items-baseline gap-3 first:mt-0">
        <b className="shrink-0 font-sans text-base/[30px] font-semibold tabular-nums">{x.code}</b>
        <div className="flex-1">
          {/* Only the first is highlighted, because more would stop standing out. */}
          <Md html={x.html} className={cn('inline *:inline', x.major && n === 0 && 'rounded-xs bg-major/10 box-decoration-clone px-1 py-0.5')} />
          {x.major && <span className="ml-3 font-sans text-xs/5 font-semibold text-major">Major</span>}
        </div>
      </li>
    ))}
  </ul>
);
