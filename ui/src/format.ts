import type { Added, Doing, Item, ServerState, Status, Step, StepTime, Subagent, Task, Total } from '@/api';
import type { IconName } from '@/components/icons';

export type Tone = 'need' | 'work' | 'ok' | 'bad' | 'mute';
export const TONE: Record<Tone, string> = {
  need: 'text-need',
  work: 'text-work',
  ok: 'text-ok',
  bad: 'text-status-bad',
  mute: 'text-muted-foreground',
};

/** Color, icon, and order in the sidebar (what needs you comes first). */
export const STATUS: Record<Status, { tone: Tone; icon: IconName; order: number }> = {
  need: { tone: 'need', icon: 'need', order: 0 },
  stopped: { tone: 'bad', icon: 'bad', order: 1 },
  finished: { tone: 'ok', icon: 'ok', order: 2 },
  undelivered: { tone: 'need', icon: 'up', order: 3 },
  working: { tone: 'work', icon: 'work', order: 4 },
  idle: { tone: 'mute', icon: 'idle', order: 5 },
  waiting: { tone: 'mute', icon: 'mute', order: 6 },
  blocked: { tone: 'bad', icon: 'block', order: 6 },
  done: { tone: 'ok', icon: 'ok', order: 9 },
  cancelled: { tone: 'mute', icon: 'block', order: 10 },
};

/** Done or cancelled, so nothing more happens to it. */
export const isOver = (t: Task) => t.status === 'done' || t.status === 'cancelled';

const KIND: Record<Item['kind'], [Tone, string]> = {
  decision: ['need', 'Question'],
  push: ['need', 'Approve push'],
  stopped: ['bad', 'Stopped early'],
  reminder: ['mute', 'Reminder'],
  finished: ['ok', 'Finished'],
};

export function kindOf(i: Item): [Tone, string] {
  if (i.failed) return ['bad', i.failed];
  if (i.start) return ['need', 'Did not start'];
  if (i.ready) return ['need', 'Ready to merge'];
  if (i.manual) return ['need', 'Pipeline needs a click'];
  if (i.approval) return ['need', 'Needs approval'];
  if (i.push?.local) return ['need', 'Approve merge'];
  return i.reply ? ['need', 'Reply'] : KIND[i.kind];
}

export function age(stamp: string): string {
  const m = Math.max(0, Math.floor((Date.now() - new Date(stamp).getTime()) / 60_000));
  if (m < 1) return 'now';
  return m < 60 ? `${m}m` : m < 1440 ? `${Math.floor(m / 60)}h` : `${Math.floor(m / 1440)}d`;
}

/** What to show for a task's project. A real name has no spaces. */
export const projectOf = (x: { project: string }) => x.project || 'No project';

const timed = (line: string, since: string | null) =>
  since ? `${line} ${age(since).replace('now', '<1m')}` : line;

/** Says so if the agent works in the cloud, or if cabana cannot check on it there. */
const placed = (t: Task, line: string) =>
  !t.cloud || line !== 'Working' ? line : t.away ? 'Offline, checking again' : 'Working in the cloud';

/** The task's line, with how long the agent has been working. */
export const lineOf = (t: Task) => (t.agent ? t.line : timed(placed(t, t.line), t.working_since));

/** What the agent is doing while a card is open. */
export const agentLineOf = (t: Task) => t.agent && timed(placed(t, t.agent.line), t.working_since);

/** What one agent does, like `Builder: Running tests 4m`. */
export const doingLine = (x: Doing) => timed(x.role ? `${x.role}: ${x.line}` : x.line, x.since);

/** Compares tasks: what needs you first, then the newest. */
export function byNeed(items: Item[]) {
  const first = (t: Task) => items.findIndex((i) => i.task === t.id);
  return (a: Task, b: Task) =>
    STATUS[a.status].order - STATUS[b.status].order ||
    (b.done_at ?? '').localeCompare(a.done_at ?? '') ||
    first(a) - first(b) ||
    b.id - a.id;
}

/** The finished tasks, the most recent first. */
export const completedOf = (tasks: Task[]) =>
  tasks
    .filter((t) => t.status === 'done')
    .sort((a, b) => (b.done_at ?? '').localeCompare(a.done_at ?? '') || b.id - a.id);

