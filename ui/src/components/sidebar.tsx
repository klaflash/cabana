import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { elsewhere, type ServerState, type Task } from '@/api';
import { searchProject } from '@/components/bar';
import { Chevron, Icon, type IconName, Mark } from '@/components/icons';
import { type Pose, Robot } from '@/components/robot';
import { SidebarSketch } from '@/components/sketch';
import { External } from '@/components/text';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Wordmark } from '@/components/wordmark';
import { age, FORGE, isOver, projectOf, TONE } from '@/format';
import { cn } from '@/lib/utils';
import { byLook, lookOf, partsOf, type Tab, tabOf, TABS, tagOf, tonesOf, totalsOf, waitingOn } from '@/sidebar';
import { byId, completedHref, fold, getUi, onCompleted, onLinks, onQueue, set, taskId, useUi } from '@/state';

const ROW =
  'group dock-row flex min-h-10 w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left font-book hover:bg-sidebar-accent/65 aria-[current]:bg-sidebar-accent aria-[current]:font-medium aria-[current]:text-sidebar-accent-foreground';
const SMALL =
  'grid size-8 shrink-0 place-items-center rounded-lg text-muted-foreground hover:bg-sidebar-accent/65 hover:text-foreground';

/** Hidden while the dock is closed. */
const FADE = 'transition-opacity delay-80 ease-out rail:opacity-0 rail:transition-none';

/** What the logo shows. The first that applies wins. */
function poseOf({ server, lost, reaction }: ReturnType<typeof getUi>): Pose {
  if (lost) return server?.update.running ? 'progress-bar' : 'offline';
  if (reaction?.pose === 'waking') return 'waking';
  if (server?.runner.error) return 'error';
  if (reaction) return reaction.pose;
  const tasks = server?.tasks.filter((t) => !isOver(t)) ?? [];
  if (waitingOn(tasks)) return 'attention';
  return tasks.some((t) => tonesOf(t).has('work')) ? 'thinking' : 'idle';
}

function SidebarHeader() {
  const ui = useUi();
  return (
    <header className="flex shrink-0 px-2.5 py-2 [@media(max-height:580px)]:py-0.5">
      {/* The Queue link below does the same from the keyboard. */}
      <a href="#queue" tabIndex={-1} className="flex items-center gap-3 rounded-lg px-2.5 py-1.5">
        <Robot className="h-7.5 shrink-0" pose={poseOf(ui)} turn={ui.reaction?.turn} />
        <Wordmark className={cn('h-6', FADE)} />
      </a>
    </header>
  );
}

function Totals({ of, titled }: { of: ReturnType<typeof totalsOf>; titled?: boolean }) {
  return of.map(({ icon, tone, n, label }) => (
    <span key={tone} className={cn('flex items-center gap-0.75', TONE[tone])} title={titled ? label : undefined}>
      <Mark name={icon} className="size-3.25" />
      {n}
    </span>
  ));
}

/** Every unfinished task by color, in the closed dock. */
function RailSummary({ tasks }: { tasks: Task[] }) {
  const totals = totalsOf(tasks, 'idle, waiting or not started');
  if (!totals.length) return null;
  return (
    <div
      role="img"
      aria-label={['All projects', ...totals.map((t) => t.label)].join(', ')}
      className="rail-summary"
    >
      <Totals of={totals} />
    </div>
  );
}

function Feature({ t }: { t: Task }) {
  const { icon, tone } = lookOf(t);
  const saved = tabOf(t) === 'backlog';
  const parts = partsOf(t);
  const tag = tagOf(t);
  return (
    <a
      href={`#task/${t.id}`}
      aria-current={taskId() === t.id ? 'page' : undefined}
      aria-label={saved ? [t.name, 'not started', tag && tag.toLowerCase()].filter(Boolean).join(', ') : undefined}
      title={t.status === 'finished' ? `${t.title} · Open the Finished card and choose Mark done to close this task.` : t.title}
      className={cn('sidebar-task', saved && 'min-h-10.5 py-2.5')}
    >
      <Mark name={icon} className={cn('mt-0.75', TONE[tone])} />
      <span className="line-clamp-2">{t.name}</span>
      {t.working_since && (
        <span className="pt-px text-sm/5 font-normal text-muted-foreground tabular-nums">
          {age(t.working_since).replace('now', '<1m')}
        </span>
      )}
      {saved && tag && <span className="pt-px text-sm/5 font-normal whitespace-nowrap text-muted-foreground">{tag}</span>}
      {!saved && (
        <span className="col-start-2 -col-end-1 text-sm/5 font-normal text-muted-foreground">
          {parts.map((p, n) => (
            <span key={n}>
              {n > 0 && ' · '}
              <span className={TONE[p.tone]}>{p.text}</span>
            </span>
          ))}
        </span>
      )}
    </a>
  );
}

