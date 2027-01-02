import { useEffect, useLayoutEffect } from 'react';
import { flushSync } from 'react-dom';
import { elsewhere } from '@/api';
import { followCard, listenToArrows, tabInSidebar, toSidebar } from '@/arrows';
import { Bar } from '@/components/bar';
import { CompletedPage, RecentlyCompleted } from '@/components/completed-page';
import { Dialogs } from '@/components/dialogs';
import { Icon } from '@/components/icons';
import { LinksPage } from '@/components/links-page';
import { Queue } from '@/components/queue';
import { Scoreboard } from '@/components/scoreboard';
import { SetupPage } from '@/components/setup-page';
import { Sidebar } from '@/components/sidebar';
import { Sketch } from '@/components/sketch';
import { TaskPage } from '@/components/task-page';
import { Empty, Title } from '@/components/text';
import { buttonVariants } from '@/components/ui/button';
import { Toaster } from '@/components/ui/sonner';
import { age, isOver } from '@/format';
import { cn } from '@/lib/utils';
import { waitingOn } from '@/sidebar';
import { act, begin, byId, getUi, keyOf, onCompleted, onLinks, onQueue, onSetup, set, showItem, shownOf, taskId, useUi } from '@/state';

const Banner = ({ title, children }: { title: string; children: string }) => (
  <div role="alert" className="flex items-start gap-2.5 border-b bg-card px-6 py-2.5 wrap-anywhere">
    <Icon name="bad" tone="bad" className="mt-0.75" />
    <span>
      <b>{title}</b> {children}
    </span>
  </div>
);

function Banners() {
  const { server, lost, gone } = useUi();
  if (lost && server?.update.running && !server.hosted && !elsewhere) {
    return (
      <Banner title="Updating Cabana.">
        This page reconnects by itself. If it does not within two minutes, run `scripts/setup.sh` in Cabana's folder.
      </Banner>
    );
  }
  if (gone || (lost && !server)) {
    if (server?.hosted) return <Banner title="Disconnected.">This page reconnects by itself.</Banner>;
    if (elsewhere) {
      return <Banner title="Your computer cannot be reached.">It may be asleep, or your phone is not connected to Tailscale. This page reconnects by itself.</Banner>;
    }
    return <Banner title="Disconnected.">Start it with `cabana serve`. This page reconnects by itself.</Banner>;
  }
  if (!server) return null;
  const { error, checked_at } = server.runner;
  const reached = checked_at ? `Last reached ${age(checked_at)} ago. ` : '';
  return (
    <>
      {server.update.error && <Banner title="Cabana is not up to date.">{server.update.error}</Banner>}
      {error && (
        <Banner title="Agents unreachable.">{`${reached}Answers are saved and sent later. ${error}`}</Banner>
      )}
      {server.undelivered.map((u, n) => (
        <Banner key={n} title={`Not delivered to ${u.name}, retrying.`}>
          {u.error}
        </Banner>
      ))}
    </>
  );
}

/** A hosted Cabana has its setup on its own pages, and your phone has none. */
const FirstProject = ({ at }: { at?: string }) => (
  <Empty>
    <Sketch scene="new" />
    <Title serif>No projects yet…</Title>
    <p className="mx-auto mt-2 mb-5 max-w-90 text-muted-foreground">{at ? 'Connect a repository, then describe a task for it. An agent starts on it.' : 'Add one on your computer first.'}</p>
    {at && <a href={at} className={buttonVariants()}>Add project</a>}
  </Empty>
);

/** Shortcuts for the whole page. A text box handles its own Enter and Esc, and arrows.ts the arrow keys. */
function onKey(e: KeyboardEvent): void {
  const ui = getUi();
  const el = e.target as HTMLElement;
  if (e.metaKey && e.key.toLowerCase() === 'k' && !e.shiftKey && !e.altKey && !e.ctrlKey) {
    e.preventDefault();
    if (!ui.dialog) byId('bar')?.focus({ preventScroll: true }); // once open, the bar closes itself
    return;
  }
  if (e.key === 'Escape' && ui.menu && !ui.dialog) {
    set({ menu: false });
    byId('menu')?.focus();
    return;
  }
  if (!ui.server || e.isComposing || ui.dialog || el.tagName === 'TEXTAREA' || el.closest('[role=menu]')) return;
  if (ui.menu && byId('menu')?.offsetWidth) {
    if (e.key === 'Tab' && !e.altKey && !e.ctrlKey && !e.metaKey) tabInSidebar(e);
    return;
  }
  if (!taskId() && !onQueue()) return; // no cards here
  if (e.ctrlKey || e.altKey || (e.metaKey && e.key !== 'Enter')) return;
  const { items } = ui.server;
  const step = { j: 1, k: -1 }[e.key];
  if (step && items.length && !taskId()) {
    e.preventDefault();
    const n = items.findIndex((i) => i.id === ui.open);
    const { id } = items[n < 0 ? 0 : Math.min(items.length - 1, Math.max(0, n + step))];
    el.blur?.();
    flushSync(() => set({ open: id }));
    showItem(id);
    return;
  }
  const card = taskId() ? items.find((x) => x.task === taskId()) : items.find((x) => x.id === ui.open);
  if (!card) return;
  const i = shownOf(card);
  const focused = el.dataset?.option;
  const key = i.options.some((o) => o.key === e.key) ? e.key : e.key === ' ' ? focused : undefined;
  if (key) {
    e.preventDefault();
    act.pick(i, key);
    // So Enter sends the pick, and does not press what had focus.
    if (el.closest('#main')) document.querySelector<HTMLElement>(`#item${i.id} [data-option="${key}"]`)?.focus();
  } else if (e.key === '/' && (i.reply || ['decision', 'push', 'finished'].includes(i.kind))) {
    e.preventDefault();
    act.type(i);
  } else if (e.key === 'Enter' && ui.picks[keyOf(i)] && (e.metaKey || el === document.body || focused)) {
    e.preventDefault();
    void act.answer(i); // Enter never sends an option you did not pick yourself
  }
}