/** The day in your time zone: Today, Yesterday, or like "Wednesday, 23 December". */
export function dayOf(stamp: string): string {
  const at = new Date(stamp);
  const now = new Date();
  if (at.toDateString() === now.toDateString()) return 'Today';
  // From the calendar, because a day can have 23 or 25 hours.
  const before = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  if (at.toDateString() === before.toDateString()) return 'Yesterday';
  const part = (options: Intl.DateTimeFormatOptions) => at.toLocaleDateString('en', options);
  const year = at.getFullYear() === now.getFullYear() ? '' : ` ${at.getFullYear()}`;
  return `${part({ weekday: 'long' })}, ${at.getDate()} ${part({ month: 'long' })}${year}`;
}

/** A coming time in your time zone: "at 5:13 PM", or like "on Jan 3 at 5:13 PM" on another day. */
export function timeOf(stamp: string): string {
  const at = new Date(stamp);
  const time = `at ${at.toLocaleTimeString('en', { hour: 'numeric', minute: '2-digit' })}`;
  if (at.toDateString() === new Date().toDateString()) return time;
  return `on ${at.toLocaleDateString('en', { month: 'short', day: 'numeric' })} ${time}`;
}

/** True if every word of `search` is somewhere in `about`. */
export function matches(search: string, about: string): boolean {
  const text = about.toLowerCase();
  return search.toLowerCase().split(/\s+/).every((w) => text.includes(w));
}

// Sub-agent states from the runner. A state not listed here shows its own name.
const AGENT = new Map<string, Tone>([
  ['working', 'work'],
  ['needs_input', 'need'],
  ['done', 'ok'],
  ['stopped', 'bad'],
  ['failed', 'bad'],
]);

function agentLine(a: Subagent): { tone: Tone; text: string } {
  // One that finished reads as ended once its chat is closed, which says nothing new.
  const known = (AGENT.has(a.state) && a.state !== 'needs_input') || (a.state === 'ended' && a.done_at !== null);
  const state = known ? '' : a.state.replaceAll('_', ' ');
  return { tone: AGENT.get(a.state) ?? 'mute', text: [a.doing, state].filter(Boolean).join(', ') };
}

/** How to show a step. The one at hand looks like its task: working, waiting for you or stopped. */
export function stepLine(s: Step, t: Task): { tone: Tone; icon: IconName; text: string; says: string } {
  const agent = s.agent && agentLine(s.agent);
  const about = agent?.text ?? (s.part ? `part ${s.part.number}: ${s.part.name}` : '');
  const text = [about, s.state !== 'next' && s.note].filter(Boolean).join(', ');
  if (s.state === 'done') return { tone: 'ok', icon: 'ok', text, says: 'Done' };
  if (s.state === 'failed') return { tone: 'bad', icon: 'bad', text, says: 'Failed' };
  if (s.state === 'cancelled') return { tone: 'mute', icon: 'block', text, says: 'Cancelled' };
  if (s.state === 'next') return { tone: 'mute', icon: 'idle', text, says: 'Not started' };
  const running = agent && s.agent?.state !== 'done';
  // Your approval waits for you, whatever the agent does meanwhile.
  const status = t.agent && s.name !== 'Your approval' ? t.agent.status : t.status;
  const { tone, icon } = running ? { tone: agent.tone, icon: agent.tone } : STATUS[status];
  return { tone, icon, text, says: 'Now' };
}

/** The steps as the page lists them. One that the lead split into parts holds its rows. */
export function grouped(steps: Step[]): (Step | Step[])[] {
  const split = new Set(steps.filter((s) => s.part).map((s) => s.name));
  const out: (Step | Step[])[] = [];
  for (const s of steps) {
    const last = out.at(-1);
    if (!split.has(s.name)) out.push(s);
    else if (Array.isArray(last) && last[0].name === s.name) last.push(s);
    else out.push([s]);
  }
  return out;
}

/** Where a split step is. A part that failed and was not tried again went on without it. */
export function stateOf(step: Step | Step[]): Step['state'] {
  if (!Array.isArray(step)) return step.state;
  if (step.every((s) => s.state === 'next')) return 'next';
  return step.some((s) => s.state === 'now' || s.state === 'next') ? 'now' : 'done';
}

