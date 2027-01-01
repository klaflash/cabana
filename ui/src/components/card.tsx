import { Menu } from '@base-ui/react/menu';
import type { ReactNode } from 'react';
import type { Item } from '@/api';
import { Chevron, Icon } from '@/components/icons';
import { DraftBox, Queued, Yours } from '@/components/message-box';
import { Options } from '@/components/options';
import { Pager } from '@/components/pager';
import { CardPoints } from '@/components/points';
import { Checks, PushFacts } from '@/components/push-facts';
import { External, Md, Sub, Tag, Title } from '@/components/text';
import { Selectable } from '@/components/selection';
import { Button, buttonVariants } from '@/components/ui/button';
import { ITEM, ItemNote, POPUP } from '@/components/ui/select';
import { Larger, Visual } from '@/components/visual';
import { age, kindOf, labelOf, projectOf, type Tone } from '@/format';
import { cn } from '@/lib/utils';
import { AgentLogo, ModelName } from '@/components/model-name';
import { WorkflowName } from '@/components/workflow-name';
import { act, answered, type Asked, choice, draftOf, keyOf, partsOf, set, shownOf, turn, useUi } from '@/state';

const QUICK: Partial<Record<Item['kind'], string[]>> = {
  decision: ['Show me a mockup'],
  push: ['Show me how it looks'],
};
const WAITING: Record<NonNullable<Item['waiting']>, [Tone, string]> = {
  sending: ['work', 'Sending'],
  replying: ['work', 'Replying'],
  failed: ['bad', 'Not delivered, retrying'],
};
const link = buttonVariants({ variant: 'outline' });
const PAD = 'px-6 max-sm:px-4';

/** Gives a stopped task to another agent, in a new chat. */
function ContinueOn({ item: i, off }: { item: Item; off: boolean }) {
  const { server } = useUi();
  const agents = Object.entries(i.others);
  if (!agents.length) return null;
  return (
    <Menu.Root modal={false}>
      <Menu.Trigger disabled={off} className={cn(link, 'aria-expanded:bg-accent')}>
        Continue on…
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner align="start" sideOffset={6} className="z-50">
          <Menu.Popup className={cn(POPUP, 'max-h-(--available-height) max-w-(--available-width) overflow-y-auto')}>
            {agents.map(([agent, model]) => (
              <Menu.Item
                key={agent}
                className={cn(ITEM, 'py-1.5')}
                onClick={() => (model ? void act.continueOn(i, agent) : set({ dialog: { kind: 'settings', agent } }))}
              >
                <span className="min-w-0">
                  <span className="flex items-center gap-2.5">
                    <AgentLogo agent={agent} />
                    {server?.agents[agent] ?? agent}
                  </span>
                  <ItemNote>{model || 'Set up its models'}</ItemNote>
                </span>
              </Menu.Item>
            ))}
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  );
}

