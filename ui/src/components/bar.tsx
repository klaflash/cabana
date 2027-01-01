import { type ClipboardEvent, type ComponentProps, Fragment, type KeyboardEvent as Press, type ReactNode, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import type { Link, ServerState, Task, Workflow } from '@/api';
import { Icon, type IconName, Mark } from '@/components/icons';
import { LimitNotice } from '@/components/limit-notice';
import { useCopy } from '@/components/copy-code';
import { hostOf, isPr, nameOf, SiteIcon } from '@/components/links-page';
import { AgentLogo } from '@/components/model-name';
import { useModels } from '@/components/model-picker';
import { PRIMARY, SplitButton, Tool } from '@/components/split-button';
import { External, Kbd } from '@/components/text';
import { age, byNeed, isOver, labelOf, matches, projectOf, settingOf, standardsOf, timeOf, TONE } from '@/format';
import { cn } from '@/lib/utils';
import { type Choice, choicesOf, command, effortName, effortsOf, type Hit, joined, search as findModels, split, suggested } from '@/models';
import { lookOf, tabOf, TABS } from '@/sidebar';
import { afterAt, almost, commandOf, cut, hear, type Offer, type Spoken, unhear, unsetAfter } from '@/spoken';
import { suggestedTimes, unsetAt, type When, whenAt, whenText } from '@/when';
import { draftOf, files as adds, getUi, loadModels, goTo, say, set, setDraft, task, useCompleted, useUi } from '@/state';

interface Row {
  key: string;
  show: ReactNode;
  pick: () => void;
  current?: boolean; // highlighted first
  off?: boolean; // cannot be picked, and says why
  link?: Link;
  heading?: string; // above it, for the first row of a later group
}

/** The list under the text that a button opened. @ and / in the text open the first two as well. */
type Menu = 'project' | 'options' | 'workflow' | 'agent' | 'model' | 'effort' | 'after' | 'at';
const HEADINGS: Record<Menu, string> = {
  project: 'Projects',
  options: 'Task options',
  workflow: 'Workflow',
  agent: 'Agent',
  model: 'Lead model',
  effort: 'Reasoning effort',
  after: 'Start after',
  at: 'Start at',
};

// One command per line. Without motion only the first line shows, so it has to work alone.
const HINTS = [
  'Search tasks, or type @ to start a new one',
  'Type @ and a project to search only there',
  'Type /save to keep an idea for later',
  'Type part of a saved link to find and open it',
  'Type /done to search completed tasks',
];
const taskHints = (agents: string[], workflows: string[], hosted: boolean) => [
  'Describe the task, then press Enter to start it',
  'Type /mockup to see a design before it builds',
  'Type /save to keep it for later',
  'Type /after to start it once another task is done',
  'Type /at 9am to start it at a set time',
  ...[
    ['quick', 'Type /quick for a small task, done as fast as possible'],
    ['simple', 'Type /simple to have the lead do it alone'],
    ['verified', 'Type /verified to have a second agent test it against your request'],
    ['complex', 'Type /complex to plan, build and review'],
    ['epic', 'Type /epic for work too big for one agent session'],
  ].flatMap(([name, says]) => (workflows.includes(name) ? [says] : [])),
  'Type /model to pick the lead model',
  ...(agents.length > 1 ? [`Type ${agents.map((a) => `/${commandOf(a)}`).sort().join(' or ')} to switch agents`] : []),
  'Type /name to give it a short name',
  'Paste a link to save it with the task',
  ...(hosted ? [] : ['Paste or drop an image or a file to add it']),
];
const RECENT = 6; // tasks shown before you type
const LINKED = 4; // matching links shown
const NEW = 'new'; // the row that turns the search into a task
const ADD = '+project'; // the row that adds a project
const NONE = '+none'; // the row for tasks without a project
const NAME_LENGTH = 28;

/** The groups of a search, in this order. Finished work can be folded while there is other work. */
const SECTIONS: [string, (t: Task) => boolean][] = [
  ...TABS.map(([tab, label]): [string, (t: Task) => boolean] => [label, (t) => !isOver(t) && tabOf(t) === tab]),
  ['Completed', (t) => t.status === 'done'],
  ['Cancelled', (t) => t.status === 'cancelled'],
];
const OVER = ['Completed', 'Cancelled'];

const FEW = 5; // models suggested for a name in the text
const MANY = 50; // models shown after /model
const LONG = 12; // more models than this get a search box

/** What happens to routine pushes of the new task. */
const MERGE = {
  auto: { command: 'automerge', icon: 'pr', label: 'Automerge', says: 'Merge routine work without asking' },
  ask: { command: 'ask', icon: 'bell', label: 'Ask first', says: 'Ask you before every push' },
} as const;

type Fresh = ReturnType<typeof getUi>['fresh'];

const defaultAgent = (project: string | undefined) => {
  const { leads, lead } = getUi().server!;
  return ((project && leads[project]) || lead).agent;
};
/** It runs on a quick model, which not every agent has. */
const isQuick = (workflow: string | undefined) => settingOf(getUi().server!, workflow) === 'quick';
/** The agent the task runs on, or "cloud", and its standard lead. */
const standardOf = ({ agent, project, workflow, cloud }: Fresh) => {
  if (cloud) {
    const { cloud_models: models } = getUi().server!;
    return { agent: 'cloud', model: models[settingOf(getUi().server!, workflow) as keyof typeof models] };
  }
  const by = standardsOf(getUi().server!, project, workflow);
  const { quick } = getUi().server!;
  const usual = isQuick(workflow) && quick.agent && by[quick.agent] ? quick.agent : defaultAgent(project);
  const on = agent && by[agent] ? agent : usual;
  return { agent: on, model: by[on] };
};
const offer: Offer = (project, to, workflow) => {
  const { agent, model } = standardOf({ project, agent: to, workflow, cloud: to === 'cloud' });
  return { agent, choices: choicesOf(getUi().catalogs[agent]?.models ?? [], model) };
};

/** A model named in the text belongs to one agent. If the task moves to the other, the name goes
    back into the text, to be read again with that agent's models. */
function fit(fresh: Fresh, text: string): { fresh: Fresh; text: string } {
  const old = fresh.spoken?.find((s) => s.kind === 'lead');
  if (!old || !fresh.lead || fresh.lead.agent === standardOf(fresh).agent) return { fresh, text };
  const spoken = fresh.spoken?.filter((s) => s !== old);
  return { fresh: { ...fresh, lead: undefined, spoken }, text: unhear(text, old) };
}

/** Choosing a workflow on the quick model drops the model picked before it, and an agent without a quick one. */
function quicken(fresh: Fresh, workflow: string | undefined): Fresh {
  if (!isQuick(workflow)) return fresh;
  const stays = !!fresh.agent && fresh.agent in getUi().server!.quick.models;
  const spoken = fresh.spoken?.filter((s) => s.kind !== 'lead' && (stays || s.kind !== 'agent'));
  return { ...fresh, agent: stays ? fresh.agent : undefined, lead: undefined, spoken };
}

/** On another model, or an agent without a quick one, such a workflow ends. */
function unquicken(fresh: Fresh): Fresh {
  if (!isQuick(fresh.workflow)) return fresh;
  const usual = standardOf({ project: fresh.project, workflow: fresh.workflow, cloud: fresh.cloud });
  const { agent, model } = standardOf(fresh);
  const lead = fresh.lead?.agent === agent ? fresh.lead.model : model;
  if (lead === model && (agent === usual.agent || agent in getUi().server!.quick.models)) return fresh;
  // The agent stays, also if only the model changed and the project uses another agent.
  return { ...fresh, workflow: undefined, agent: fresh.cloud ? undefined : agent, spoken: fresh.spoken?.filter((s) => s.kind !== 'workflow') };
}

/** A task either waits for another one or for a time, or is saved for later, and without a project it can only be saved. */
function timed(fresh: Fresh, next: Fresh): Fresh {
  const at = next.at !== undefined;
  const off = at ? ['save', 'after'] : next.after !== undefined ? ['save', 'at'] : next.save || next.project === '' ? ['after', 'at'] : [];
  if (!off.length) return fresh;
  const kept = { ...fresh, ...Object.fromEntries(off.map((k) => [k, undefined])), spoken: fresh.spoken?.filter((s) => !off.includes(s.kind)) };
  return at || next.after !== undefined ? { ...kept, project: fresh.project || undefined } : kept;
}

/** The cloud has its own models, so it drops the agent and model picked before it, and picking an agent leaves it. */
function placed(fresh: Fresh, next: Fresh): Fresh {
  if (next.cloud) {
    const spoken = fresh.spoken?.filter((s) => s.kind !== 'lead' && s.kind !== 'agent');
    return { ...fresh, agent: undefined, lead: undefined, spoken };
  }
  if (!fresh.cloud || !next.agent) return fresh;
  return { ...fresh, cloud: false, spoken: fresh.spoken?.filter((s) => s.kind !== 'cloud') };
}

/** A workflow can be for certain projects only. Without a project, each can be chosen. */
export const fitsProject = (w: Workflow, project?: string) => !w.projects.length || !project || w.projects.includes(project);
/** The same words as the server's. */
const onlyFor = ({ projects }: Workflow) => `Only for ${[projects.slice(0, -1).join(', '), projects.at(-1)].filter(Boolean).join(' and ')}`;
/** What its row says beside its name. */
export const aboutWorkflow = (w: Workflow, project?: string) =>
  !fitsProject(w, project) ? onlyFor(w) : w.projects.length && !project ? `${w.description} · ${onlyFor(w)}` : w.description;

/** Keeps the project and the workflow together: choosing a workflow for one project chooses that
    project, and a project that the workflow is not for ends the workflow. */
function limit(old: Fresh, next: Fresh): Fresh {
  const chose = next.workflow !== old.workflow;
  const fresh = chose || next.project !== old.project ? { ...next, dropped: undefined } : next;
  const { workflows, projects } = getUi().server!;
  const flow = workflows.find((w) => w.name === fresh.workflow);
  if (!flow) return fresh;
  const known = flow.projects.filter((p) => projects.includes(p));
  if (chose && fresh.project === undefined && known.length === 1) return { ...fresh, project: known[0] };
  if (fitsProject(flow, fresh.project)) return fresh;
  return { ...fresh, workflow: undefined, spoken: fresh.spoken?.filter((s) => s.kind !== 'workflow'), dropped: flow.name };
}

/** Sets options by hand. Removing one that came from the text puts its words back, and they stay text. */
function change(next: Fresh) {
  const { fresh: old, drafts } = getUi();
  const fresh = timed(placed(quicken(old, next.workflow), next), next);
  const mine = (fresh.spoken ?? []).filter((s) => s.kind in next);
  const back = mine.filter((s) => !next[s.kind] && next[s.kind] !== ''); // '' is a choice too: no project
  const fitted = fit(
    limit(old, {
      ...fresh,
      ...next,
      spoken: fresh.spoken?.filter((s) => !mine.includes(s)),
      ignore: [...(fresh.ignore ?? []), ...back.map((s) => s.phrase)],
      unsure: 'project' in next ? false : fresh.unsure,
    }),
    back.reduce(unhear, drafts.new ?? ''),
  );
  set({ fresh: unquicken(fitted.fresh), drafts: { ...drafts, new: fitted.text } });
}

/** Opens the bar on every task of a project, or with '' on those without one. */
export function searchProject(project: string): void {
  if (project !== getUi().fresh.project) change({ project });
  document.getElementById('bar')?.focus({ preventScroll: true });
}

/** The @word or /word that ends at the cursor. */
function tokenAt(text: string, caret: number) {
  const m = /(?:^|\s)([@/])([\w.-]*)$/.exec(text.slice(0, caret));
  const word = m?.[2].toLowerCase() ?? '';
  return m && { kind: m[1], word: m[1] === '/' ? word.replace(/^complet(e|ed)?$/, 'done') : word, start: caret - m[2].length - 1 };
}

/** The lines of a pasted text, if each can be a path on this computer. */
function pathsIn(text: string): string[] | undefined {
  const lines = text.split('\n').map((x) => x.trim()).filter(Boolean);
  return lines.length && lines.every((x) => /^(['"]?(~|\/[^/\s]+)\/|file:\/\/)/.test(x)) ? lines : undefined;
}

/** The text in pieces: every second one is an address, without the punctuation that ends a sentence. */
const pieces = (text: string) => text.split(/(https?:\/\/[^\s<>"'`]*[^\s<>"'`).,;:!?\]])/);
const linksIn = (text: string) => [...new Set(pieces(text).filter((_, n) => n % 2))];

let opened = 0; // how often, so that the hints start at another line each time

/** Fades in and out, with the next hint each time. Without motion it stays on the first. */
function Hint({ of, from = 0 }: { of: string[]; from?: number }) {
  const [n, setN] = useState(() => (matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : from));
  return (
    <span
      aria-hidden="true"
      className="@container pointer-events-none absolute inset-x-0 top-1/2 flex h-8.5 -translate-y-1/2 items-center text-muted-foreground"
    >
      <span
        onAnimationIteration={() => setN((n + 1) % of.length)}
        className={cn('line-clamp-1 @max-[340px]:line-clamp-2 @max-[340px]:text-xs/4.25', of.length > 1 && 'animate-hint')}
      >
        {of[n % of.length]}
      </span>
    </span>
  );
}

const TAG = {
  work: 'border-work/28 bg-work/11 [&_svg]:text-work',
  need: 'border-need/28 bg-need/11 [&_svg]:text-need',
  ok: 'border-ok/28 bg-ok/11 [&_svg]:text-ok',
  mute: 'border-dashed border-muted-foreground/50 text-muted-foreground',
};
const IN_TAG = 'flex h-6 items-center gap-1.75 rounded-lg px-1.25 transition-colors ease-out hover:bg-foreground/5';

/** An option that is set. */
function Tag({
  tone,
  icon,
  label,
  about,
  title,
  cursor,
  onOpen,
  onRemove,
}: {
  tone: keyof typeof TAG;
  icon?: IconName;
  label: string;
  about?: string; // said before the label
  title?: string;
  cursor?: boolean; // the cursor is in front of it
  onOpen: () => void;
  onRemove: () => void;
}) {
  return (
    <span className={cn('relative flex h-7 max-w-full animate-appear items-center rounded-md border px-0.75 text-xs font-label', TAG[tone])}>
      {cursor && <span aria-hidden="true" data-cursor className="absolute -left-1.25 h-5 w-0.5 animate-caret bg-need motion-reduce:animate-none" />}
      <button type="button" title={title} aria-label={about && `${about}: ${label}`} onClick={onOpen} className={IN_TAG}>
        {icon && <Icon name={icon} className="size-4" />}
        <span className="max-w-[26ch] truncate">{label}</span>
      </button>
      <button type="button" aria-label={`Remove ${label}`} onClick={onRemove} className={cn(IN_TAG, 'shrink-0')}>
        <Icon name="clear" className="size-4" />
      </button>
    </span>
  );
}

const option = (label: ReactNode, detail?: ReactNode) => (
  <>
    <span className="truncate">{label}</span>
    <span className="ml-auto flex shrink-0 items-center gap-2 text-xs font-normal text-muted-foreground">{detail}</span>
  </>
);
/** A command after /, with the icon that its tag has too. */
const commandRow = (icon: IconName, label: string, detail: string) => (
  <>
    <Icon name={icon} tone="mute" className="size-4" />
    {option(label, detail)}
  </>
);
/** One of several, with a check mark at the current one. */
const choiceRow = (current: boolean, label: string, detail?: ReactNode, agent?: string) => (
  <>
    {current ? <Icon name="check" className="size-4" /> : <span className="w-4 shrink-0" />}
    {agent && <AgentLogo agent={agent} className="text-muted-foreground" />}
    {option(label, detail)}
  </>
);

/** The name with the words you typed in color. */
function marked(name: string, search: string) {
  const at = name.toLowerCase().indexOf(search.toLowerCase());
  if (!search || at < 0) return name;
  return (
    <>
      {name.slice(0, at)}
      <mark className="bg-transparent text-need">{name.slice(at, at + search.length)}</mark>
      {name.slice(at + search.length)}
    </>
  );
}

/** The icon a task has in the sidebar, or how it ended. */
function StatusMark({ t }: { t: Task }) {
  if (t.status === 'done') return <Icon name="check" tone="ok" className="size-4" />;
  if (t.status === 'cancelled') return <Mark name="minus" className={TONE.mute} />;
  const { icon, tone } = lookOf(t);
  return <Mark name={icon} className={TONE[tone]} />;
}

function found(t: Task, search: string) {
  const since = t.working_since ?? t.done_at;
  return (
    <>
      <StatusMark t={t} />
      {option(
        marked(t.name, search),
        <>
          {t.status === 'working' && <span className="text-2xs text-work max-sm:hidden">Running</span>}
          <span title={`T${t.id}`}>{projectOf(t)}</span>
          {since && <span className="max-sm:hidden">· {age(since)}</span>}
        </>,
      )}
    </>
  );
}

/** A saved link among the matches. Its details stay in view, so the copy button is left of them. */
function foundLink(l: Link, search: string, copied: boolean, copy: () => void) {
  return (
    <>
      <SiteIcon link={l} />
      {option(
        marked(nameOf(l), search),
        <>
          <button
            type="button"
            tabIndex={-1} // ⌘C does the same
            aria-label={copied ? 'Copied' : 'Copy link'}
            title={copied ? 'Copied' : 'Copy link'}
            onClick={(e) => {
              e.stopPropagation(); // the row opens the link
              copy();
            }}
            className={cn(
              'flex size-7 items-center justify-center rounded-lg hover:text-foreground',
              !copied &&
                '[@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover/row:opacity-100 [@media(hover:hover)]:group-aria-selected/row:opacity-100',
            )}
          >
            <Icon name={copied ? 'check' : 'copy'} className="size-4" />
          </button>
          <span className="max-w-64 truncate max-sm:max-w-28">
            {projectOf(l)} {isPr(l) ? hostOf(l.url).number : `/ ${l.name}`}
          </span>
          <span className="max-sm:hidden">· {age(l.created_at)}</span>
        </>,
      )}
    </>
  );
}

/** True if the link has every word. The word "pr" means pull requests. */
const linkMatches = (search: string, l: Link) =>
  search.split(/\s+/).every((w) =>
    /^pr$/i.test(w) ? isPr(l) : matches(w, `${l.url} ${l.note} ${l.name} ${l.title} ${projectOf(l)} T${l.task}`),
  );

/** The bar at the top of every page. Enter does what the button beside the text says. While tasks or
    saved links match, it opens the highlighted one, and the row under them makes a new task instead. Text that matches
    nothing is a new task: without a project, Enter first asks for one, so a typo never starts an agent.
    @ picks a project, / sets an option, and a model's name offers that model. Plain words do all of
    these too, for dictation. Only /done limits the search to finished tasks. Closing it keeps what you
    typed. The tag menu is adapted from Beautiful UI's Prompt Bar (MIT, beautifului.dev). */
export function Bar({ state }: { state: ServerState }) {
  const { drafts, fresh, busy, dialog, completed: shipped } = useUi();
  const open = dialog?.kind === 'bar';
  const { completed } = fresh;
  const { hosted, cloud_agent: server } = state;
  useCompleted(open && !!completed);
  const text = drafts.new ?? '';
  const form = useRef<HTMLFormElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const before = useRef<Element | null>(null); // what had focus
  const [caret, setCaret] = useState(text.length);
  const [between, setBetween] = useState<number>(); // the cursor is among the tags, in front of this one
  const [active, setActive] = useState<number | null>(null); // the row the arrow keys reached
  const [hidden, setHidden] = useState(false); // Esc closed the tag menu, until you type again
  const [menu, setMenu] = useState<Menu>();
  const [query, setQuery] = useState(''); // in the list of models
  const { copied, copy } = useCopy();
  const [foldedOver, setFoldedOver] = useState<string[]>([]); // the finished groups you folded
  const [making, setMaking] = useState(false); // the text is a new task, whatever it matches
  const [naming, setNaming] = useState<string>(); // the short name while you type it
  const [over, setOver] = useState(false); // files are dragged over it
  const [acting, setActing] = useState<'above' | 'below'>(); // where the menu of the main button is

  const chosen = state.projects.find((p) => p === fresh.project);
  const flow = state.workflows.find((w) => w.name === fresh.workflow);
  const fitting = state.workflows.filter((w) => fitsProject(w, chosen)).map((w) => w.name);
  const dropped = state.workflows.find((w) => w.name === fresh.dropped);
  const none = fresh.project === ''; // "No project" was picked, so a new task can only be saved
  const within = none ? '' : chosen; // the project to search in, if any
  const scoped = within !== undefined;
  const waits = fresh.after !== undefined || fresh.at !== undefined;
  const saving = none || (!!fresh.save && !waits);
  const problemOf = (project?: string) => (project && state.cloud_checks[project]?.problem) || undefined; // in the cloud
  const blocked = fresh.cloud && !completed ? problemOf(chosen) : undefined;
  const warnings = (fresh.cloud && !completed && !blocked && chosen && state.cloud_checks[chosen]?.warnings) || [];
  const { files = [] } = fresh;
  const attaching = busy.has('files');
  const stuck = !!fresh.cloud && !completed && files.length > 0; // its servers cannot read them
  const standard = standardOf({ ...fresh, project: chosen });
  const switched = standard.agent !== standardOf({ project: chosen, workflow: fresh.workflow, cloud: fresh.cloud }).agent;
  const lead = fresh.lead?.agent === standard.agent && fresh.lead.model !== standard.model ? fresh.lead : undefined;
  const links = completed ? [] : linksIn(text);
  const sending = busy.has('new');
  const named = fresh.name !== undefined;
  const standards = standardsOf(state, chosen, fresh.workflow);
  // Those without models come last. Picking one opens its settings.
  const agentKeys = Object.keys(standards).sort((a, b) => +!standards[a] - +!standards[b]);
  const ready = hosted ? [] : agentKeys.filter((a) => standards[a]);
  const { choices } = offer(chosen, standard.agent, fresh.workflow);
  const current = (lead ?? standard).model;
  const [currentId, picked] = split(current);
  const { list } = useModels(open ? standard.agent : undefined);
  const model = list?.models.find((m) => m.id === currentId);
  const logo = fresh.cloud ? server.id : standard.agent;
  const effort = picked || (model?.standard ?? '');
  const efforts = effortsOf(model, effort);
  const asked = hidden || !open || menu || completed ? undefined : command(choices, text, caret);
  const wait = hidden || !open || menu || completed || asked ? undefined : afterAt(state.tasks, text, caret);
  const timing = hidden || !open || menu || completed || asked || wait ? undefined : whenAt(text, caret);
  const waitRow = (t: Task, pick: () => void): Row => ({
    key: `after-${t.id}`,
    current: t.id === fresh.after,
    show: (
      <>
        <StatusMark t={t} />
        {option(t.name, `T${t.id} · ${projectOf(t)}`)}
      </>
    ),
    pick,
  });
  const timeRow = (when: When, pick: () => void): Row => {
    const says = whenText(when);
    return { key: `at-${when.at}-${when.repeats}`, show: commandRow('calendar', says[0].toUpperCase() + says.slice(1), ''), pick };
  };
  const token = hidden || !open || menu || asked || wait || timing ? null : tokenAt(text, caret);
  const modelRow = (hit: Hit, c: Choice, typed: boolean): Row => ({
    key: `model-${c.value}`,
    show: choiceRow(c.value === current, c.label, c.effort, logo),
    pick: () => {
      const done = cut(text, hit.from, hit.length, { kind: 'lead', value: { agent: standard.agent, model: c.value } });
      tag(done.text, [done.found], false, typed);
      box.current?.focus();
    },
  });
  /** Undefined goes back to the standard model. */
  const setLead = (to: string) => {
    change({ lead: to === standard.model ? undefined : { agent: standard.agent, model: to } });
    setCaret((getUi().drafts.new ?? '').length); // where the browser puts it if words came back
  };
  /** Puts a command that needs a word after it back into the text, where it was typed. */
  const ask = (command: string) => {
    const { drafts: now } = getUi();
    setDraft('new', `${text.slice(0, token!.start)}${command}${(now.new ?? '').slice(token!.start)}`);
    setCaret(token!.start + command.length);
  };
  const lists: Record<Menu, () => Row[]> = {
    project: () => [
      ...state.projects.map((p) => {
        const count = state.tasks.filter((t) => t.project === p).length;
        const problem = (fresh.cloud ? problemOf(p) : undefined) ?? (flow && !chosen && !fitsProject(flow, p) ? `Not for ${flow.label}` : undefined);
        return {
          key: p,
          off: !!problem,
          current: p === chosen,
          show: (
            <>
              <Icon name="folder" tone="mute" className="size-4" />
              {option(p, problem ?? `${count} ${count === 1 ? 'task' : 'tasks'}`)}
            </>
          ),
          pick: () => change({ project: p }),
        };
      }),
      {
        key: NONE,
        current: none,
        show: (
          <>
            <Icon name="unfiled" tone="mute" className="size-4" />
            {option(<span className="text-muted-foreground">No project</span>, 'Search, or save for later')}
          </>
        ),
        pick: () => change({ project: '' }),
      },
      {
        key: ADD,
        show: (
          <>
            <Icon name="plus" tone="mute" className="size-4" />
            {option('Add project')}
          </>
        ),
        // Closing the dialog returns to the text, which opens the bar again.
        pick: () => (hosted ? location.assign(hosted.add_project) : set({ dialog: { kind: 'project', added: (project) => change({ project }) } })),
      },
    ],
    options: () => [
      {
        key: 'mockup',
        show: commandRow('layout', '/mockup', fresh.mockup ? 'Skip the mockup' : 'Mockup first'),
        pick: () => change({ mockup: !fresh.mockup }),
      },
      ...state.workflows.map((w) => ({
        key: w.name,
        off: !fitsProject(w, chosen),
        show: commandRow('models', `/${w.name}`, w === flow ? 'Let the lead choose' : aboutWorkflow(w, chosen)),
        pick: () => change({ workflow: w === flow ? undefined : w.name }),
      })),
      {
        key: 'model',
        show: commandRow('cube', '/model', 'Choose a model'),
        pick: () => {
          if (!token) return openMenu('model');
          ask('/model ');
        },
      },
      ...(hosted ? [] : agentKeys).map((a) => ({
        key: commandOf(a),
        show: (
          <>
            <span className="grid w-4 shrink-0 place-items-center">
              <AgentLogo agent={a} className="text-muted-foreground" />
            </span>
            {option(`/${commandOf(a)}`, !standards[a] ? 'Set up its models' : a === standard.agent ? 'Current agent' : `Use ${state.agents[a]}`)}
          </>
        ),
        pick: () => pickAgent(a),
      })),
      ...(hosted ? [] : [{
        key: 'cloud',
        off: state.cloud && !fresh.cloud && !!problemOf(chosen),
        show: commandRow(
          'cloud',
          '/cloud',
          !state.cloud ? `Connect ${server.label}’s cloud first` : fresh.cloud ? 'Run it on this computer' : problemOf(chosen) ?? `Run it on ${server.label}’s servers`,
        ),
        pick: () => {
          if (state.cloud) return change({ cloud: !fresh.cloud });
          close();
          goTo('setup');
        },
      }]),
      ...(['auto', 'ask'] as const).map((merge) => {
        const key = MERGE[merge].command;
        return {
          key,
          show: commandRow(MERGE[merge].icon, `/${key}`, fresh.merge === merge ? 'Go by the settings' : MERGE[merge].says),
          pick: () => change({ merge: fresh.merge === merge ? undefined : merge }),
        };
      }),
      ...(hosted ? [] : [{ key: 'add', show: commandRow('attach', '/add', 'Add files or folders'), pick: () => void pickFiles() }]),
      { key: 'name', show: commandRow('edit', '/name', 'Add a short name'), pick: () => setNaming(fresh.name ?? '') },
      {
        key: 'save',
        show: commandRow('save', '/save', fresh.save && !none ? 'Start it right away' : 'Save for later'),
        pick: () => change({ save: none || !fresh.save }),
      },
      {
        key: 'after',
        off: state.tasks.every(isOver),
        show: commandRow('clock', '/after', state.tasks.every(isOver) ? 'No unfinished tasks' : 'Start once another task is done'),
        pick: () => {
          if (!token) return openMenu('after');
          ask('/after ');
        },
      },
      {
        key: 'at',
        show: commandRow('calendar', '/at', 'Start at a set time'),
        pick: () => {
          if (!token) return openMenu('at');
          ask('/at ');
        },
      },
      {
        key: 'done',
        show: commandRow('completed', '/done', 'Search completed tasks'),
        pick: () => {
          setMaking(false);
          set({ fresh: { completed: true, project: fresh.project } }); // the rest is for new tasks
        },
      },
      {
        key: 'guide',
        show: commandRow('guide', '/guide', 'How Cabana works'),
        pick: () => set({ dialog: { kind: 'settings', at: 'Guide' } }),
      },
      hosted ? {
        key: 'account',
        show: commandRow('account', '/account', 'Keys, repositories and projects'),
        pick: () => location.assign(hosted.account),
      } : {
        key: 'setup',
        show: commandRow('check', '/setup', 'Agents, GitHub and GitLab'),
        pick: () => {
          close();
          goTo('setup');
        },
      },
    ],
    workflow: () =>
      [undefined, ...state.workflows].map((w) => ({
        key: w?.name ?? 'auto',
        off: !!w && !fitsProject(w, chosen),
        current: w?.name === fresh.workflow,
        show: choiceRow(w?.name === fresh.workflow, w?.label ?? 'Auto', w ? aboutWorkflow(w, chosen) : 'Let the lead choose'),
        pick: () => change({ workflow: w?.name }),
      })),
    agent: () =>
      agentKeys.map((a) => ({
        key: a,
        current: a === standard.agent,
        show: choiceRow(a === standard.agent, state.agents[a] ?? a, !standards[a] && 'Set up its models', a),
        pick: () => a !== standard.agent && pickAgent(a),
      })),
    model: () =>
      findModels(choices, query).map((c) => ({
        key: `model-${c.value}`,
        current: split(c.value)[0] === currentId,
        show: choiceRow(split(c.value)[0] === currentId, c.label, undefined, logo),
        pick: () => setLead(c.value),
      })),
    after: () => state.tasks.filter((t) => !isOver(t)).sort(byNeed(state.items)).map((t) => waitRow(t, () => change({ after: t.id }))),
    at: () => suggestedTimes().map((when) => timeRow(when, () => change({ at: when }))),
    effort: () =>
      efforts.map((e) => ({
        key: e || 'default',
        current: e === effort,
        show: choiceRow(e === effort, effortName(e)),
        pick: () => setLead(joined(currentId, e)),
      })),
  };
  const typedRows = !token
    ? []
    : token.kind === '@'
      ? lists.project().filter((r) => {
          const own = { [ADD]: 'add project', [NONE]: 'no project' }[r.key];
          return own ? own.startsWith(token.word) : r.key.toLowerCase().includes(token.word);
        })
      : completed
        ? []
        : lists.options().filter((r) => r.key.startsWith(token.word));
  const typedMenu = typedRows.length ? (token!.kind === '@' ? 'project' : 'options') : undefined;
  const tagRows = menu
    ? lists[menu]()
    : asked
      ? // Nothing typed yet: the current one first, so Enter changes nothing.
        (asked.blank ? asked.rows.toSorted((a, b) => +(b.value === current) - +(a.value === current)) : asked.rows)
          .slice(0, MANY).map((c) => modelRow(asked, c, false))
      : wait
        ? wait.tasks.slice(0, MANY).map((t) =>
            waitRow(t, () => {
              const done = cut(text, wait.from, wait.length, { kind: 'after', value: t.id });
              tag(done.text, [done.found], false, false);
              box.current?.focus();
            }),
          )
      : timing
        ? timing.times.map((when) =>
            timeRow(when, () => {
              const done = cut(text, timing.from, timing.length, { kind: 'at', value: when });
              tag(done.text, [done.found], false, false);
              box.current?.focus();
            }),
          )
      : typedRows;
  const choosing = !!menu || tagRows.length > 0;
  const hint = hidden || !open || tagRows.length || completed ? undefined : suggested(choices, text, caret);
  const modelRows = hint?.rows.slice(0, FEW).map((c) => modelRow(hint, c, true)) ?? [];
  // Several lines, a link or an option can only mean a new task.
  const optioned = fresh.mockup || (fresh.cloud && !hosted) || fresh.merge || fresh.workflow || fresh.save || waits || lead || switched || named || files.length > 0;
  const typed = text.trim();
  const forced = !completed && !!(typed.includes('\n') || links.length || optioned || making);
  const hits = forced
    ? []
    : state.tasks
        .filter((t) => !scoped || t.project === within)
        .filter((t) => !completed || t.status === 'done')
        .filter((t) => {
          const { title, text: brief } = (completed && shipped[t.id]) || { title: '', text: '' };
          return !typed || matches(typed, `T${t.id} ${t.name} ${t.title} ${projectOf(t)} ${title} ${brief}`);
        });
  const linkHits =
    !open || choosing || forced || completed || (!typed && !scoped)
      ? []
      : state.links.filter((l) => (!scoped || l.project === within) && (!typed || linkMatches(typed, l)));
  const linkRows: Row[] = linkHits.slice(0, LINKED).map((l) => ({
    key: `link-${l.id}`,
    link: l,
    show: foundLink(l, typed, copied === l.url, () => void copy(l.url)),
    pick: () => openLink(l),
  }));
  const needs = byNeed(state.items);
  const listed =
    !open || choosing ? [] : hits.sort((a, b) => +(b.status === 'working') - +(a.status === 'working') || needs(a, b));
  const toRows = (tasks: Task[]): Row[] =>
    tasks.map((t) => ({ key: `T${t.id}`, show: found(t, typed), pick: () => openTask(t.id) }));
  const unfinished = listed.some((t) => !isOver(t));
  const taskGroups: { name: string; rows: Row[]; folds?: true }[] = completed
    ? [{ name: `Completed tasks · ${hits.length}`, rows: toRows(listed) }]
    : !typed && !scoped
      ? [{ name: 'Running & recent tasks', rows: toRows(listed.slice(0, RECENT)) }]
      : SECTIONS.map(([label, has]) => {
          const tasks = listed.filter(has);
          const name = `${label} · ${tasks.length}`;
          if (!tasks.length || !unfinished || !OVER.includes(label)) return { name, rows: toRows(tasks) };
          const shown = !foldedOver.includes(label);
          const key = `fold-${label}`;
          const toggle: Row = {
            key,
            show: (
              <>
                <Icon name="chevron" tone="mute" className={cn('transition-transform', shown && 'rotate-90')} />
                <span className="text-xs font-label text-muted-foreground">{name}</span>
              </>
            ),
            pick: () => {
              setFoldedOver(shown ? [...foldedOver, label] : foldedOver.filter((x) => x !== label));
              setActive(rows.findIndex((r) => r.key === key));
            },
          };
          return { name, rows: [toggle, ...(shown ? toRows(tasks) : [])], folds: true };
        });
  const newRow: Row = {
    key: NEW,
    show: (
      <>
        <Icon name="plus" tone="mute" className="size-4" />
        {option(
          chosen ? `Start new task in ${chosen}` : none ? 'Save new task for later' : 'New task',
          !scoped && <span className="max-sm:hidden">Choose a project or save for later</span>,
        )}
      </>
    ),
    pick: () => {
      if (scoped) return void send();
      setMaking(true);
      setActive(null);
      box.current?.focus();
    },
  };
  const wantsPr = /(^|\s)pr(\s|$)/i.test(typed);
  const ownGroups = [...taskGroups, { name: 'Models', rows: modelRows }];
  const linkGroup = { name: `${wantsPr ? 'Pull requests' : 'Links'} · ${linkHits.length}`, rows: linkRows };
  const groups = (wantsPr || !listed.length ? [linkGroup, ...ownGroups] : [...ownGroups, linkGroup]).filter((g) => g.rows.length);
  const matchRows = groups.flatMap((g, n) => g.rows.map((r, i) => (n && !i && !('folds' in g) ? { ...r, heading: g.name } : r)));
  const matched = listed.length + linkRows.length > 0;
  const rows = choosing ? tagRows : [...matchRows, ...(typed && matched && !completed ? [newRow] : [])];
  // A model that is only suggested is not highlighted until you go down to it, so Enter starts the task.
  const least = choosing || matched ? 0 : -1;
  const first = rows.findIndex((r) => r.current && !r.off);
  const usable = first < 0 && choosing ? rows.findIndex((r) => !r.off) : first;
  const at = Math.min(active ?? Math.max(least, usable), rows.length - 1);
  const creating = forced || (!completed && !choosing && !hits.length && !linkHits.length && !!(typed || scoped));
  // Enter, a click on "Start new task" or the button's menu can start one.
  const starts = open && !waits && (!saving || (!none && !!acting)) && !choosing && (creating || (!!chosen && rows.at(-1)?.key === NEW));
  const near = open && !completed && !scoped && !choosing ? almost(text, state.projects, fresh.ignore ?? []) : undefined;
  const unknown = open && !completed && !asked && choices.length > 0 && /(?:^|\s)\/model\s+\S/i.test(text);

  const heading = menu
    ? HEADINGS[menu]
    : asked
      ? HEADINGS.model
      : wait && choosing
        ? HEADINGS.after
      : timing && choosing
        ? HEADINGS.at
      : choosing
        ? HEADINGS[typedMenu!]
        : groups[0]?.name;
  // The groups have their own headings, so the whole list needs a name.
  const listName = !choosing && groups[0] && taskGroups.includes(groups[0]) && (typed || scoped) && !completed ? `Matching tasks · ${hits.length}` : heading;

  // What Enter does, on the button.
  const startLabel = fresh.at ? `Start ${timeOf(fresh.at.at)}` : waits ? `Start after T${fresh.after}` : 'Start task';
  const adding = creating || rows[at]?.key === NEW;
  const label = choosing || rows[at]?.key.startsWith('model-')
    ? 'Select'
    : creating
      ? saving
        ? sending
          ? 'Saving'
          : 'Save for later'
        : !chosen
          ? 'Choose project'
          : sending
            ? 'Starting'
            : startLabel
      : rows[at]?.key === NEW
        ? chosen
          ? startLabel
          : none
            ? 'Save for later'
            : 'New task'
        : rows[at]?.key.startsWith('fold-')
          ? foldedOver.includes(rows[at].key.slice('fold-'.length))
            ? 'Show'
            : 'Hide'
          : rows[at]?.link
            ? 'Open link'
            : typed || !rows.length
              ? 'Search'
              : 'Open';
  const splits = !none && !waits && !choosing && adding && label !== 'New task' && label !== 'Select';
  // Else a task that should wait would start at once.
  const unsetCommand = unsetAfter(text) ? 'after' : unsetAt(text) ? 'at' : undefined;
  const unset = open && !completed && !choosing && !!unsetCommand;
  const idle = unset || sending || (choosing ? !rows.length || !!rows[at]?.off : !!blocked || stuck || attaching || (at < 0 && (!typed || completed)));

  function close(back = false) {
    if (getUi().dialog?.kind !== 'bar') return;
    if (form.current?.contains(document.activeElement)) (document.activeElement as HTMLElement).blur();
    set({ dialog: null, fresh: draftOf('new') || getUi().fresh.files?.length ? getUi().fresh : {} });
    setMenu(undefined);
    setMaking(false);
    setFoldedOver([]);
    setNaming(undefined);
    setActing(undefined);
    setActive(null);
    box.current?.parentElement?.scrollTo(0, 0);
    if (back && before.current instanceof HTMLElement) before.current.focus();
  }

  useEffect(() => {
    if (!open) return;
    opened++;
    for (const agent of [...(hosted ? [] : Object.keys(state.agents)), ...(state.cloud ? ['cloud'] : [])]) loadModels(agent);
    // The browser would scroll to hide that the bar pushes the page down.
    const main = form.current!.closest('main')!;
    main.style.overflowAnchor = 'none';
    const outside = (e: PointerEvent) => {
      if (!form.current?.contains(e.target as Element)) close();
    };
    const keys = (e: KeyboardEvent) => {
      const toggle = e.metaKey && e.key.toLowerCase() === 'k';
      if (toggle) e.preventDefault();
      if (toggle || (e.key === 'Escape' && !e.isComposing)) close(true);
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', keys);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', keys);
      setTimeout(() => {
        if (getUi().dialog?.kind !== 'bar') main.style.overflowAnchor = '';
      }, 300); // after it has shrunk
    };
  }, [open]);

  useEffect(() => {
    document.getElementById(`row-${rows[at]?.key}`)?.scrollIntoView({ block: 'nearest' });
  }, [at, menu]);

  function openTask(id: number) {
    setDraft('new', '');
    close();
    goTo(`task/${id}`);
  }

  function openLink(l: Link) {
    window.open(l.url, '_blank', 'noopener,noreferrer');
    setDraft('new', '');
    close();
  }

  /** Without one, closes it. The text keeps the cursor. */
  function openMenu(next?: Menu) {
    flushSync(() => {
      setMenu(next);
      setQuery('');
      setActive(null);
      setActing(undefined);
      if (next) setHidden(false);
    });
    if (next !== 'model' || choices.length <= LONG) box.current?.focus();
  }
  // A list that @ or / opened closes too, and its text stays.
  const toggle = (m: Menu) => {
    if (menu !== m && typedMenu !== m) return openMenu(m);
    openMenu();
    setHidden(true);
  };

  function setName(to?: string) {
    const clean = to?.trim().replace(/\s+/g, ' ');
    if (clean) change({ name: clean });
    flushSync(() => setNaming(undefined));
    box.current?.focus();
    box.current?.setSelectionRange(caret, caret);
  }

  function pickAgent(agent: string) {
    // Closing the dialog returns to the text, as with "Add project".
    if (!standards[agent]) set({ dialog: { kind: 'settings', agent } });
    else change({ agent });
  }

  function pick(row: Row) {
    if (row.off) return;
    if (menu) {
      openMenu();
      return row.pick();
    }
    if (!token || !tagRows.length) return row.pick();
    const kept = text.slice(0, token.start);
    // At once, or fast typing lands in the wrong place.
    flushSync(() => {
      setDraft('new', kept + text.slice(caret).replace(/^ /, ''));
      setCaret(kept.length);
      setActive(null);
      row.pick();
    });
    if (getUi().dialog?.kind !== 'bar' || (token.kind === '/' && row.key === 'name')) return; // the cursor is in the dialog or the name's own field
    box.current?.focus();
    const to = kept.length + (token.kind === '/' && ['model', 'after', 'at'].includes(row.key) ? `/${row.key} `.length : 0);
    box.current?.setSelectionRange(to, to);
  }

  /** Turns what was said into tags. Without `typed` it was a command, which never comes back as text. */
  function tag(to: string, found: Spoken[], unsure: boolean, typed = true) {
    let cursor = box.current?.selectionStart ?? to.length;
    for (const { at, words } of found) if (cursor > at) cursor = Math.max(at, cursor - words.length);
    const { fresh: before, drafts: all } = getUi();
    const options: Fresh = Object.fromEntries(found.map((s) => [s.kind, s.value]));
    const old = timed(placed(quicken(before, options.workflow), options), options);
    const kept = (old.spoken ?? []).filter((s) => s.kind !== 'lead' || !options.lead);
    const fitted = fit(
      limit(before, {
        ...old,
        ...options,
        spoken: typed ? [...kept, ...found.filter((s) => s.kind !== 'after' && (s.kind !== 'at' || !s.phrase.startsWith('/')))] : kept, // a command
        unsure: options.project ? unsure : old.unsure,
      }),
      to,
    );
    if (fitted.text !== to) cursor = fitted.text.length;
    flushSync(() => {
      set({ fresh: unquicken(fitted.fresh), drafts: { ...all, new: fitted.text } });
      setCaret(cursor);
      setActive(null);
    });
    box.current?.setSelectionRange(cursor, cursor);
  }

  /** True if the text had a project or an option in it. */
  function listen(said: string, ended: boolean, unsure: boolean) {
    const now = getUi().fresh;
    if (now.completed) return false;
    const isSet = [
      ...(['workflow', 'mockup', 'save', 'cloud', 'merge', 'lead', 'agent'] as const).filter((k) => now[k]),
      // These words stay text.
      ...(state.cloud ? [] : ['cloud']),
      ...(now.cloud ? ['agent'] : []),
    ];
    const heard = hear(said, state.projects, {
      tasks: state.tasks.filter((t) => !isOver(t)).map((t) => t.id),
      ended,
      set: scoped ? ['project', ...isSet] : isSet,
      ignore: now.ignore ?? [],
      agents: ready,
      agent: now.cloud ? 'cloud' : now.agent,
      workflows: fitting,
      workflow: now.workflow,
      chosen,
      offer,
    });
    if (heard.found.length) tag(heard.text, heard.found, unsure);
    return heard.found.length > 0;
  }

  async function pickFiles() {
    if (!attaching) await adds.pick();
    box.current?.focus();
  }

  /** Adds pasted or dropped files. The browser does not say where a folder is, so that needs the picker. */
  function take(from: DataTransfer) {
    const all = [...from.items].filter((i) => i.kind === 'file');
    const isFolder = (i: DataTransferItem) => !!i.webkitGetAsEntry()?.isDirectory;
    if (all.some(isFolder)) say('The browser does not say where that folder is', { label: 'Choose it', run: () => void pickFiles() });
    adds.copy(all.filter((i) => !isFolder(i)).flatMap((i) => i.getAsFile() ?? []));
  }

  function paste(e: ClipboardEvent<HTMLTextAreaElement>) {
    if (hosted) return;
    const data = e.clipboardData;
    const said = data.getData('text/plain');
    // Office apps add a picture of the text they copy.
    if (data.types.includes('Files') && !(said && data.types.includes('text/html'))) {
      e.preventDefault();
      return take(data);
    }
    const paths = pathsIn(said);
    if (!paths) return;
    e.preventDefault();
    void adds.find(paths).then((found) => {
      if (found) return;
      box.current?.focus();
      document.execCommand('insertText', false, said); // keeps undo, and it is then read like any text
    });
  }

  /** What the button beside the text says. */
  function act() {
    if (at >= 0) pick(rows[at]);
    else if (idle) return;
    else if (!chosen && !saving) openMenu('project');
    else void send();
  }

  /** A dictation app may press Enter by itself, so a project it named needs one more. */
  function enter() {
    if (active === null && !choosing && listen(text, true, false)) return;
    if (at < 0 && fresh.unsure && chosen) set({ fresh: { ...fresh, unsure: false } });
    else act();
  }

  /** The other thing the main button can do. */
  function saveInstead() {
    if (!creating) setMaking(true);
    change({ save: !fresh.save });
    setActing(undefined);
    box.current?.focus();
  }

  const step = (e: Press) => {
    const by = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (!by || !rows.length) return false;
    e.preventDefault();
    const places = rows.length - least; // one more when "none" is a place too
    setActive(((at - least + by + places) % places) + least);
    return true;
  };
  const tags: (ComponentProps<typeof Tag> & { key: string })[] = [];
  if (completed) {
    const remove = () => change({ completed: undefined });
    tags.push({ key: 'completed', tone: 'ok', icon: 'completed', label: 'Completed', onOpen: remove, onRemove: remove });
  }
  if (chosen)
    tags.push({
      key: 'project', tone: 'work', icon: 'at', label: chosen, about: 'Project',
      onOpen: () => toggle('project'),
      onRemove: () => change({ project: undefined }),
    });
  if (none)
    tags.push({
      key: 'project', tone: 'mute', icon: 'unfiled', label: 'No project',
      onOpen: () => toggle('project'),
      onRemove: () => change({ project: undefined }),
    });
  if (fresh.workflow)
    tags.push({
      key: 'workflow', tone: 'need', icon: 'models', label: labelOf(state, fresh.workflow),
      onOpen: () => toggle('workflow'),
      onRemove: () => change({ workflow: undefined }),
    });
  if (fresh.mockup) {
    const remove = () => change({ mockup: false });
    tags.push({ key: 'mockup', tone: 'need', icon: 'layout', label: 'Mockup first', onOpen: remove, onRemove: remove });
  }
  if (fresh.cloud && !hosted) {
    const remove = () => change({ cloud: false });
    tags.push({ key: 'cloud', tone: 'work', icon: 'cloud', label: 'Cloud', onOpen: remove, onRemove: remove });
  }
  if (fresh.merge) {
    const remove = () => change({ merge: undefined });
    tags.push({ key: 'merge', tone: 'work', icon: MERGE[fresh.merge].icon, label: MERGE[fresh.merge].label, onOpen: remove, onRemove: remove });
  }
  if (named)
    tags.push({
      key: 'name', tone: 'work', icon: 'edit', label: fresh.name!, about: 'Short name',
      onOpen: () => setNaming(fresh.name),
      onRemove: () => change({ name: undefined }),
    });
  for (const f of files)
    tags.push({
      key: f.path, tone: 'work', icon: f.kind, label: f.name, title: f.path, about: { image: 'Image', file: 'File', folder: 'Folder' }[f.kind],
      onOpen: () => box.current?.focus(), // one click must not lose a pasted image
      onRemove: () => adds.remove(f.path),
    });
  if (fresh.save) {
    const remove = () => change({ save: false });
    tags.push({ key: 'save', tone: 'ok', icon: 'save', label: 'Save for later', onOpen: remove, onRemove: remove });
  }
  if (fresh.at)
    tags.push({
      key: 'at', tone: 'ok', icon: 'calendar', label: `Start ${whenText(fresh.at)}`,
      onOpen: () => toggle('at'),
      onRemove: () => change({ at: undefined }),
    });
  if (fresh.after !== undefined) {
    const first = state.tasks.find((t) => t.id === fresh.after);
    tags.push({
      key: 'after', tone: 'ok', icon: 'clock', label: `After T${fresh.after}${first ? `, ${first.name}` : ''}`,
      onOpen: () => toggle('after'),
      onRemove: () => change({ after: undefined }),
    });
  }
  const untag = (t: (typeof tags)[number]) => {
    t.onRemove();
    openMenu();
  };
  const gap = between !== undefined && between < tags.length ? between : undefined;
  /** Moves the cursor through the tags, or removes the one beside it. True if that was all the key did. */
  const amongTags = (e: Press<HTMLTextAreaElement>) => {
    if (['Shift', 'Meta', 'Control', 'Alt'].includes(e.key)) return false;
    const plain = !e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey;
    if (gap === undefined) {
      if (e.key !== 'ArrowLeft' || !plain || !tags.length || e.currentTarget.selectionEnd) return false;
      e.preventDefault();
      setBetween(tags.length - 1);
      return true;
    }
    const by = plain ? { ArrowLeft: -1, ArrowRight: 1 }[e.key] : undefined;
    if (!by && e.key !== 'Backspace' && e.key !== 'Delete') {
      setBetween(undefined); // the key is for the text, whose cursor is at its start
      return false;
    }
    e.preventDefault();
    if (by) setBetween(Math.max(0, gap + by)); // past the last tag is the text
    else {
      const gone = e.key === 'Delete' ? gap : gap - 1;
      if (gone < 0) return true;
      untag(tags[gone]);
      setBetween(gone);
      box.current?.setSelectionRange(0, 0); // words that came back moved it
      setCaret(0);
    }
    return true;
  };

  /** Without a project it can only be saved. */
  async function send(save = saving) {
    if (completed || !draftOf('new') || (!chosen && !save) || blocked || stuck || attaching || unset || sending) return;
    const { workflow, mockup, cloud, merge, after, at } = fresh;
    const own = lead ?? (switched ? standard : undefined);
    const data = { title: text, project: chosen ?? '', name: (fresh.name ?? '').trim(), mockup: !!mockup, cloud: !!cloud, automerge: merge && merge === 'auto', workflow, lead: own && cloud ? { ...own, agent: server.id } : own, links, files: files.map((f) => f.path), after, at: at?.at, repeats: at?.repeats };
    if (await task.create(data, !save && !waits)) close();
    else box.current?.focus(); // the disabled button lost it
  }

  const panel = cn('animate-appear border-t border-input bg-card', completed && 'rounded-b-[inherit]'); // then nothing is under it
  const row = (r: Row, n: number) => (
    <Fragment key={r.key}>
      {r.heading && (
        <div role="presentation" className="px-2.5 pt-3 pb-1 text-xs font-label text-muted-foreground">
          {r.heading}
        </div>
      )}
      <div
        id={`row-${r.key}`}
        role="option"
        aria-selected={n === at}
        aria-disabled={r.off}
        onClick={() => pick(r)} // pointing at a row does not change what Enter does
        className="group/row flex min-h-10 cursor-pointer items-center gap-2.75 rounded-lg px-2.5 text-sm font-book transition-colors ease-out hover:bg-accent aria-selected:bg-[color-mix(in_srgb,var(--selection)_10%,var(--card))] aria-selected:inset-ring aria-selected:inset-ring-selection aria-disabled:cursor-default aria-disabled:text-muted-foreground max-sm:gap-1.5"
      >
        {r.show}
        {r.key === modelRows[0]?.key && <Kbd>Tab</Kbd>}
      </div>
    </Fragment>
  );
  const last = rows.at(-1)?.key === NEW ? rows.length - 1 : rows.length;
  const TEXT = open ? 'whitespace-pre-wrap wrap-break-word' : 'whitespace-nowrap';

  return (
    <form
      ref={form}
      aria-label="Search or start a task"
      onSubmit={(e) => e.preventDefault()}
      onBlur={(e) => {
        // Tabbing past the end. A click elsewhere is handled above, and has nothing to go to.
        const to = e.relatedTarget;
        if (to && !e.currentTarget.contains(to)) close();
      }}
      // Buttons leave the cursor in the text.
      onMouseDown={(e) => {
        setBetween(undefined);
        if ((e.target as Element).closest('button, [role=option]')) e.preventDefault();
      }}
      onDragOver={(e) => {
        if (hosted || !e.dataTransfer.types.includes('Files')) return;
        e.preventDefault(); // else the browser opens the file
        setOver(true);
      }}
      onDragLeave={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && setOver(false)}
      onDrop={(e) => {
        if (hosted || !e.dataTransfer.types.includes('Files')) return;
        e.preventDefault();
        setOver(false);
        take(e.dataTransfer);
        box.current?.focus();
      }}
      onClick={(e) => acting && !(e.target as Element).closest('[data-actions]') && setActing(undefined)}
      className={cn(
        'relative border border-input bg-bar transition-[border-color,border-radius] ease-out hover:border-muted-foreground',
        open ? 'rounded-field border-ring shadow-popover' : 'rounded-[32px]',
        over && 'border-work',
      )}
    >
      <div
        onClick={(e) => !(e.target as Element).closest('button, input, textarea') && box.current?.focus()}
        className={cn(
          'flex min-h-14 cursor-text items-center gap-2.5 py-2.5 pr-2.5 pl-4 max-sm:pl-2.5',
          naming !== undefined ? 'max-sm:flex-wrap' : tags.length > 0 && 'flex-wrap',
        )}
      >
        {naming !== undefined ? (
          <span className="shrink-0 text-work max-sm:w-full">Short name</span>
        ) : tags.length ? (
          <div className="flex w-max max-w-full flex-none flex-wrap items-center gap-1.5 max-sm:w-full">
            {tags.map(({ key, ...t }, n) => (
              <Tag
                key={key}
                {...t}
                cursor={n === gap}
                onOpen={() => {
                  if (!open) box.current?.focus();
                  t.onOpen();
                }}
                onRemove={() => untag({ key, ...t })}
              />
            ))}
          </div>
        ) : (
          <Icon name={creating ? 'edit' : 'search'} />
        )}
        <div className={cn('flex flex-1 items-center gap-2.5 max-sm:gap-1', tags.length > 0 && naming === undefined && 'flex-[1_0_min(100%,384px)]')}>
          {naming !== undefined ? (
            <input
              autoFocus
              aria-label="Short name"
              placeholder="Enter a short name…"
              maxLength={NAME_LENGTH}
              value={naming}
              onFocus={(e) => e.currentTarget.select()}
              onChange={(e) => setNaming(e.target.value)}
              onKeyDown={(e) => {
                if (e.nativeEvent.isComposing || !['Enter', 'Tab', 'Escape'].includes(e.key) || e.shiftKey) return;
                e.preventDefault();
                e.stopPropagation(); // the bar stays open
                setName(e.key === 'Escape' ? undefined : naming);
              }}
              className="flex-1 bg-transparent caret-need outline-none placeholder:text-muted-foreground"
            />
          ) : (
            // The text grows, and this scrolls, so the colored links stay under the text.
            <div className={cn('relative flex-1', open && text ? 'max-h-35 overflow-y-auto [scrollbar-width:thin]' : 'overflow-hidden', !text && 'flex min-h-8.5 items-center')}>
              {!text && (
                <Hint
                  key={completed ? 'completed' : none ? NONE : (chosen ?? String(forced))}
                  of={completed ? ['Search, or type @ for a project'] : chosen ? taskHints(ready, fitting, !!hosted) : none ? ['Search, or describe a task to save for later'] : forced ? ['Describe the task…'] : HINTS}
                  from={chosen ? opened - 1 : 0}
                />
              )}
              {links.length > 0 && (
                // A text box has one color, so this shows the text and the box only the cursor.
                <div aria-hidden="true" data-links className={cn('pointer-events-none absolute inset-0', TEXT)}>
                  {pieces(text).map((part, n) =>
                    n % 2 ? (
                      <span key={n} className="rounded-xs bg-work/11 box-decoration-clone text-work ring-1 ring-work/28">
                        {part}
                      </span>
                    ) : (
                      part
                    ),
                  )}
                </div>
              )}
              <textarea
                ref={box}
                id="bar"
                rows={1}
                spellCheck={false}
                onFocus={(e) => {
                  if (!open) before.current = e.relatedTarget;
                  set({ dialog: { kind: 'bar' }, menu: false });
                }}
                aria-label="Search or describe a task"
                aria-describedby={open && links.length ? 'bar-links' : undefined}
                aria-autocomplete="list"
                aria-controls={rows.length ? 'rows' : undefined}
                aria-activedescendant={at >= 0 ? `row-${rows[at].key}` : undefined}
                value={text}
                onChange={(e) => {
                  const said = e.target.value;
                  setDraft('new', said);
                  setCaret(e.target.selectionStart);
                  setActive(null);
                  setHidden(false);
                  setMenu(undefined);
                  if (!said.trim()) {
                    setMaking(false);
                    set({ fresh: { ...getUi().fresh, ignore: [] } });
                  }
                  // Several letters at once were dictated or pasted, so they are complete.
                  else if (!(e.nativeEvent as InputEvent).isComposing) listen(said, said.length > text.length + 1, true);
                }}
                onPaste={paste}
                onBlur={() => setBetween(undefined)}
                onSelect={(e) => setCaret(e.currentTarget.selectionStart)}
                onKeyDown={(e) => {
                  if (e.nativeEvent.isComposing || amongTags(e) || step(e)) return;
                  const tab = e.key === 'Tab' && !e.shiftKey;
                  const { link } = rows[at] ?? {};
                  // With text selected, this copies the text as usual.
                  if (link && e.metaKey && e.key.toLowerCase() === 'c' && e.currentTarget.selectionStart === e.currentTarget.selectionEnd) {
                    e.preventDefault();
                    void copy(link.url);
                  } else if (e.key === 'Escape' && (choosing || modelRows.length || making)) {
                    e.preventDefault();
                    e.stopPropagation(); // the bar stays open
                    if (menu) openMenu();
                    else if (choosing || modelRows.length) setHidden(true);
                    else setMaking(false);
                  } else if (tagRows.length && !menu && tab) {
                    e.preventDefault();
                    pick(rows[at]);
                  } else if (near && tab) {
                    e.preventDefault();
                    tag(near.text, [near.found], false);
                  } else if (modelRows.length && tab) {
                    e.preventDefault();
                    pick(modelRows.find((r) => r.key === rows[at]?.key) ?? modelRows[0]);
                  } else if (
                    e.key === ' ' &&
                    token?.kind === '/' &&
                    (!token.start || token.word === 'name') &&
                    rows[at]?.key === token.word &&
                    !rows[at].off // then it stays text
                  ) {
                    e.preventDefault(); // "/save Fix the footer", typed in one go
                    pick(rows[at]);
                  } else if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    enter();
                  } else if (e.key === 'Backspace' && tags.length && !e.currentTarget.selectionEnd) {
                    e.preventDefault();
                    untag(tags.at(-1)!);
                  }
                }}
                className={cn(
                  'relative block w-full resize-none overflow-hidden bg-transparent outline-none',
                  gap === undefined ? 'caret-need' : 'caret-transparent',
                  TEXT,
                  open ? 'field-sizing-content' : 'h-[1lh]',
                  links.length > 0 && 'text-transparent',
                )}
              />
            </div>
          )}
          {!open && (
            <span aria-hidden="true" className="flex shrink-0 items-center gap-0.5 text-[10px] text-foreground/80 max-sm:hidden">
              {[<Icon key="command" name="command" className="size-3.25" />, 'K'].map((key, n) => (
                <span key={n} className="contents">
                  {n > 0 && '+'}
                  <kbd className="grid size-5 place-items-center rounded-sm bg-black/13 font-sans text-[11px]/none font-label shadow-keycap">
                    {key}
                  </kbd>
                </span>
              ))}
            </span>
          )}
          {open && (text || naming !== undefined) && (
            <button
              type="button"
              aria-label={naming !== undefined ? 'Cancel name' : 'Clear text'}
              onClick={() => {
                if (naming !== undefined) return setName();
                setDraft('new', '');
                set({ fresh: { ...getUi().fresh, ignore: [] } });
                setMaking(false);
                openMenu();
              }}
              className="shrink-0 rounded-lg p-1 text-muted-foreground transition-colors ease-out hover:bg-field hover:text-foreground max-sm:hidden"
            >
              <Icon name="clear" className="size-4" />
            </button>
          )}
          {open && naming !== undefined && (
            <div className="flex shrink-0 items-center gap-1.25">
              <Tool onClick={() => setName()} className="px-2.25">
                Cancel
              </Tool>
              <button
                type="button"
                disabled={!naming.trim()}
                onClick={() => setName(naming)}
                className={cn(PRIMARY, 'min-w-26.25 rounded-lg px-3 disabled:bg-field disabled:text-muted-foreground max-sm:min-w-0 max-sm:px-2.25')}
              >
                Set name
                <Icon name="enter" className="size-4" />
              </button>
            </div>
          )}
          {open && naming === undefined && (
            <SplitButton
              label={label}
              icon="enter"
              disabled={!!idle}
              onClick={act}
              menu={
                splits
                  ? {
                      id: 'task-actions',
                      label: 'Task actions',
                      icon: fresh.save ? 'upward' : 'save',
                      text: fresh.save ? 'Start task' : 'Save for later',
                      onClick: saveInstead,
                    }
                  : undefined
              }
              at={acting}
              onAt={setActing}
              onEscape={() => openMenu()}
            />
          )}
        </div>
      </div>
      <span aria-live="polite" className="sr-only">
        {gap !== undefined && `Cursor ${gap ? `between ${tags[gap - 1].label} and` : 'before'} ${tags[gap].label}`}
      </span>
      {open && links.length > 0 && (
        <span id="bar-links" className="sr-only">
          {`Saves ${links.length === 1 ? 'a link' : `${links.length} links`} with the task`}
        </span>
      )}
      {open && naming === undefined && (
        <>
          {near && (
            <div className={cn(panel, 'p-1.5')}>
              <button
                type="button"
                onClick={() => {
                  tag(near.text, [near.found], false);
                  box.current?.focus();
                }}
                className="flex min-h-10 w-full items-center gap-2.75 rounded-lg px-2.5 text-sm font-book transition-colors ease-out hover:bg-accent"
              >
                <Icon name="at" tone="mute" className="size-4" />
                Use project {String(near.found.value)}
                <Kbd className="ml-auto">Tab</Kbd>
              </button>
            </div>
          )}
          {blocked && !choosing && (
            <p role="status" className={cn(panel, 'px-4 py-3 text-xs text-need')}>
              {hosted
                ? `Tasks in ${chosen} cannot run: ${blocked}. Pick another project or change it under Account.`
                : `${chosen} cannot run in the cloud: ${blocked}. Pick another project or remove Cloud.`}
            </p>
          )}
          {stuck && !choosing && (
            <p role="status" className={cn(panel, 'px-4 py-3 text-xs text-need')}>
              A task in the cloud cannot read files on this computer. Remove them or Cloud.
            </p>
          )}
          {warnings.length > 0 && !choosing && (
            <div role="status" className={cn(panel, 'space-y-1 px-4 py-3 text-xs text-muted-foreground')}>
              {warnings.map(({ text, url }) => (
                <p key={text}>
                  {text}
                  {url && (
                    <>
                      {' '}
                      <External className="underline underline-offset-3" href={url}>
                        Allow access
                      </External>
                    </>
                  )}
                </p>
              ))}
            </div>
          )}
          {starts && (
            <LimitNotice state={state} lead={{ agent: logo, model: current }} className={cn(panel, 'px-4 py-3 text-xs')} />
          )}
          {fresh.unsure && chosen && typed && !choosing && !blocked && (
            <p role="status" className={cn(panel, 'px-4 py-3 text-xs text-muted-foreground')}>
              Press Enter to confirm {chosen}, then again to {fresh.save ? 'save' : 'start'} the task.
            </p>
          )}
          {dropped && !choosing && (
            <p role="status" className={cn(panel, 'px-4 py-3 text-xs text-muted-foreground')}>
              {dropped.label} is {onlyFor(dropped).replace('O', 'o')}, so the lead chooses the workflow.
            </p>
          )}
          {unset && (
            <p role="status" className={cn(panel, 'px-4 py-3 text-xs text-need')}>
              {unsetCommand === 'at'
                ? 'Write a time to come after /at, such as /at 9am or /at every weekday 9am, or remove it.'
                : 'Pick an unfinished task after /after, such as /after T12, or remove it.'}
            </p>
          )}
          {unknown && (
            <p role="status" className={cn(panel, 'px-4 py-3 text-xs text-muted-foreground')}>
              No model matches what follows /model, so it stays in the text.
            </p>
          )}
          {completed && !choosing && !hits.length && (
            <p role="status" className={cn(panel, 'px-4 py-3 text-xs text-muted-foreground')}>
              {typed ? 'No completed task matches. Try another word.' : 'No completed tasks yet.'}
            </p>
          )}
          {(rows.length > 0 || menu) && (
            <div className={panel}>
              <div className="flex items-center gap-2 px-4 pt-3 pb-1 text-xs font-label text-muted-foreground">{heading}</div>
              {menu === 'model' && choices.length > LONG && (
                <div className="flex items-center gap-2.75 px-4 py-2 text-sm">
                  <Icon name="search" tone="mute" className="size-4" />
                  <input
                    autoFocus
                    aria-label="Search models"
                    aria-controls="rows"
                    aria-activedescendant={at >= 0 ? `row-${rows[at].key}` : undefined}
                    placeholder="Search models"
                    value={query}
                    onChange={(e) => {
                      setQuery(e.target.value);
                      setActive(e.target.value ? 0 : null);
                    }}
                    onKeyDown={(e) => {
                      if (e.nativeEvent.isComposing || step(e)) return;
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        act();
                      } else if (e.key === 'Escape') {
                        e.stopPropagation(); // the bar stays open
                        openMenu();
                      }
                    }}
                    className="flex-1 bg-transparent caret-need outline-none placeholder:text-muted-foreground"
                  />
                </div>
              )}
              <div id="rows" role="listbox" aria-label={listName}>
                {last > 0 ? (
                  <div className={cn('overflow-y-auto px-1.5 pt-1 pb-1.5 [scrollbar-color:var(--input)_transparent] [scrollbar-width:thin]', choosing ? 'max-h-[min(260px,34vh)]' : 'max-h-[min(400px,45vh)]')}>
                    {rows.slice(0, last).map(row)}
                  </div>
                ) : (
                  <p className="px-4 pt-3 pb-4.5 text-sm text-muted-foreground">
                    {menu !== 'model' || query
                      ? 'No matches. Try another name.'
                      : list
                        ? `Could not list the models: ${list.error}`
                        : 'Loading models'}
                  </p>
                )}
                {last < rows.length && <div className="border-t p-1.5">{row(rows[last], last)}</div>}
              </div>
            </div>
          )}
          <div className={cn('flex flex-wrap items-center gap-1.25 rounded-b-[inherit] border-t border-input bg-card px-2.5 py-2 max-sm:gap-0.5', completed && 'hidden')}>
            {!scoped && (
              <Tool aria-expanded={(menu ?? typedMenu) === 'project'} onClick={() => toggle('project')}>
                <Icon name="at" className="-mx-0.5 size-4" />
                Project
              </Tool>
            )}
            <Tool aria-expanded={(menu ?? typedMenu) === 'options'} onClick={() => toggle('options')}>
              <Icon name="slash" className="-mx-1.25 size-4" />
              Options
            </Tool>
            <Tool
              title="Workflow"
              aria-label={`Workflow: ${fresh.workflow ? labelOf(state, fresh.workflow) : 'Auto'}`}
              aria-expanded={menu === 'workflow'}
              onClick={() => toggle('workflow')}
            >
              <Icon name="models" className="-mx-0.5 size-4" />
              {fresh.workflow ? labelOf(state, fresh.workflow) : 'Auto'}
            </Tool>
            {!hosted && (
              <Tool title="Add files or folders" aria-label="Add files or folders" disabled={attaching} onClick={() => void pickFiles()}>
                <Icon name="attach" className="size-4" />
              </Tool>
            )}
            <div className="ml-auto flex max-w-full items-center">
              <span className="mr-0.5 shrink-0 text-xs text-muted-foreground">{fresh.cloud && !hosted ? 'Cloud lead' : 'Lead agent'}</span>
              {fresh.cloud ? (
                <span title={`Runs on ${server.label}’s servers`} className="flex shrink-0 items-center pl-1.5">
                  <AgentLogo agent={logo} />
                </span>
              ) : (
                <Tool
                  aria-label={`Agent: ${state.agents[standard.agent] ?? standard.agent}`}
                  aria-expanded={menu === 'agent'}
                  onClick={() => toggle('agent')}
                  className="shrink-0 gap-0 pr-0"
                >
                  <AgentLogo agent={standard.agent} />
                  <Icon name="down" className="size-4" />
                </Tool>
              )}
              <Tool aria-label="Lead model" aria-expanded={menu === 'model'} onClick={() => toggle('model')}>
                <span className="truncate">{model?.label ?? currentId}</span>
              </Tool>
              {efforts.length > 0 && (
                <Tool
                  aria-label="Lead effort"
                  aria-expanded={menu === 'effort'}
                  onClick={() => toggle('effort')}
                  className="ml-1.25 shrink-0 max-sm:ml-0.5"
                >
                  {effortName(effort)}
                </Tool>
              )}
            </div>
          </div>
        </>
      )}
    </form>
  );
}