/** In a narrow window the sidebar covers the page, and closes when you follow a link or click away. */
function closeMenu(e: MouseEvent): void {
  const at = e.target as Element;
  if (!getUi().menu || at.closest('#menu')) return;
  if (!at.closest('#side') || at.closest('a')) set({ menu: false });
}

export function App() {
  const { server, lost, hash, menu, dialog } = useUi();
  const id = taskId();
  const waiting = server && waitingOn(server.tasks);
  // The first page, until there is a project to work on.
  const first = onQueue() && (!!server?.hosted || elsewhere) && !!server && !server.projects.length;
  const setup = !server?.hosted && !elsewhere && (onSetup() || (onQueue() && !!server && !server.projects.length));
  const queue = (onQueue() || onSetup()) && !setup && !first;
  const dots = !id && !setup && 'dotted';

  useEffect(() => {
    begin(); // not earlier, because the first message focuses a box that must be on the page
    document.addEventListener('keydown', onKey);
    document.addEventListener('click', closeMenu);
    const deaf = listenToArrows();
    return () => {
      deaf();
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('click', closeMenu);
    };
  }, []);
  useLayoutEffect(followCard, [server]);
  useEffect(() => {
    document.title = waiting ? `(${waiting}) Cabana` : 'Cabana';
  }, [waiting]);

  return (
    <>
      <div
        data-stale={lost || server?.runner.error ? '' : undefined}
        className="group/app grid h-full grid-cols-[300px_1fr] grid-rows-1 max-lg:grid-cols-[244px_1fr] max-md:grid-cols-1 dock:grid-cols-[60px_1fr]"
      >
        <Sidebar state={server} />
        {/* Relative, so hidden labels inside scroll with it instead of making the window longer. */}
        <main id="main" className={cn('relative flex h-full flex-col overflow-y-auto', dots)}>
          <div>
            <Banners />
          </div>
          <header className={cn('@container sticky top-0 z-5 bg-background pt-3 pb-4', dots, server && !server.projects.length && 'md:hidden')}>
            <div
              className={cn(
                'mx-auto flex w-full max-w-page items-start gap-2.5 px-6 max-sm:px-3',
                // Reserve 178px plus a 10px gap on the right until the 758px page fits between two such margins.
                queue && '@max-[1134px]:mr-0 @max-[1134px]:max-w-[946px]',
                queue && 'max-sm:flex-wrap max-sm:gap-y-2', // on a phone the bar is below the counts
                dialog?.kind === 'bar' && 'max-md:mx-auto max-md:max-w-page',
              )}
            >
              <button
                type="button"
                id="menu"
                aria-label="Menu"
                aria-expanded={menu}
                aria-controls="side"
                onClick={toSidebar}
                className={cn(
                  'flex min-h-14.5 shrink-0 items-center p-1 md:hidden',
                  queue && 'max-sm:min-h-8.5',
                  dialog?.kind === 'bar' && 'max-md:hidden', // the open bar needs the room
                )}
              >
                <Icon name="menu" />
              </button>
              <div className={cn('min-h-14.5 flex-1', queue && 'max-sm:order-last max-sm:basis-full')}>{server && server.projects.length > 0 && <Bar state={server} />}</div>
              {server && queue && (
                <Scoreboard
                  tasks={server.tasks.filter((t) => !isOver(t))}
                  className={cn('max-sm:mt-0 max-sm:ml-auto @min-[1134px]:absolute @min-[1134px]:right-6', dialog?.kind === 'bar' && 'max-md:hidden')}
                />
              )}
            </div>
          </header>
          {server && id && <TaskPage key={hash} id={id} state={server} />}
          {server && setup && <SetupPage state={server} />}
          {server && first && <FirstProject at={server.hosted?.add_project} />}
          {server && onLinks() && <LinksPage state={server} />}
          {server && onCompleted() && <CompletedPage state={server} />}
          {server && queue && (
            <>
              <Queue state={server} />
              <RecentlyCompleted state={server} />
            </>
          )}
        </main>
      </div>
      {server && <Dialogs />}
      <Toaster />
    </>
  );
}