/** The buttons under a card. */
function Acts({ item: i, page }: { item: Asked; page: boolean }) {
  const ui = useUi();
  const busy = ui.busy.has(i.id);
  const typed = !!draftOf(keyOf(i));
  const review = page && i.push;
  const plain = (label: string, run: () => void, off = false) => (
    <Button key={label} variant="outline" disabled={off || busy} onClick={run}>
      {label}
    </Button>
  );
  const main = (label: string, run: () => void, off = false, why?: string) => (
    <Button
      data-main
      className={review
        ? 'ml-auto max-w-[min(20rem,100%)] text-center whitespace-normal wrap-anywhere @max-[340px]:w-full'
        : 'ml-auto max-sm:w-full max-sm:max-w-none max-sm:text-center'}
      disabled={off || busy}
      title={off ? why : undefined}
      onClick={run}
    >
      {label}
    </Button>
  );
  // The task page has this link at the top.
  const chat = !page && i.chat_url && (
    i.cloud ? (
      <External className={link} href={i.chat_url}>
        Open in Cursor
      </External>
    ) : (
      <a className={link} href={i.chat_url}>
        Open in Orchestrator
      </a>
    )
  );
  const resume = i.has_chat && main(i.pipeline || i.conflict ? 'Ask agent to fix' : 'Resume', () => act.resume(i));
  const dismiss = () => plain('Dismiss', () => act.dismiss(i));
  let buttons: ReactNode;

  const broken = i.conflict ?? i.pipeline;
  if (broken) {
    buttons = (
      <>
        {chat}
        <External className={link} href={broken}>
          {i.conflict ? 'View PR' : 'View pipeline'}
        </External>
        {resume}
      </>
    );
  } else if (i.kind === 'stopped') {
    buttons = (
      <>
        {chat}
        <ContinueOn item={i} off={busy} />
        {resume}
      </>
    );
  } else if (i.ready) {
    buttons = (
      <>
        {dismiss()}
        {chat}
        {!page && (
          <External className={link} href={i.ready}>
            View PR
          </External>
        )}
        {main(busy ? 'Working' : 'Merge', () => act.merge(i))}
      </>
    );
  } else if (i.manual || i.approval) {
    buttons = (
      <>
        {dismiss()}
        {chat}
        <External data-main className={cn(buttonVariants(), 'ml-auto max-sm:w-full max-sm:max-w-none max-sm:text-center')} href={(i.manual ?? i.approval)!}>
          {i.manual ? 'Open pipeline' : 'Open PR'}
        </External>
      </>
    );
  } else if (i.reply) {
    buttons = (
      <>
        {dismiss()}
        {chat}
        {main('Send', () => act.send(i), !typed)}
      </>
    );
  } else if (i.kind === 'reminder') {
    buttons = (
      <>
        {dismiss()}
        {resume}
        {/* The task page has its own Start, which also takes an unsaved edit along. */}
        {i.start && !page && main(busy ? 'Starting' : 'Start', () => act.start(i))}
      </>
    );
  } else {
    const pictured = i.adds || !!i.check || !!i.visual || i.options.some((o) => o.visual);
    const quick = (QUICK[i.kind] ?? []).filter((q) => !(pictured && q.startsWith('Show me')));
    buttons = (
      <>
        {typed ? (
          <>
            {plain('Ask', () => act.ask(i))}
            {i.kind !== 'decision' && plain('Request changes', () => act.changes(i))}
          </>
        ) : (
          quick.map((q) => plain(review ? 'Request preview' : q, () => act.quick(i, q)))
        )}
        {i.kind === 'finished' && main('Mark done', () => act.finish(i))}
        {i.push && chat}
        {review && (
          <div className="flex grow basis-32 flex-wrap items-center justify-end gap-x-4 gap-y-1 text-sm/5 text-muted-foreground @max-[600px]:order-first @max-[600px]:mb-1.5 @max-[600px]:basis-full @max-[600px]:justify-start">
            <Checks push={review} />
          </div>
        )}
        {i.push && main(busy ? 'Working' : approveLabel(i, page), () => act.approve(i), typed, 'Clear your draft to approve')}
        {i.n
          ? plain('Use the recommended answer', () => act.recommended(i))
          : i.kind === 'decision' && main(answerLabel(i), () => act.answer(i))}
      </>
    );
  }
  if (review) {
    return (
      <div className="@container mt-5">
        <div data-row className="flex flex-wrap items-center gap-x-4 gap-y-2 @max-[600px]:gap-x-2">{buttons}</div>
      </div>
    );
  }
  return <div data-row className="mt-5 flex flex-wrap items-center gap-2 px-2">{buttons}</div>;
}

function approveLabel(i: Item, page: boolean): string {
  if (i.push?.pushed) return 'Retry PR';
  if (page && i.push && !i.failed) {
    if (!i.push.local && i.push.before_merge) return 'Push and open PR';
    return i.push.base ? `Merge into ${i.push.base}` : 'Merge';
  }
  if (i.push?.local) return i.failed ? 'Retry merge' : 'Approve and merge';
  if (i.failed) return 'Retry push';
  return i.push?.before_merge ? 'Approve and push' : 'Approve and merge';
}

function answerLabel(i: Item): string {
  const o = i.options.find((x) => x.key === choice(i));
  return o ? `Go with ${o.label}` : 'Answer and continue';
}

