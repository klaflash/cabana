import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import type { ServerState, Task } from '@/api';
import { Chevron, Icon } from '@/components/icons';
import { Sketch } from '@/components/sketch';
import { Column, Empty, External, Md, Sub, Title } from '@/components/text';
import { Button, buttonVariants } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Larger, Visual } from '@/components/visual';
import { age, completedOf, dayOf, projectOf, STATUS, totalOf } from '@/format';
import { cn } from '@/lib/utils';
import { byId, completedHref, set, useCompleted, useUi } from '@/state';

const FEW = 5; // on the queue page
const CARD = 'overflow-clip rounded-4xl border border-card-border bg-card';
const MORE = cn(
  buttonVariants({ variant: 'ghost' }),
  'mx-auto flex w-max items-center gap-1.5 bg-background transition-colors ease-out aria-expanded:text-foreground',
);
const ACTION = buttonVariants({ variant: 'outline' });

const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const behavior = () => (calm() ? 'auto' : 'smooth');

/** Brings what just opened into view, without pushing `top` under the search bar. */
function reveal(top: Element, bottom: Element): void {
  const main = byId('main')!;
  const over = bottom.getBoundingClientRect().bottom + 28 - main.getBoundingClientRect().bottom;
  const room = top.getBoundingClientRect().top - main.querySelector('header')!.getBoundingClientRect().bottom - 8;
  if (over > 0) main.scrollBy({ top: Math.min(over, room), behavior: behavior() });
}

/** A finished task. It opens to what its last approved push request said. */
function Row({ task: t }: { task: Task }) {
  const past = useUi().completed[t.id];
  const [open, setOpen] = useState(false);
  const row = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (open) reveal(row.current!, row.current!);
  }, [open]);
  const title = past?.title ?? t.name;
  return (
    <Collapsible ref={row} open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger className="group flex w-full scroll-mt-24 max-sm:scroll-mt-34.5 items-center gap-2.5 rounded-lg px-4 py-1.5 text-left transition-colors ease-out hover:bg-accent aria-expanded:bg-accent focus-visible:bg-[color-mix(in_srgb,var(--selection)_10%,var(--card))] focus-visible:inset-ring focus-visible:inset-ring-selection focus-visible:outline-hidden max-sm:px-2">
        <Icon name={STATUS.done.icon} tone={STATUS.done.tone} />
        <span className="flex-1">
          <span className="block text-sm font-book wrap-anywhere">{title}</span>
          <Sub className="flex gap-1 leading-[1.4]">
            <span className={open ? 'wrap-anywhere' : 'truncate'} title={projectOf(t)}>
              {projectOf(t)}
            </span>
            <span className="shrink-0 tabular-nums">· T{t.id}</span>
            {t.cost && (
              <span className="shrink-0 tabular-nums" title="Estimated at API prices">
                · {totalOf(t.cost)}
              </span>
            )}
          </Sub>
        </span>
        <Sub className="shrink-0 tabular-nums" title={`Finished ${new Date(t.done_at!).toLocaleString()}`}>
          {age(t.done_at!)}
        </Sub>
        <Chevron />
      </CollapsibleTrigger>
      <CollapsibleContent className="pt-3 pr-4 pb-6 pl-10.5 max-sm:px-2">
        {!past ? (
          <p className="text-muted-foreground">Loading</p>
        ) : past.brief === null ? (
          <p className="text-muted-foreground">Finished without an approved push request.</p>
        ) : (
          <Md html={past.brief} />
        )}
        {past?.try_it && (
          <div className="mt-8">
            <Sub className="mb-1.5 text-sm/5 font-label">Try it</Sub>
            <Md html={`<p>${past.try_it}</p>`} />
          </div>
        )}
        {past?.visual && (
          <div className="mt-8">
            <Visual key={past.visual} url={past.visual} title={title} />
            <Larger url={past.visual} className="mt-1 inline-block" />
          </div>
        )}
        <div data-row className="mt-4 flex flex-wrap gap-2">
          {past?.pr_url && <External href={past.pr_url} className={ACTION}>View PR</External>}
          <a href={`#task/${t.id}`} className={ACTION}>View task</a>
          {past?.can_revert && (
            <Button variant="outline" onClick={() => set({ dialog: { kind: 'revert', task: t.id } })}>
              Revert
            </Button>
          )}
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}

interface Tab {
  href: string;
  name: string;
  count: number;
}