/** The rows of each round, in order. */
export function roundsOf(rows: Step[]): [number, Step[]][] {
  const rounds = new Map<number, Step[]>();
  for (const s of rows) if (s.part) rounds.set(s.part.round, [...(rounds.get(s.part.round) ?? []), s]);
  return [...rounds].sort(([a], [b]) => a - b);
}

export const partCount = (rows: Step[], done = false) =>
  new Set(rows.filter((s) => s.part && (!done || s.state === 'done')).map((s) => s.part!.number)).size;

/** How many steps are done, like 2/6. */
export function stepCount(steps: Step[]): string {
  const all = grouped(steps);
  return `${all.filter((s) => stateOf(s) === 'done').length}/${all.length}`;
}

/** When a sub-agent began and ended, or now if it still works. Null if that is not known. */
function spanOf(a: Subagent): [number, number] | null {
  const running = a.state === 'working' || a.state === 'needs_input';
  const end = running ? Date.now() : a.done_at && new Date(a.done_at).getTime();
  return a.started_at && end ? [new Date(a.started_at).getTime(), end] : null;
}

/** The time on the clock: what ran at once counts once. The lead works between its sub-agents, so its time is added. */
export function clockTime(rows: Step[]): string {
  const spans = rows.flatMap((s) => (s.agent && spanOf(s.agent) ? [spanOf(s.agent)!] : []));
  const leads = rows.flatMap((s) => s.time ?? []);
  if (!spans.length && !leads.length) return '';
  let total = leads.reduce((sum, t) => sum + msOf(t), 0);
  let until = 0;
  for (const [start, end] of spans.sort(([a], [b]) => a - b)) {
    total += Math.max(0, end - Math.max(start, until));
    until = Math.max(until, end);
  }
  return duration(total);
}

/** How long a sub-agent worked, or has worked so far. Empty if that is not known. */
export function worked(a: Subagent): string {
  const span = spanOf(a);
  return span ? duration(span[1] - span[0]) : '';
}

/** The same for a step without a sub-agent. */
export const stepTime = (t: StepTime) => duration(msOf(t));

const msOf = (t: StepTime) => t.spent * 1000 + (t.since ? Date.now() - new Date(t.since).getTime() : 0);

function duration(ms: number): string {
  const m = Math.floor(ms / 60_000);
  if (m < 1) return '<1m';
  return m < 60 ? `${m}m` : `${Math.floor(m / 60)}h ${m % 60}m`;
}

/** Dollars, like $4.27. */
export const dollars = (usd: number) => (usd > 0 && usd < 0.01 ? '<$0.01' : `$${usd.toFixed(2)}`);

export const totalOf = (cost: Total) => `${cost.complete ? '' : 'at least '}${dollars(cost.usd)}`;

/** The setting that says what the lead runs on. */
export const settingOf = ({ workflows }: ServerState, workflow?: string | null) =>
  workflows.find((w) => w.name === workflow)?.model ?? 'lead';

/** Each agent's standard lead model for a task. '' if it has none set. */
export function standardsOf(state: ServerState, project?: string, workflow?: string | null) {
  const { standards, quick } = state;
  const setting = settingOf(state, workflow);
  const all = standards[setting === 'quick' ? 'lead' : setting];
  const by = all[project ?? ''] ?? all[''];
  if (setting !== 'quick') return by;
  return Object.fromEntries(Object.entries(by).map(([agent, model]) => [agent, model && (quick.models[agent] ?? model)]));
}

/** A workflow's name to show, also after its file is gone. */
export const labelOf = ({ workflows }: ServerState, name: string) =>
  workflows.find((w) => w.name === name)?.label ?? name;

export const FORGE = { github: 'GitHub', gitlab: 'GitLab' };

// The server writes this below your text. See `below` in attached.py.
const ADDED = /(?:^|\n\n)Files from the user, to read for context:\n((?:- \/.* \((?:image|file|folder)\)(?:\n|$))+)$/;

/** What you wrote to an agent, and the files you added to it. */
export function filesIn(text: string): { text: string; files: Added[] } {
  const m = ADDED.exec(text);
  if (!m) return { text, files: [] };
  const files = m[1].trim().split('\n').map((line) => {
    const [, path, kind] = /^- (.*) \((\w+)\)$/.exec(line)!;
    return { path, name: path.split('/').at(-1)!, kind: kind as Added['kind'] };
  });
  return { text: text.slice(0, m.index), files };
}