/** Under a push request: after enough approvals in a row, its workflow can merge by itself. */
function Offer({ item: i }: { item: Item }) {
  const ui = useUi();
  const name = labelOf(ui.server!, i.workflow!);
  const project = i.push?.repo ?? i.project;
  const pick = (label: string, accept: boolean) => (
    <Button variant="outline" disabled={ui.busy.has(i.id)} onClick={() => act.offer(i, accept)}>
      {label}
    </Button>
  );
  return (
    <div role="group" aria-label="Automerge offer" className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-2.5 border-t pt-4 text-sm/5">
      <p className="min-w-0 flex-1 basis-72 wrap-anywhere">
        Automerge {name} in {project} from now on?
        <Sub>You approved the last {i.earned} without changes. Risky ones still ask, and this card waits for you either way.</Sub>
      </p>
      <div data-row className="flex gap-2">
        {pick('No', false)}
        {pick('Automerge', true)}
      </div>
    </div>
  );
}

/** Under a card with several questions: moves between them, and sends all answers. */
function Together({ item: i }: { item: Item }) {
  const ui = useUi();
  const parts = partsOf(i);
  const left = parts.filter((p) => !answered(p)).length;
  return (
    <div data-row className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-2.5 border-t pt-4">
      <Pager at={shownOf(i).n! - 1} count={parts.length} onTurn={(to) => turn(i.id, to)} />
      {left > 0 && (
        <Button
          variant="quiet"
          className="text-status-bad hover:text-bad"
          title="Go to the next one"
          onClick={() => act.next(i.id)}
        >
          {left} left to answer
        </Button>
      )}
      <Button
        data-main
        className="ml-auto max-sm:w-full max-sm:max-w-none max-sm:text-center"
        disabled={left > 0 || ui.busy.has(i.id)}
        title={left ? 'Answer every question first' : undefined}
        onClick={() => act.submit(i)}
      >
        Submit {parts.length} answers
      </Button>
    </div>
  );
}

function Body({ card, page }: { card: Item; page: boolean }) {
  const i = shownOf(card);
  const ask = i.check ? 'Add a note for the agent'
    : i.kind === 'decision' ? 'Ask or write your own answer'
    : page && i.push ? 'Ask a question or request changes' : 'Ask, or describe a change';
  // The kinds you can ask a question about.
  const asks = ['decision', 'push', 'finished'].includes(i.kind) && !i.reply && !i.ready && !i.pipeline;
  const wrote = (html: string, className: string, key?: number) => {
    const text = <Md key={key} html={html} className={className} />;
    return asks ? (
      <Selectable key={key} item={i}>
        {text}
      </Selectable>
    ) : (
      text
    );
  };
  const last = i.thread.at(-1);
  // Then the line under your message says where it is.
  const queued = last?.by === 'you' && !!last.state;
  return (
    <div className={cn(!page && PAD, !page && 'pb-3.5')}>
      {i.problem && (
        <div className="mb-5 max-w-reading rounded-lg border border-status-bad/40 bg-status-bad/10 px-4 py-3">
          <Tag tone="bad">Error from the agent</Tag>
          <p className="mt-1 font-medium whitespace-pre-wrap wrap-anywhere">{i.problem}</p>
        </div>
      )}
      {i.problem && i.brief && <Sub className="mb-1.5">Last message before the error</Sub>}
      {i.n && (
        <h3 id={`question${i.id}`} className="scroll-mt-24 pt-2.5 pb-1 text-lead font-semibold text-balance wrap-anywhere">
          {i.title}
        </h3>
      )}
      {/* On a question or push request this is a subtitle. Otherwise it is what there is to read. */}
      {wrote(i.brief, i.kind === 'decision' || i.push ? 'font-sans text-lead text-muted-foreground' : '')}
      {i.push && <PushFacts push={i.push} review={page} />}
      {i.visual && (
        <div className="mt-5">
          <Visual key={i.visual} url={i.visual} title={i.title} />
          <Larger url={i.visual} className="mt-1 inline-block" />
        </div>
      )}
      <Options item={i} />
      <CardPoints item={i} />
      {i.thread.map((m, n) => {
        if (m.by === 'agent') return wrote(m.html, 'my-4', n);
        if (!m.state) return <Yours key={n}>{m.text}</Yours>;
        return <Queued key={n} m={{ id: m.id, text: m.text, state: m.state }} task={i.task} box={keyOf(i)} atOnce />;
      })}
      {i.waiting && (!queued || i.error) && (
        <div className="my-2.5 max-w-reading wrap-anywhere">
          {!queued && <Tag tone={WAITING[i.waiting][0]}>{WAITING[i.waiting][1]}</Tag>}
          {i.error && <Sub>{i.error}</Sub>}
        </div>
      )}
      {(asks || i.reply) && (
        <DraftBox
          small
          id={keyOf(i)}
          label="Your message"
          placeholder={i.reply ? 'Reply to the agent' : i.push?.undone ? 'What should change?' : ask}
          className="mt-8"
          onEnter={(meta) => {
            if (i.reply) void act.send(i);
            else if (!meta) void act.ask(i);
            else if (i.kind === 'decision') void act.answer(i);
          }}
        />
      )}
      <Acts item={i} page={page} />
      {i.earned && <Offer item={i} />}
      {i.n && <Together item={card} />}
      {!page && (i.model || i.workflow) && (
        <div className="mt-5 flex flex-wrap items-center gap-x-3.5 gap-y-1 border-t pt-3.5 text-sm/5 text-muted-foreground">
          {i.model && <ModelName agent={i.agent} model={i.model} title="Model that wrote this" />}
          {i.workflow && <WorkflowName name={i.workflow} by={i.workflow_by} />}
        </div>
      )}
    </div>
  );
}

