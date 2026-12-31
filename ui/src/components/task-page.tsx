import { Menu } from '@base-ui/react/menu';
import type { ReactNode } from 'react';
import type { Detail, Doing, Item, ServerState, Step, Task } from '@/api';
import { Card } from '@/components/card';
import { Chevron, Icon } from '@/components/icons';
import { LinkRow, useCopy } from '@/components/links-page';
import { MessageBox } from '@/components/message-box';
import { ModelName } from '@/components/model-name';
import { LeadPicker } from '@/components/model-picker';
import { LastAnswer, PastCard } from '@/components/past-card';
import { Points } from '@/components/points';
import { Handoff } from '@/components/sketch';
import { Working } from '@/components/working';
import { Column, Empty, External, Md, StepName, Sub, Tag, Title } from '@/components/text';
import { Button, buttonVariants } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { ITEM, POPUP, Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { age, agentLineOf, clockTime, doingLine, dollars, grouped, isOver, labelOf, lineOf, partCount, projectOf, roundsOf, standardsOf, stateOf, STATUS, stepCount, stepLine, stepTime, totalOf, worked } from '@/format';
import { cn } from '@/lib/utils';
import { endHandoff, getUi, set, task, toggled, useUi } from '@/state';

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

/** Unfolds under the status line: the whole command, and what came just before. */
function DoingNow({ x }: { x: Doing }) {
  const block = 'max-h-40 overflow-auto rounded-lg bg-field px-3 py-2 font-mono text-xs/5 whitespace-pre-wrap wrap-anywhere text-foreground';
  return (
    <div className="flex flex-col gap-2">
      {x.role && <span className="font-semibold">{x.role}</span>}
      {x.command && <pre className={block}>{x.command}</pre>}
      {x.recent.length > 0 && (
        <div className="flex flex-col gap-1 text-muted-foreground">
          <span>Before that</span>
          {x.recent.map((r, n) => (
            <p key={n} className={cn('line-clamp-3 wrap-anywhere', r.command && 'font-mono text-xs/5')}>
              {r.text}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

const closeChat = (t: Task, d: Detail) => set({ dialog: { kind: 'close', task: t.id, working: d.working } });
const cancelTask = (t: Task, d: Detail) =>
  set({ dialog: { kind: 'cancel', task: t.id, working: d.working, pr: !!d.pr_url } });

function ReviewMenu({ t, d, commit }: { t: Task; d: Detail; commit: string }) {
  const { copied, copy } = useCopy();
  const off = useUi().busy.has(`T${t.id}`) || t.line === 'Starting';
  const item = cn(ITEM, 'focus-visible:outline-solid focus-visible:-outline-offset-2');
  return (
    <Menu.Root>
      <Menu.Trigger
        aria-label="More task actions"
        title="More task actions"
        className={cn(buttonVariants({ variant: 'ghost' }), '-my-2.5 flex size-10 items-center justify-center aria-expanded:bg-accent')}
      >
        <Icon name="more" />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner align="end" sideOffset={6} className="z-50">
          <Menu.Popup className={cn(POPUP, 'max-h-(--available-height) w-64 max-w-(--available-width) overflow-y-auto')}>
            <Sub className="px-2.5 py-2 text-sm">Commit {commit}</Sub>
            <Menu.Separator className="m-1 border-t" />
            {d.chat_url && (
              <Menu.LinkItem className={item} href={d.chat_url} target={t.cloud ? '_blank' : undefined} rel="noreferrer" closeOnClick>
                {t.cloud ? 'Open in Cursor' : 'Open in Orchestrator'}
              </Menu.LinkItem>
            )}
            {d.chat_path && (
              <Menu.Item className={item} closeOnClick={false} onClick={() => void copy(d.chat_path!)}>
                {copied ? 'Copied' : 'Copy chat path'}
              </Menu.Item>
            )}
            {d.chat === 'open' && (
              <Menu.Item className={item} disabled={off} onClick={() => closeChat(t, d)}>Close chat</Menu.Item>
            )}
            {!isOver(t) && d.chat && !d.merged && (
              <>
                <Menu.Separator className="m-1 border-t" />
                <Menu.Item className={cn(item, 'text-destructive')} disabled={off} onClick={() => cancelTask(t, d)}>
                  Cancel task
                </Menu.Item>
              </>
            )}
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  );
}

function Acts({ t, d, items, state }: { t: Task; d: Detail; items: Item[]; state: ServerState }) {
  const { projects } = state;
  const standards = standardsOf(state, t.project, d.workflow);
  const busy = useUi().busy.has(`T${t.id}`);
  const { copied, copy } = useCopy();
  const done = isOver(t);
  const starting = t.line === 'Starting';
  const off = busy || starting;
  // A stopped or reminder card has its own Resume button.
  const canResume =
    (d.chat === 'closed' || (d.chat && (['Idle', 'Stopped'].includes(t.line) || PR_LINES.includes(t.line)))) &&
    !items.some((i) => ['stopped', 'reminder'].includes(i.kind) && !i.ready && !i.reply);
  // Under a card these must not compete with its own buttons.
  const under = items.length > 0;
  const inMenu = items.some((i) => i.push);
  const variant = under ? 'quiet' : 'outline';
  const link = cn(buttonVariants({ variant }));
  return (
    <div data-row className={cn('flex flex-wrap items-center', under ? 'ml-auto gap-x-4' : 'mt-4 mb-6.5 gap-2')}>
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
      {t.project && !d.chat && !done && (
        <Button disabled={off} onClick={() => task.start(t.id)}>
          {starting ? 'Starting' : 'Start'}
        </Button>
      )}
      {d.lead && <LeadPicker cloud={t.cloud} lead={d.lead} standards={standards} disabled={off} onChange={(lead) => void task.lead(t.id, lead)} />}
      {canResume && !done && (
        <Button variant={variant} disabled={off} onClick={() => task.resume(t.id)}>
          Resume chat
        </Button>
      )}
      {!inMenu && d.chat === 'open' && (
        <Button
          variant={variant}
          disabled={off}
          onClick={() => closeChat(t, d)}
        >
          Close chat
        </Button>
      )}
      {!inMenu && d.chat_url && t.cloud && (
        <External className={link} href={d.chat_url}>
          Open in Cursor
        </External>
      )}
      {!inMenu && d.chat_url && !t.cloud && (
        <a className={link} href={d.chat_url}>
          Open in Orchestrator
        </a>
      )}
      {!inMenu && d.chat_path && (
        <Button variant={variant} onClick={() => void copy(d.chat_path!)}>
          {copied ? 'Copied' : 'Copy chat path'}
        </Button>
      )}
      {d.pr_url && (
        <External className={link} href={d.pr_url}>
          View PR
        </External>
      )}
      {!done && d.merged && !items.some((i) => i.kind === 'finished') && (
        <Button variant={variant} disabled={off} onClick={() => task.done(t, d)}>
          Mark done
        </Button>
      )}
      {!inMenu && !done && d.chat && !d.merged && (
        <Button
          variant={variant}
          disabled={off}
          onClick={() => cancelTask(t, d)}
        >
          Cancel task
        </Button>
      )}
      {!done && !d.chat && (
        <Button variant={variant} disabled={off} onClick={() => set({ dialog: { kind: 'delete', task: t.id } })}>
          Delete
        </Button>
      )}
      {d.can_revert && (
        <Button variant={variant} disabled={off} onClick={() => set({ dialog: { kind: 'revert', task: t.id } })}>
          Revert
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
      {s.time && (
        <Sub className="text-right max-sm:col-start-2 max-sm:text-left">
          <span
            title={s.name === 'Your approval' ? 'Time it waited for you' : 'Time worked'}
            className="block tabular-nums"
          >
            {stepTime(s.time)}
          </span>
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
  const whole: Step = { name: rows[0].name, state, agent: null, time: null, part: null };
  const line = stepLine(whole, t);
  const words = (s: Step) => {
    const text = stepLine(s, t).text;
    return text ? text[0].toUpperCase() + text.slice(1) : 'Lead, between the parts';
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
    <Column>
      {items.map((i) => (
        <Card key={i.id} item={i} page menu={i.push && <ReviewMenu t={t} d={d} commit={i.push.commit} />} />
      ))}
      {!items.length && (
        <>
          {handoff === id && <Handoff onEnd={endHandoff} />}
          <Sub className="mb-1.5 text-sm/5">
            {projectOf(t)} / T{id}
          </Sub>
          <Title>{t.name}</Title>
        </>
      )}
      <Collapsible
        open={works && flippedSections.has('Doing')}
        onOpenChange={() => set({ flippedSections: toggled(getUi().flippedSections, 'Doing') })}
        className={cn(
          'flex flex-wrap items-center gap-x-3.5 gap-y-1 text-sm/5',
          items.length ? 'mt-5 border-t py-3.5' : 'mt-2.25',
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
          !items.length && (
            <Tag tone={tone} icon={icon}>
              {lineOf(t)}
            </Tag>
          )
        )}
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
        {t.cloud && (
          <Mute>
            <span title="Runs on Cursor’s servers" className="inline-flex items-center gap-1.5">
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
        {d.workflow && (
          <Mute title="Task workflow">
            {labelOf(state, d.workflow)}, {d.workflow_by === 'user' ? 'your choice' : 'lead’s choice'}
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
      {d.kept && <p className="mb-5.5 max-w-reading text-sm/5 wrap-anywhere text-muted-foreground">{d.kept}</p>}
      {last && <LastAnswer card={last} />}
      <MessageBox t={t} d={d} items={items} />
      {d.summary && (
        <Section name="Summary">
          <Md html={d.summary} />
        </Section>
      )}
      {over && decisions}
      {(d.body || t.title !== t.name) && (
        <Section name="Original brief" closed={!!d.summary || items.length > 0}>
          {t.title !== t.name && <p className="max-w-reading font-serif text-read wrap-anywhere">{t.title}</p>}
          {d.body && <Md html={d.body} className="not-first:mt-3.75" />}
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
