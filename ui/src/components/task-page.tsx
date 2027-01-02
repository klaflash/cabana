import { Menu } from '@base-ui/react/menu';
import { type ReactNode, useRef } from 'react';
import { flushSync } from 'react-dom';
import type { Detail, Doing, Item, ServerState, Step, Task } from '@/api';
import { aboutWorkflow, fitsProject } from '@/components/bar';
import { Card } from '@/components/card';
import { CodeBlock, CopyButton, useCopy } from '@/components/copy-code';
import { Attach, FileTags, NOT_IN_CLOUD, useFiles } from '@/components/files';
import { Chevron, Icon, Mark } from '@/components/icons';
import { LimitNotice } from '@/components/limit-notice';
import { LinkRow } from '@/components/links-page';
import { MessageBox } from '@/components/message-box';
import { ModelName } from '@/components/model-name';
import { LeadPicker } from '@/components/model-picker';
import { LastAnswer, PastCard } from '@/components/past-card';
import { Points } from '@/components/points';
import { Handoff } from '@/components/sketch';
import { Working } from '@/components/working';
import { Column, Empty, Md, StepName, Sub, Tag, Title } from '@/components/text';
import { Button, buttonVariants } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { ITEM, ItemNote, POPUP, Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { WorkflowName } from '@/components/workflow-name';
import { age, agentLineOf, clockTime, doingLine, dollars, grouped, isOver, labelOf, lineOf, partCount, projectOf, roundsOf, standardsOf, stateOf, STATUS, stepCount, stepLine, stepTime, totalOf, worked } from '@/format';
import { controlKey } from '@/lib/control-key';
import { useGrow } from '@/lib/use-grow';
import { cn } from '@/lib/utils';
import { tagOf } from '@/sidebar';
import { addingTo, briefKey, byId, endEdit, endHandoff, filesOf, getUi, set, setEdit, startEdit, task, toggled, useUi } from '@/state';
import { whenText } from '@/when';

// Lines a task shows while its pull request is what is left.
const PR_LINES = [
  'PR open',
  'PR checks running',
  'PR checks failed',
  'PR conflicts',
  'PR closed',
  'Ready to merge',
  'Needs approval',
  'Pipeline running',
  'Waiting for checks',
];
const Mute = (props: React.ComponentProps<'span'>) => <span className="text-muted-foreground" {...props} />;

function Section({ name, count, closed = false, children }: { name: string; count?: number | string; closed?: boolean; children: ReactNode }) {
  const { flippedSections } = useUi();
  const key = `${name} ${closed}`; // a section can start open on one task and closed on another
  return (
    <Collapsible
      open={flippedSections.has(key) === closed}
      onOpenChange={() => set({ flippedSections: toggled(getUi().flippedSections, key) })}
      className="border-t"
    >
      <h2>
        <CollapsibleTrigger className="group flex w-full items-center gap-2.5 rounded-lg py-4.5 text-left text-lg/6 font-bold">
          <Chevron />
          {name} {count !== undefined && <span className="text-sm/5 font-normal text-muted-foreground">{count}</span>}
        </CollapsibleTrigger>
      </h2>
      <CollapsibleContent className="pb-8">{children}</CollapsibleContent>
    </Collapsible>
  );
}

const Command = ({ text }: { text: string }) => (
  <CodeBlock
    text={text}
    label="Copy command"
    className="rounded-lg bg-field py-2 pr-1 pl-3 text-foreground"
    codeClassName="max-h-36 overflow-auto text-xs/5"
  />
);

/** Unfolds under the status line: the whole command, and what came just before. */
function DoingNow({ x }: { x: Doing }) {
  return (
    <div className="flex flex-col gap-2">
      {x.role && <span className="font-semibold">{x.role}</span>}
      {x.command && <Command text={x.command} />}
      {x.recent.length > 0 && (
        <div className="flex flex-col gap-1 text-muted-foreground">
          <span>Before that</span>
          {x.recent.map((r, n) =>
            r.line ? (
              <Collapsible key={`${n} ${r.text}`}>
                <CollapsibleTrigger title="Show the command" className="group flex items-center gap-2 rounded-lg text-left">
                  <span className="wrap-anywhere">{r.line}</span>
                  <Chevron />
                </CollapsibleTrigger>
                <CollapsibleContent className="py-1.5">
                  <Command text={r.text} />
                </CollapsibleContent>
              </Collapsible>
            ) : (
              <p key={n} className="line-clamp-3 wrap-anywhere">
                {r.text}
              </p>
            ),
          )}
        </div>
      )}
    </div>
  );
}

const closeChat = (t: Task, d: Detail) => set({ dialog: { kind: 'close', task: t.id, working: d.working } });
const cancelTask = (t: Task, d: Detail) =>
  set({ dialog: { kind: 'cancel', task: t.id, working: d.working, pr: !!d.pr_url } });

function TaskMenu({ t, d, commit, pr, workflow }: { t: Task; d: Detail; commit?: string; pr?: string; workflow?: string }) {
  const { copied, copy } = useCopy();
  const { busy, server } = useUi();
  const label = server?.cloud_agent.label;
  const off = busy.has(`T${t.id}`) || t.line === 'Starting';
  const done = isOver(t);
  const cancel = !done && d.chat && !d.merged;
  const remove = !done && !d.chat;
  const actions = workflow || d.chat_url || d.chat_path || pr || d.chat === 'open';
  const destructive = cancel || remove || d.can_revert;
  if (!actions && !destructive && !commit) return null;
  const item = cn(ITEM, 'focus-visible:outline-solid focus-visible:-outline-offset-2');
  const danger = cn(item, 'text-destructive');
  return (
    <Menu.Root>
      <Menu.Trigger
        data-up
        aria-label="More task actions"
        title="More task actions"
        className={cn(buttonVariants({ variant: 'ghost' }), '-my-2.5 flex size-10 items-center justify-center aria-expanded:bg-accent')}
      >
        <Icon name="more" />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner align="end" sideOffset={6} className="z-50">
          <Menu.Popup className={cn(POPUP, 'max-h-(--available-height) w-64 max-w-(--available-width) overflow-y-auto')}>
            {commit && <Sub className="px-2.5 py-2 text-sm">Commit {commit}</Sub>}
            {commit && actions && <Menu.Separator className="m-1 border-t" />}
            {workflow && (
              <Menu.Item className={item} onClick={() => set({ dialog: { kind: 'settings', at: 'Workflows', workflow } })}>
                View workflow steps
              </Menu.Item>
            )}
            {d.chat_url && (
              <Menu.LinkItem className={item} href={d.chat_url} target="_blank" rel="noreferrer" closeOnClick>
                Open in {label}
              </Menu.LinkItem>
            )}
            {d.chat_path && (
              <Menu.Item className={item} closeOnClick={false} onClick={() => void copy(d.chat_path!)}>
                {copied ? 'Copied' : 'Copy chat path'}
              </Menu.Item>
            )}
            {pr && (
              <Menu.LinkItem className={item} href={pr} target="_blank" rel="noreferrer" closeOnClick>
                View PR
              </Menu.LinkItem>
            )}
            {d.chat === 'open' && (
              <Menu.Item className={item} disabled={off} onClick={() => closeChat(t, d)}>Close chat</Menu.Item>
            )}
            {(actions || commit) && destructive && <Menu.Separator className="m-1 border-t" />}
            {cancel && (
              <Menu.Item className={danger} disabled={off} onClick={() => cancelTask(t, d)}>Cancel task</Menu.Item>
            )}
            {remove && (
              <Menu.Item className={danger} disabled={off} onClick={() => set({ dialog: { kind: 'delete', task: t.id } })}>
                Delete
              </Menu.Item>
            )}
            {d.can_revert && (
              <Menu.Item className={danger} disabled={off} onClick={() => set({ dialog: { kind: 'revert', task: t.id } })}>
                Revert
              </Menu.Item>
            )}
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  );
}

/** The workflow of a task that has not started. */
function WorkflowPicker({ t, d, state, disabled }: { t: Task; d: Detail; state: ServerState; disabled: boolean }) {
  const auto = 'auto'; // no workflow can have this name
  return (
    <Select
      modal={false}
      disabled={disabled}
      value={d.workflow ?? auto}
      onValueChange={(w) => w && void task.workflow(t.id, w === auto ? null : w)}
    >
      <SelectTrigger
        aria-label="Workflow"
        title={d.workflow ? `${labelOf(state, d.workflow)}, ${d.workflow_by === 'user' ? 'your choice' : 'lead’s choice'}` : undefined}
        className="max-w-52 pl-2.5"
      >
        <Icon name="models" className="size-4" />
        <SelectValue className="truncate">{(w: string) => (w === auto ? 'Auto' : labelOf(state, w))}</SelectValue>
      </SelectTrigger>
      <SelectContent className="max-w-90">
        <SelectItem value={auto} className="py-1.5">
          Auto
          <ItemNote>Let the lead choose</ItemNote>
        </SelectItem>
        {state.workflows.map((w) => (
          <SelectItem key={w.name} value={w.name} disabled={!fitsProject(w, t.project)} className="py-1.5 data-disabled:cursor-default data-disabled:opacity-50">
            {w.label}
            <ItemNote>{aboutWorkflow(w, t.project)}</ItemNote>
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

/** A task can wait for a time or for another task, never both. */
function SchedulePicker({ t, state, disabled }: { t: Task; state: ServerState; disabled: boolean }) {
  const waitsFor = (x?: Task): boolean => !!x && (x.after === t.id || waitsFor(state.tasks.find((y) => y.id === x.after)));
  const others = state.tasks.filter((x) => x.id === t.after || (x.id !== t.id && !isOver(x) && !waitsFor(x)));
  const time = t.at && whenText({ at: t.at, repeats: t.repeats });
  const label = time ? `Starts ${time}` : t.after ? `Starts after T${t.after}` : 'Schedule';
  return (
    <Select
      modal={false}
      disabled={disabled}
      value={t.at ? null : String(t.after ?? 'none')}
      onValueChange={(value: string | null) => {
        if (value === 'time') set({ dialog: { kind: 'at', task: t.id, at: t.at, repeats: t.repeats } });
        else if (value === 'none') void (t.at ? task.at(t.id, null) : task.after(t.id, null));
        else if (value) void task.after(t.id, Number(value));
      }}
    >
      <SelectTrigger
        aria-label="Schedule"
        title={label}
        className="min-h-9.5 max-w-full justify-self-start border-button-border pl-2.75 text-left data-placeholder:text-foreground"
      >
        {t.after ? <Mark name="clock" /> : <Icon name="calendar" className="size-4" />}
        <span>{label}</span>
      </SelectTrigger>
      <SelectContent className="w-76 max-w-(--available-width)">
        <SelectItem value="none">
          <span className="flex h-9 items-center gap-2.5">
            <Icon name="clock" className="size-4" />
            No schedule
          </span>
        </SelectItem>
        <SelectItem value="time">
          <span className="flex h-9 items-center gap-2.5">
            <Icon name="calendar" className="size-4" />
            {time ? 'Change time…' : 'Start at a set time…'}
          </span>
          {time && <ItemNote>{time}</ItemNote>}
        </SelectItem>
        {others.length > 0 && <Sub className="mt-1 border-t px-2.5 pt-2.5 pb-0.5 font-label">Start after</Sub>}
        {others.map((x) => (
          <SelectItem key={x.id} value={`${x.id}`} className="py-1.5">
            {x.name}
            <ItemNote>{[`T${x.id}`, projectOf(x), lineOf(x)].join(', ')}</ItemNote>
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

/** What you asked for. Until the task starts, you can change it. */
function Brief({ t, d }: { t: Task; d: Detail }) {
  const { busy, edits } = useUi();
  const off = busy.has(`T${t.id}`) || t.line === 'Starting';
  const edit = edits[t.id];
  if (d.draft !== null && edit !== undefined) return <BriefEditor t={t} edit={edit} off={off} />;
  return (
    <>
      {(t.title !== t.name || !d.body) && <p className="max-w-reading font-serif text-read wrap-anywhere">{t.title}</p>}
      {d.body && <Md html={d.body} className="not-first:mt-3.75" />}
      {d.draft !== null && (
        <Button
          id="edit-brief"
          variant="outline"
          className="mt-3.75"
          disabled={off}
          onClick={() => {
            flushSync(() => startEdit(t.id, d.draft!, d.files));
            byId('brief')?.focus();
          }}
        >
          Edit
        </Button>
      )}
    </>
  );
}

const FOUND = [
  ['open', 'Open questions'],
  ['decided', 'Decided'],
  ['waits', 'Waits for'],
] as const;

/** What a light scan of the brief found. The brief itself stays as you wrote it. */
function Scan({ scan }: { scan: NonNullable<Detail['scan']> }) {
  const shown = FOUND.filter(([kind]) => scan[kind].length);
  if (!shown.length) return <Mute>No open questions found.</Mute>;
  return (
    <div className="flex max-w-reading flex-col gap-5">
      {shown.map(([kind, name]) => (
        <section key={kind} aria-label={name}>
          <h3 className="mb-1.5 font-label">{name}</h3>
          <ul className="flex list-disc flex-col gap-1.5 pl-5">
            {scan[kind].map((x, n) => (
              <li key={n} className="wrap-anywhere">
                {x.text}
                {x.quote && (
                  <Sub>
                    “{x.quote}” {x.from}
                  </Sub>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

function BriefEditor({ t, edit, off }: { t: Task; edit: string; off: boolean }) {
  const key = briefKey(t.id);
  const box = useRef<HTMLTextAreaElement>(null);
  const give = useFiles(key, box, t.cloud ? NOT_IN_CLOUD : undefined);
  useGrow(box, true, [edit]);
  const stuck = useUi().busy.has(addingTo(key));
  const save = async () => {
    if (!off && edit.trim() && (await task.edit(t.id, edit))) byId('edit-brief')?.focus();
  };
  const end = () => {
    flushSync(() => endEdit(t.id));
    byId('edit-brief')?.focus();
  };
  return (
    <div className="max-w-reading">
      <div
        {...give.drop}
        className={cn(
          'rounded-2xl border border-input bg-field py-2.5 pr-2.5 pl-3.5 focus-within:border-muted-foreground',
          give.over && 'border-work',
        )}
      >
        <FileTags of={key} box={box} className="flex flex-wrap gap-1.5 pb-2" />
        <textarea
          ref={box}
          id="brief"
          aria-label="Task description"
          value={edit}
          disabled={off}
          onChange={(e) => setEdit(t.id, e.target.value)}
          onPaste={give.onPaste}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing || controlKey(e, () => setEdit(t.id, ''))) return;
            if (e.key === 'Escape') e.currentTarget.blur();
            if (e.key === 'Enter' && e.metaKey) {
              e.preventDefault();
              void save();
            }
          }}
          className="block field-sizing-content max-h-120 min-h-30 w-full resize-none outline-none"
        />
        {!t.cloud && (
          <div className="mt-1.5 -ml-1.5 flex">
            <Attach of={key} onClick={() => void give.pick()} />
          </div>
        )}
      </div>
      <div data-row className="mt-2.5 flex gap-2">
        <Button disabled={off || stuck || !edit.trim()} onClick={() => void save()}>
          Save
        </Button>
        <Button variant="outline" disabled={off} onClick={end}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function Acts({ t, d, items, state }: { t: Task; d: Detail; items: Item[]; state: ServerState }) {
  const { projects } = state;
  const standards = standardsOf(state, t.project, d.workflow);
  const ui = useUi();
  const busy = ui.busy.has(`T${t.id}`);
  const edit = d.text === null ? undefined : ui.edits[t.id];
  const key = briefKey(t.id);
  const adding = edit !== undefined && ui.busy.has(addingTo(key));
  const paths = (list: Detail['files']) => list.map((f) => f.path).join('\n');
  const changed = edit !== undefined && (edit !== d.text || adding || paths(filesOf(key)) !== paths(d.files));
  const done = isOver(t);
  const starting = t.line === 'Starting';
  const off = busy || starting;
  // A stopped or reminder card has its own Resume button.
  const canResume =
    (d.chat === 'closed' || (d.chat && (['Idle', 'Stopped'].includes(t.line) || PR_LINES.includes(t.line)))) &&
    !items.some((i) => ['stopped', 'reminder'].includes(i.kind) && !i.ready && !i.reply);
  const waits = t.after !== null || t.at !== null;
  // Under a card these must not compete with its own buttons.
  const under = items.length > 0;
  const variant = under ? 'quiet' : 'outline';
  return (
    <div
      data-row
      className={cn(
        'flex flex-wrap items-center',
        under ? 'ml-auto gap-x-4 empty:hidden' : 'mt-4 mb-6.5 gap-2 empty:mt-0',
        d.text !== null && t.project && !under && 'task-start',
      )}
      data-timed={t.at ? '' : undefined}
    >
      {d.busy && !done && (
        <Button variant={variant} disabled={off} onClick={() => task.stop(t.id)}>
          Stop
        </Button>
      )}
      {t.status === 'undelivered' && (
        <Button disabled={off} onClick={() => task.retry(t.id)}>
          Retry now
        </Button>
      )}
      {t.line === 'Ready to merge' && !items.length && (
        <Button disabled={off} onClick={() => task.merge(t.id)}>
          {busy ? 'Working' : 'Merge'}
        </Button>
      )}
      {!t.project && !done && (
        <Select value={null} onValueChange={(p: string | null) => p && void task.assign(t.id, p)}>
          <SelectTrigger aria-label="Project" disabled={off || !projects.length} className="max-w-52">
            <SelectValue placeholder={projects.length ? 'Choose a project' : 'Add a project first'} className="truncate" />
          </SelectTrigger>
          <SelectContent>
            {projects.map((p) => (
              <SelectItem key={p} value={p}>
                {p}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
      {d.text !== null && t.project && <SchedulePicker t={t} state={state} disabled={off} />}
      {d.text !== null && (
        <div className="task-pickers">
          <WorkflowPicker t={t} d={d} state={state} disabled={off} />
          {d.lead && <LeadPicker cloud={t.cloud} lead={d.lead} standards={standards} disabled={off} onChange={(lead) => void task.lead(t.id, lead)} />}
        </div>
      )}
      {t.project && !d.chat && !done && (
        <div data-row className="ml-auto flex gap-2">
          {!!t.questions && !t.cloud && edit === undefined && (
            <Button
              variant="outline"
              className="h-9.5"
              title="Research these and ask you. Then the task goes back to the backlog."
              disabled={off}
              onClick={() => void task.questions(t.id)}
            >
              Answer questions
            </Button>
          )}
          {/* While you edit, Save is the main button. What you changed must not be left out of the start. */}
          <Button
            data-main
            className="h-9.5"
            variant={edit === undefined && !waits ? 'default' : 'outline'}
            disabled={off || adding || (changed && !edit.trim())}
            onClick={async () => {
              if (changed && !(await task.edit(t.id, edit))) return;
              endEdit(t.id);
              void task.start(t.id);
            }}
          >
            {starting ? 'Starting' : changed ? 'Save and start' : waits ? 'Start now' : 'Start'}
          </Button>
        </div>
      )}
      {canResume && !done && (
        <Button variant={variant} disabled={off} onClick={() => task.resume(t.id)}>
          Resume chat
        </Button>
      )}
      {!done && d.merged && !items.some((i) => i.kind === 'finished') && (
        <Button variant={variant} disabled={off} onClick={() => task.done(t, d)}>
          Mark done
        </Button>
      )}
    </div>
  );
}

const ROW = 'grid grid-cols-[16px_1fr_auto] items-start gap-2.5 py-1.5';
const NARROW = 'max-sm:grid-cols-[16px_1fr] max-sm:gap-y-0.5';

/** `name` stands in for the step's own, for a row inside a split step. */
function StepRow({ s, t, name }: { s: Step; t: Task; name?: string }) {
  const line = stepLine(s, t);
  return (
    <li aria-current={s.state === 'now' && !name ? 'step' : undefined} className={cn(ROW, NARROW)}>
      <Icon name={line.icon} tone={line.tone} className="mt-0.75" />
      <span>
        <StepName step={name ? { ...s, name } : s} says={line.says} />
        {!name && line.text && <Mute> {line.text}</Mute>}
      </span>
      {s.agent && (
        <Sub className="text-right max-sm:col-start-2 max-sm:text-left">
          {s.agent.model}
          <span title="Time worked" className="block tabular-nums">
            {worked(s.agent)}
          </span>
        </Sub>
      )}
      {(s.model || s.time) && (
        <Sub className="text-right max-sm:col-start-2 max-sm:text-left">
          {s.model}
          {s.time && (
            <span
              title={s.name === 'Your approval' ? 'Time it waited for you' : 'Time worked'}
              className="block tabular-nums"
            >
              {stepTime(s.time)}
            </span>
          )}
        </Sub>
      )}
    </li>
  );
}

/** A step that the lead split into parts. It is open while they are built. */
function SplitStep({ rows, t }: { rows: Step[]; t: Task }) {
  const { flippedSections } = useUi();
  const state = stateOf(rows);
  const key = `T${t.id} ${rows[0].name} ${state === 'done'}`;
  const whole: Step = { name: rows[0].name, state, agent: null, time: null, model: null, part: null, note: null };
  const line = stepLine(whole, t);
  const words = (s: Step) => {
    const text = stepLine({ ...s, note: null }, t).text || 'Lead, between the parts';
    return [text[0].toUpperCase() + text.slice(1), s.state !== 'next' && s.note].filter(Boolean).join(', ');
  };
  return (
    <Collapsible
      render={<li aria-current={state === 'now' ? 'step' : undefined} />}
      open={flippedSections.has(key) === (state === 'done')}
      onOpenChange={() => set({ flippedSections: toggled(getUi().flippedSections, key) })}
    >
      <CollapsibleTrigger className={cn(ROW, 'group w-full rounded-lg text-left')}>
        <Icon name={line.icon} tone={line.tone} className="mt-0.75" />
        <span className="flex items-center gap-2">
          <span>
            <StepName step={whole} says={line.says} />
            <Mute>
              {' '}
              {partCount(rows, true)} of {partCount(rows)} parts
            </Mute>
          </span>
          <Chevron />
        </span>
        <Sub>
          <span title="Time on the clock. Parts built at once count once." className="tabular-nums">
            {clockTime(rows)}
          </span>
        </Sub>
      </CollapsibleTrigger>
      <CollapsibleContent className="pl-6.5">
        {roundsOf(rows).map(([round, own]) => (
          <section key={round} aria-label={`Round ${round}`} className="pb-2">
            <Sub className="flex justify-between py-1">
              <span>
                Round {round}
                {partCount(own) > 1 && ', in parallel'}
              </span>
              <span title="Time on the clock" className="tabular-nums">
                {clockTime(own)}
              </span>
            </Sub>
            <ol className="border-l pl-3">
              {own.map((s, n) => (
                <StepRow key={n} s={s} t={t} name={words(s)} />
              ))}
            </ol>
          </section>
        ))}
        <ol>
          {rows
            .filter((s) => !s.part)
            .map((s, n) => (
              <StepRow key={n} s={s} t={t} name={words(s)} />
            ))}
        </ol>
      </CollapsibleContent>
    </Collapsible>
  );
}

export function TaskPage({ id, state }: { id: number; state: ServerState }) {
  const t = state.tasks.find((x) => x.id === id);
  const d = state.detail;
  const { flippedSections, handoff } = useUi();
  if (!t) {
    return (
      <Empty>
        <Title>No task T{id}</Title>
      </Empty>
    );
  }
  if (d?.id !== id) return <Column />; // its stream is connecting
  const { tone, icon } = STATUS[t.status];
  const items = state.items.filter((i) => i.task === id);
  const review = items.find((i) => i.push)?.push;
  const pr = d.pr_url ?? items.find((i) => i.ready)?.ready;
  const inlinePr = pr && items.some((i) => i.conflict === pr || i.approval === pr);
  const setup = d.text !== null && !!t.project && !items.length;
  const scheduled = setup && t.status === 'waiting' && (t.after !== null || t.at !== null);
  const workflow = setup ? state.workflows.find((w) => w.name === d.workflow)?.name : undefined;
  const menu = <TaskMenu t={t} d={d} commit={review?.commit} pr={pr && !inlinePr ? pr : undefined} workflow={workflow} />;
  const wrote = items.filter(
    (i, n) => i.model && items.findIndex((x) => x.model === i.model && x.agent === i.agent) === n,
  );
  // Once it is over, what was decided matters more than how it went.
  const over = isOver(t);
  const first = d.decisions.find((x) => x.card)?.card;
  const last = d.decisions.findLast((x) => x.card?.can_undo)?.card;
  const decisions = d.decisions.length > 0 && (
    <Section name="Decisions" count={d.decisions.length} closed={!over}>
      {d.decisions.map((x) =>
        x.card ? (
          <PastCard key={`${x.card.id} ${over}`} card={x.card} open={over && x.card === first} />
        ) : (
          x.point && <Points key={x.point.code} items={[x.point]} className="my-1.5" />
        ),
      )}
    </Section>
  );
  const works = d.doing.length > 0;
  // A sub-agent's line starts with its role, and the lead's with its step.
  const step = d.steps.find((s) => s.state === 'now' && !s.agent && s.name !== 'Your approval')?.name;
  return (
    <Column className="@container">
      {items.map((i, index) => (
        <Card key={i.id} item={i} page menu={index === 0 && menu} />
      ))}
      {!items.length && (
        <>
          {handoff === id && <Handoff onEnd={endHandoff} />}
          <div className="mb-1.5 flex items-center justify-between gap-3.5">
            <Sub className="text-sm/5 wrap-anywhere">{projectOf(t)} / T{id}</Sub>
            {menu}
          </div>
          <Title>{t.name}</Title>
        </>
      )}
      <Collapsible
        open={works && flippedSections.has('Doing')}
        onOpenChange={() => set({ flippedSections: toggled(getUi().flippedSections, 'Doing') })}
        className={cn(
          'flex flex-wrap items-center gap-x-3.5 gap-y-1 text-sm/5',
          items.length ? 'mt-5 border-t py-3.5' : 'mt-2.25 empty:hidden',
        )}
      >
        {works ? (
          <CollapsibleTrigger title="What it runs right now" className="group flex items-center gap-2 rounded-lg text-left">
            <span className="flex flex-col">
              {d.doing.map((x, n) => (
                <Working key={n}>
                  {!x.role && step && `${step}: `}
                  {!x.role && !x.since ? (agentLineOf(t) ?? lineOf(t)) : doingLine(x)}
                </Working>
              ))}
            </span>
            <Chevron />
          </CollapsibleTrigger>
        ) : t.agent?.status === 'working' || t.working_since ? (
          <span title={t.away ?? undefined}>
            <Working>{agentLineOf(t) ?? lineOf(t)}</Working>
          </span>
        ) : (
          !items.length && !scheduled && (
            <Tag tone={tone} icon={icon}>
              {lineOf(t)}
            </Tag>
          )
        )}
        {tagOf(t) && <Mute>{tagOf(t)}</Mute>}
        {t.done_at && <Mute>{age(t.done_at)}</Mute>}
        {d.waiting && d.waiting !== t.line && items.length > 0 && <Mute>{d.waiting}</Mute>}
        {d.wake_at && (
          <Mute>
            Reminder {new Date(d.wake_at).toLocaleDateString('en', { month: 'short', day: 'numeric' })}
          </Mute>
        )}
        {wrote.map((i) => (
          <Mute key={i.id}>
            <ModelName agent={i.agent} model={i.model!} title="Model that wrote this" />
          </Mute>
        ))}
        {d.chat && d.model && !wrote.some((i) => i.model === d.model && i.agent === d.agent) && (
          <Mute>
            <ModelName agent={d.agent} model={d.model} title="Lead model" />
          </Mute>
        )}
        {t.cloud && !state.hosted && (
          <Mute>
            <span title={`Runs on ${state.cloud_agent.label}’s servers`} className="inline-flex items-center gap-1.5">
              <Icon name="cloud" className="size-3.5" />
              Cloud
            </span>
          </Mute>
        )}
        {(d.automerge !== null || review?.automerge) && (
          <Mute title={d.automerge === null ? 'Project setting' : 'Your choice for this task'}>
            {d.automerge ?? review?.automerge ? 'Automerge' : 'Asks before every push'}
          </Mute>
        )}
        {d.chat && !items.length && <Mute>Chat {d.chat}</Mute>}
        {d.workflow && !setup && (
          <Mute>
            <WorkflowName name={d.workflow} by={d.workflow_by} />
          </Mute>
        )}
        {items.length > 0 && <Acts t={t} d={d} items={items} state={state} />}
        <CollapsibleContent className="flex max-w-reading basis-full flex-col gap-4 py-2.5">
          {d.doing.map((x, n) => (
            <DoingNow key={n} x={x} />
          ))}
        </CollapsibleContent>
      </Collapsible>
      {!items.length && <Acts t={t} d={d} items={items} state={state} />}
      {d.lead && <LimitNotice state={state} lead={d.lead} className="-mt-3 mb-6.5 w-fit max-w-reading" />}
      {d.kept && <p className="mb-5.5 max-w-reading text-sm/5 wrap-anywhere text-muted-foreground">{d.kept}</p>}
      {last && <LastAnswer card={last} />}
      <MessageBox t={t} d={d} items={items} />
      {d.summary && (
        <Section name="Summary">
          <Md html={d.summary} />
        </Section>
      )}
      {over && decisions}
      {(d.body || t.title !== t.name || d.draft !== null) && (
        <Section name="Original brief" closed={(!!d.summary && d.draft === null) || items.length > 0}>
          <Brief t={t} d={d} />
        </Section>
      )}
      {(d.scan || (d.text !== null && t.project && !t.repeats)) && (
        <Section name="Open and decided" closed={d.text === null}>
          {d.scan ? <Scan scan={d.scan} /> : <Mute>Not scanned yet. This happens by itself in the background.</Mute>}
        </Section>
      )}
      {d.steps.length > 0 && (
        <Section name="Steps" count={stepCount(d.steps)} closed={over}>
          <ol>
            {grouped(d.steps).map((s, n) =>
              Array.isArray(s) ? <SplitStep key={n} rows={s} t={t} /> : <StepRow key={n} s={s} t={t} />,
            )}
          </ol>
        </Section>
      )}
      {d.cost && (
        <Section name="Cost" count={totalOf(d.cost)} closed>
          <ul>
            {d.cost.chats.map((c, n) => (
              <li key={n} className="grid grid-cols-[1fr_auto] items-start gap-2.5 py-1.5">
                <span className="min-w-0 wrap-anywhere">
                  {c.role}
                  {c.doing && <Mute> {c.doing}</Mute>}
                  <Sub>{c.model}</Sub>
                </span>
                <span className="text-right tabular-nums">
                  {c.usd === null ? <Mute>Not known</Mute> : dollars(c.usd)}
                </span>
              </li>
            ))}
          </ul>
          <Sub className="mt-2">Estimated at API prices. A subscription is billed differently.</Sub>
        </Section>
      )}
      {d.files.length > 0 && (
        <Section name="Files" count={d.files.length} closed={over}>
          <ul>
            {d.files.map((f) => (
              <li key={f.path} className="flex items-center gap-2.5 py-1.5">
                <Icon name={f.kind} tone="mute" />
                <span title={f.path} className="min-w-0 flex-1 truncate">
                  {f.name}
                </span>
                <CopyButton text={f.path} label="Copy path" />
              </li>
            ))}
          </ul>
        </Section>
      )}
      <Section name="Links" count={d.links.length} closed={over}>
        {d.links.map((l) => (
          <LinkRow key={l.url} {...l} />
        ))}
        <button
          type="button"
          onClick={() => set({ dialog: { kind: 'link', task: id } })}
          className="-mx-2 block w-[calc(100%+16px)] rounded-lg px-2 py-1.75 text-left text-muted-foreground hover:bg-accent"
        >
          Add link
        </button>
      </Section>
      {!over && decisions}
    </Column>
  );
}