/** One thing that needs you. In the queue its title opens and closes it. */
export function Card({ item: i, page = false, menu }: { item: Item; page?: boolean; menu?: ReactNode }) {
  const on = useUi().open === i.id || page;
  const [tone, label]: [Tone, string] = i.push?.undone ? ['need', 'Merge stopped'] : kindOf(i);
  // A plain question or push request shows what it is by its title and buttons.
  const special = !['decision', 'push'].includes(i.kind) || i.failed || i.ready || (!page && i.push?.local) || i.push?.undone;
  const stackStatus = menu && special && !i.push;
  const title = i.title.replace(/^(Finished|Reminder): /, '');
  return (
    <section id={`item${i.id}`} className={cn('scroll-mt-18', !page && 'mb-4 rounded-4xl border border-card-border bg-card')}>
      <div className={cn('flex items-center gap-3.5 pt-5 text-sm/5 text-muted-foreground', !page && PAD, stackStatus && 'max-sm:flex-wrap')}>
        {page ? (
          <span className={cn('mr-auto wrap-anywhere', stackStatus && 'max-sm:flex-1')}>
            {projectOf(i)} / {i.name}
            {i.push && <span className="whitespace-nowrap"> · T{i.task}</span>}
          </span>
        ) : (
          <a data-up href={`#task/${i.task}`} title="View full task" className="group mr-auto flex items-center gap-1">
            <span className="wrap-anywhere">
              {projectOf(i)} /{' '}
              <span className="text-foreground underline-offset-3 group-hover:underline group-focus-visible:underline">
                {i.name}
              </span>
            </span>
            <Icon name="open" className="size-3.5" />
          </a>
        )}
        <div className={cn('contents', stackStatus && 'max-sm:order-last max-sm:flex max-sm:basis-full max-sm:items-center max-sm:gap-3.5')}>
          {special && (
            <span className="-my-1 shrink-0">
              <Tag tone={tone}>{label}</Tag>
            </span>
          )}
          {page && !i.push && <span>T{i.task}</span>}
          <span className="tabular-nums">{age(i.created_at)}</span>
        </div>
        {menu}
      </div>
      {page ? (
        <div className="pt-2.5 pb-2">
          <Title>{title}</Title>
        </div>
      ) : (
        <h2>
          <button
            type="button"
            data-title={i.id}
            aria-expanded={on}
            onClick={() => act.toggle(i)}
            className={cn('group flex w-full items-center gap-3 rounded-4xl pt-2.5 text-left focus-visible:-outline-offset-3', PAD, on ? 'pb-2' : 'pb-5')}
          >
            <span className="flex-1 text-question font-bold text-balance wrap-anywhere">{title}</span>
            <Chevron />
          </button>
        </h2>
      )}
      {on && <Body card={i} page={page} />}
    </section>
  );
}