/** The names fade out on a side that has more, under an arrow for a mouse without sideways scrolling. */
function ProjectTabs({ tabs, active }: { tabs: Tab[]; active: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [more, setMore] = useState({ left: false, right: false });
  const look = () => {
    const el = box.current!;
    const left = el.scrollLeft > 1;
    const right = el.scrollLeft < el.scrollWidth - el.clientWidth - 1;
    setMore((was) => (was.left === left && was.right === right ? was : { left, right }));
  };
  useLayoutEffect(look); // the tabs and their counts change
  useEffect(() => {
    const watch = new ResizeObserver(look);
    watch.observe(box.current!);
    return () => watch.disconnect();
  }, []);
  useLayoutEffect(() => {
    const el = box.current!;
    const tab = el.querySelector('[aria-selected=true]')?.getBoundingClientRect();
    if (!tab) return;
    const { left, right } = el.getBoundingClientRect();
    if (tab.right > right - 60) el.scrollLeft += tab.right - right + 60;
    if (tab.left < left + 60) el.scrollLeft -= left + 60 - tab.left;
  }, [active]);
  const arrow = (by: -1 | 1) => (
    <button
      type="button"
      tabIndex={-1} // the arrow keys move through the tabs
      aria-label={by < 0 ? 'Scroll projects left' : 'Scroll projects right'}
      onClick={() => box.current?.scrollBy({ left: by * 260, behavior: behavior() })}
      className={cn(
        'absolute top-2 grid size-8 place-items-center rounded-lg text-muted-foreground transition-colors ease-out hover:bg-accent hover:text-foreground',
        by < 0 ? 'left-2' : 'right-2',
      )}
    >
      <Icon name="down" className={cn('size-4', by < 0 ? 'rotate-90' : '-rotate-90')} />
    </button>
  );
  const [l, r] = [more.left ? 56 : 0, more.right ? 56 : 0];
  return (
    <div className="relative before:absolute before:inset-x-0 before:bottom-0 before:border-b before:border-border">
      <TabsList
        ref={box}
        activateOnFocus
        aria-label="Project"
        onScroll={look}
        style={{
          maskImage: `linear-gradient(90deg, transparent ${l * 0.6}px, #000 ${l}px, #000 calc(100% - ${r}px), transparent calc(100% - ${r * 0.6}px))`,
        }}
        className="overflow-x-auto border-b-0 px-6 [scrollbar-width:none] max-sm:gap-5 max-sm:px-4"
      >
        {tabs.map((t) => (
          <TabsTrigger
            key={t.href}
            value={t.href}
            title={t.name}
            className="mb-0 flex max-w-[calc(100%-6rem)] shrink-0 gap-1 transition-colors ease-out focus-visible:-outline-offset-2"
          >
            <span className="truncate">{t.name}</span>{' '}
            <span className="shrink-0 font-normal text-muted-foreground tabular-nums">{t.count}</span>
          </TabsTrigger>
        ))}
      </TabsList>
      {more.left && arrow(-1)}
      {more.right && arrow(1)}
    </div>
  );
}

/** Every finished task, by day, in a tab per project. */
export function CompletedPage({ state }: { state: ServerState }) {
  const { hash } = useUi();
  useCompleted();
  const all = completedOf(state.tasks);
  if (!all.length) {
    return (
      <Empty>
        <Sketch scene="completed" />
        <Title serif>Completed</Title>
        <p className="mt-2 text-muted-foreground">No completed tasks yet.</p>
      </Empty>
    );
  }
  // The project that last finished something comes first.
  const tabs = [
    { href: completedHref(), name: 'All', tasks: all },
    ...[...Map.groupBy(all, projectOf)].map(([name, tasks]) => ({ href: completedHref(name), name, tasks })),
  ];
  const shown = tabs.find((t) => t.href === hash) ?? tabs[0];
  // A new address in the usual way would take the focus from the tab and scroll up.
  const pick = (href: string) => {
    history.replaceState(null, '', href);
    set({ hash: href });
  };
  return (
    <Column>
      <div className="mb-5">
        <Title>Completed</Title>
      </div>
      <Tabs value={shown.href} onValueChange={pick} className={CARD}>
        <ProjectTabs tabs={tabs.map((t) => ({ ...t, count: t.tasks.length }))} active={shown.href} />
        <TabsContent key={shown.href} value={shown.href} tabIndex={-1} className="divide-y outline-none">
          {[...Map.groupBy(shown.tasks, (t) => dayOf(t.done_at!))].map(([day, tasks]) => (
            <section key={day} className="p-2">
              <h2 className="px-4 pt-2 pb-1 text-xs font-label text-muted-foreground max-sm:px-2">{day}</h2>
              {tasks.map((t) => <Row key={t.id} task={t} />)}
            </section>
          ))}
        </TabsContent>
      </Tabs>
    </Column>
  );
}

const EASE = { duration: 260, easing: 'cubic-bezier(.22,1,.36,1)' };

/** The last few, at the bottom of the queue page. */
export function RecentlyCompleted({ state }: { state: ServerState }) {
  const [open, setOpen] = useState(false);
  useCompleted(open);
  const section = useRef<HTMLElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const tasks = completedOf(state.tasks).slice(0, FEW);
  if (!tasks.length) return null;

  /** The page above slides to its new place instead of jumping. */
  function toggle() {
    const moving = [section.current!.previousElementSibling, button.current].filter((x) => x !== null);
    const was = moving.map((x) => x.getBoundingClientRect().top);
    flushSync(() => setOpen(!open));
    if (!calm()) {
      moving.forEach((x, n) => {
        const by = was[n] - x.getBoundingClientRect().top;
        if (by) x.animate([{ transform: `translateY(${by}px)` }, { transform: 'none' }], EASE);
      });
      list.current?.animate([{ opacity: 0, transform: 'translateY(12px)' }, { opacity: 1, transform: 'none' }], EASE);
    }
    if (list.current) reveal(button.current!, list.current);
  }

  return (
    <section
      ref={section}
      aria-label="Completed tasks"
      className="mx-auto mt-auto w-full max-w-page px-6 pb-7 max-sm:px-3"
    >
      <button
        ref={button}
        type="button"
        aria-expanded={open}
        aria-controls={open ? 'completed-list' : undefined}
        onClick={toggle}
        className={cn(MORE, 'group')}
      >
        Completed
        <Icon name="down" className="size-4 transition-transform group-aria-expanded:rotate-180" />
      </button>
      {open && (
        <div ref={list} id="completed-list" className="pt-3">
          <div className={cn(CARD, 'p-2')}>
            {tasks.map((t) => (
              <Row key={t.id} task={t} />
            ))}
          </div>
          <a href={completedHref()} className={cn(MORE, 'mt-3')}>
            Show all
          </a>
        </div>
      )}
    </section>
  );
}