type Repo = ServerState['repos'][string];

function Project({ name, tasks, tab, repo }: { name: string; tasks: Task[]; tab: Tab; repo?: Repo }) {
  const key = `${tab}/${name}`;
  const open = !useUi().shut.has(key);
  const totals = totalsOf(tasks, tab === 'backlog' ? 'not started' : undefined);
  const count = `${name}, ${tasks.length} ${tab === 'backlog' ? 'saved' : tab} ${tasks.length === 1 ? 'task' : 'tasks'}`;
  const { project } = tasks[0]; // empty for "No project"
  return (
    <Collapsible open={open} onOpenChange={() => fold(key)} className="not-first:mt-5">
      <h3 data-row className="group/project mb-1 flex items-center gap-0.5">
        <CollapsibleTrigger
          aria-label={open ? count : [count, ...totals.map((t) => t.label)].join(', ')}
          className="group flex flex-1 items-center gap-2 rounded-lg py-1.5 px-1.5 text-left text-lg/6 font-semibold wrap-anywhere hover:bg-sidebar-accent/65"
        >
          <Chevron />
          <span className={project ? undefined : 'text-muted-foreground'}>{name}</span>
          {/* Open, the tasks below say it themselves. */}
          {!open && (
            <span className="ml-auto flex gap-2 text-xs/5 font-label tabular-nums">
              <Totals of={totals} titled />
            </span>
          )}
        </CollapsibleTrigger>
        <button
          type="button"
          aria-label={`Search ${name}`}
          title={project ? `Show every task in ${name}` : 'Show every task without a project'}
          onMouseDown={(e) => e.preventDefault()} // closing the search must not bring the focus back here
          onClick={() => searchProject(project)}
          className={cn(
            SMALL,
            '[@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover/project:opacity-100 [@media(hover:hover)]:group-has-focus-visible/project:opacity-100',
          )}
        >
          <Icon name="search" />
        </button>
        {repo ? (
          <External href={repo.url} aria-label={`Open ${name} on ${FORGE[repo.forge]}`} title={`Open on ${FORGE[repo.forge]}`} className={SMALL}>
            <Icon name={repo.forge} />
          </External>
        ) : (
          // The row's own button does the same from the keyboard.
          <span aria-hidden className="grid size-8 shrink-0 cursor-pointer place-items-center" onClick={() => fold(key)}>
            <Icon name={project ? 'folder' : 'unfiled'} tone="mute" />
          </span>
        )}
      </h3>
      <CollapsibleContent>
        {tasks.map((t) => (
          <Feature key={t.id} t={t} />
        ))}
      </CollapsibleContent>
    </Collapsible>
  );
}

/** The unfinished tasks of one tab, by project. */
function Tasks({ state }: { state: ServerState }) {
  const [tab, setTab] = useState<Tab>('active');
  const list = useRef<HTMLDivElement>(null);
  const order = byLook(state.items);
  const byTab = Map.groupBy(state.tasks.filter((t) => !isOver(t)), tabOf);
  const shown = (byTab.get(tab) ?? []).sort(order);
  // The project of the most urgent task comes first.
  const groups = [...Map.groupBy(shown, projectOf)];
  const id = taskId();

  // The tab follows the task you open. Later it follows that task only from its own tab.
  const task = state.tasks.find((t) => t.id === id);
  const its = task && !isOver(task) ? tabOf(task) : undefined;
  const last = useRef<{ id: number | null; its?: Tab }>({ id: null });
  useLayoutEffect(() => {
    const { id: before, its: was } = last.current;
    last.current = { id, its };
    if (its && (id !== before || !was || tab === was)) setTab(its);
  }, [id, its]);

  // Keeps the open task in view, also when the window or the tab changes.
  useEffect(() => {
    const box = list.current!;
    const reveal = () => {
      const row = box.querySelector<HTMLElement>('a[aria-current]');
      if (!row?.offsetHeight) return;
      const [a, b] = [box.getBoundingClientRect(), row.getBoundingClientRect()];
      if (b.bottom > a.bottom || b.top < a.top) box.scrollTop += b.top - a.top - (a.height - b.height) / 2;
    };
    const watch = new ResizeObserver(reveal);
    watch.observe(box);
    reveal();
    return () => watch.disconnect();
  }, [tab, id]);

  return (
    <>
      <div
        role="group"
        data-row
        aria-label="Tasks by project"
        className={cn('mt-3 mr-4 ml-5 flex shrink-0 items-center justify-between gap-1.5 border-b border-sidebar-border max-[354px]:mx-2.5 rail-short:hidden [@media(max-height:580px)]:mt-1', FADE)}
      >
        {TABS.map(([value, label]) => (
          <button
            key={value}
            type="button"
            aria-label={label}
            aria-describedby={`count-${value}`}
            aria-pressed={tab === value}
            onClick={() => {
              setTab(value);
              list.current!.scrollTop = 0;
            }}
            className="-mb-px border-b-2 border-transparent py-3 text-sm/5 font-label text-muted-foreground hover:text-foreground aria-pressed:border-current aria-pressed:text-foreground"
          >
            {label} <span id={`count-${value}`} className="text-2xs font-normal text-muted-foreground tabular-nums">{byTab.get(value)?.length ?? 0}</span>
          </button>
        ))}
        {state.hosted ? (
          <a href={state.hosted.add_project} title="Add project" aria-label="Add project" className={cn(SMALL, '-mr-1.5')}>
            <Icon name="plus" />
          </a>
        ) : !elsewhere && (
          <button
            type="button"
            title="Add project"
            aria-label="Add project"
            aria-haspopup="dialog"
            onClick={() => openDialog('project')}
            className={cn(SMALL, '-mr-1.5')}
          >
            <Icon name="plus" />
          </button>
        )}
      </div>
      <div
        ref={list}
        data-tasks
        className={cn('flex-1 scroll-p-2 overflow-y-auto overscroll-contain px-2.5 pt-3 pb-5 rail-short:hidden [@media(max-height:340px)]:flex-none', FADE)}
      >
        {groups.map(([name, tasks]) => (
          <Project key={`${tab}/${name}`} name={name} tasks={tasks} tab={tab} repo={state.repos[name]} />
        ))}
        {!groups.length && (
          <div className="my-6 text-center text-muted-foreground">
            <SidebarSketch key={tab} tab={tab} />
            <p>No {tab === 'backlog' ? 'saved' : tab} tasks</p>
          </div>
        )}
      </div>
    </>
  );
}

function openDialog(kind: 'project' | 'settings'): void {
  if (getUi().menu) byId('menu')?.focus(); // the row hides with the menu, so return here
  set({ menu: false, dialog: { kind } });
}

const Page = ({ href, icon, on, label, children }: { href: string; icon: IconName; on: boolean; label: string; children?: ReactNode }) => (
  <a className={cn(ROW, 'relative')} href={href} aria-current={on ? 'page' : undefined}>
    <Icon name={icon} />
    <span className={FADE}>{label}</span>
    {children}
  </a>
);

const COUNT = 'text-need tabular-nums group-aria-[current]:text-[color-mix(in_srgb,var(--need)_80%,var(--foreground))]';

export function Sidebar({ state }: { state: ServerState | null }) {
  const { menu } = useUi();
  const waiting = state && waitingOn(state.tasks);
  return (
    <aside
      id="side"
      className={cn(
        'overflow-clip border-r border-sidebar-border bg-sidebar text-sidebar-foreground',
        'dock:relative dock:z-10 dock:w-[300px] dock:transition-[width,box-shadow] dock:delay-80 dock:duration-200 dock:ease-out dock:shadow-popover dock:not-hover:not-has-focus-visible:w-[60px] dock:not-hover:not-has-focus-visible:shadow-none dock:not-hover:not-has-focus-visible:delay-0',
        'max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:z-10 max-md:w-[min(300px,85vw)]',
        menu ? 'max-md:shadow-[0_0_0_100vw_var(--overlay)]' : 'max-md:invisible max-md:-translate-x-full',
      )}
    >
      {state && (
        <div className="flex h-full flex-col rail-short:overflow-y-auto dock:w-[299px] [@media(max-height:340px)]:overflow-y-auto">
          <SidebarHeader />
          <nav className="shrink-0 px-2.5">
            <Page href="#queue" icon="queue" on={onQueue()} label="Queue">
              {!!waiting && (
                <>
                  <span aria-hidden="true" className={cn('absolute top-0 left-7 hidden text-2xs/4 rail:block', COUNT)}>
                    {waiting}
                  </span>
                  <span className={cn('ml-auto pr-1 text-sm', COUNT)}>{waiting}</span>
                </>
              )}
            </Page>
            <Page href={completedHref()} icon="completed" on={onCompleted()} label="Completed" />
            <Page href="#links" icon="link" on={onLinks()} label="Links" />
          </nav>
          <RailSummary tasks={state.tasks} />
          <Tasks state={state} />
          <div className="relative shrink-0 px-2.5 pt-2.25 pb-2.5 before:absolute before:top-0 before:right-4 before:left-5 before:h-px before:bg-sidebar-border rail:before:right-auto rail:before:left-2.5 rail:before:w-10 rail-short:mt-auto [@media(max-height:580px)]:py-1">
            <button type="button" className={ROW} aria-haspopup="dialog" onClick={() => openDialog('settings')}>
              <Icon name="models" />
              <span className={FADE}>Settings</span>
            </button>
            {state.hosted && <Page href={state.hosted.account} icon="account" on={false} label="Account" />}
          </div>
        </div>
      )}
    </aside>
  );
}
