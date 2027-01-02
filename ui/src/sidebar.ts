// What the sidebar says about a task: its tab, its icon and its one line. Also the one rule for
// counting tasks, so that the queue, the sidebar and the scoreboard always agree.

import type { Status, Task } from '@/api';
import type { MarkName } from '@/components/icons';
import { byNeed, isOver, type Tone } from '@/format';

export type Tab = 'active' | 'waiting' | 'backlog';
export const TABS: [Tab, string][] = [
  ['active', 'Active'],
  ['waiting', 'Waiting'],
  ['backlog', 'Backlog'],
];

/** The tab of an unfinished task. Blocked ones are active, because they need you to unblock them. */
export function tabOf(t: Task): Tab {
  if (t.card) return 'active';
  if (t.status === 'idle') return t.line === 'Not started' ? 'backlog' : 'waiting';
  return t.status === 'waiting' ? 'waiting' : 'active';
}

/** What the scan of a saved task found, like "3 questions". Empty: not scanned yet. */
export const tagOf = ({ questions: n }: Task) => (n === null ? '' : n ? `${n} ${n === 1 ? 'question' : 'questions'}` : 'Ready');

type Look = { icon: MarkName; tone: Tone; order: number };
const NEED: Look = { icon: 'eye', tone: 'need', order: 0 };
const BAD: Look = { icon: 'minus', tone: 'bad', order: 1 };
const LOOKS: Record<Exclude<Status, 'done' | 'cancelled'>, Look> = {
  need: NEED,
  finished: NEED,
  stopped: BAD,
  blocked: BAD,
  undelivered: { ...BAD, icon: 'retry' },
  working: { icon: 'arc', tone: 'work', order: 2 },
  waiting: { icon: 'clock', tone: 'mute', order: 3 },
  idle: { icon: 'dashed', tone: 'mute', order: 4 },
};
const usual = (status: Status) => LOOKS[status as keyof typeof LOOKS];
/** Any card needs you, also a failure or a reminder. */
export const lookOf = (t: Task) => (t.card ? NEED : usual(t.status));

/** The colors an unfinished task counts for: orange with a card in the queue, red if it is stuck
    without one. With a card and a working agent it has two. */
export const tonesOf = (t: Task) =>
  new Set([lookOf(t).tone, ...(t.agent?.status === 'working' ? ['work' as const] : [])]);

/** What the queue counts: tasks, because one can have two cards. */
export const waitingOn = (tasks: Task[]) => tasks.filter((t) => t.card).length;

/** Compares unfinished tasks: what needs you first, then by the queue. */
export function byLook(...items: Parameters<typeof byNeed>) {
  const then = byNeed(...items);
  return (a: Task, b: Task) => lookOf(a).order - lookOf(b).order || then(a, b);
}

/** Icon, color and meaning of each count. */
const TOTALS: [MarkName, Tone, string][] = [
  ['eye', 'need', 'need you'],
  ['minus', 'bad', 'stopped, blocked or retrying'],
  ['arc', 'work', 'working'],
  ['dashed', 'mute', 'idle or waiting'],
];

/** How many unfinished tasks have each color. */
export function totalsOf(tasks: Task[], idle = 'idle or waiting') {
  const tones = tasks.filter((t) => !isOver(t)).map(tonesOf);
  return TOTALS.map(([icon, tone, words]) => {
    const n = tones.filter((x) => x.has(tone)).length;
    const says = tone === 'mute' ? idle : tone === 'need' && n === 1 ? 'needs you' : words;
    return { icon, tone, n, label: `${n} ${says}` };
  }).filter((x) => x.n);
}

const DOING: Record<string, string> = {
  'Choose the workflow': 'Choosing the workflow',
  Work: 'Working',
  'Find open questions': 'Finding open questions',
  Research: 'Researching',
  Plan: 'Planning',
  Build: 'Building',
  Review: 'Reviewing',
  'Fix review findings': 'Fixing review findings',
  'Make changes': 'Making changes',
  'Run tests': 'Running tests',
  'Run lint': 'Running lint',
  'Run checks': 'Running checks',
};

/** What a working agent does: in its sub-agent's words, or else the step it is at. */
function doingOf(t: Task): string {
  const now = t.steps.filter((s) => s.state === 'now');
  const words = now.findLast((s) => s.agent?.doing)?.agent?.doing;
  if (words) return words[0].toUpperCase() + words.slice(1);
  const step = now.at(-1)?.name ?? 'Work';
  return DOING[step] ?? step; // a step of your own workflow
}

type Part = { text: string; tone: Tone };

/** The line under a task's name: what it needs, what failed, and what its agent does. */
export function partsOf(t: Task): Part[] {
  const parts: Part[] = [];
  const { status, line } = t.agent ?? t;
  // What failed stays red, also with a card.
  const { tone } = t.status === 'stopped' ? BAD : lookOf(t);
  if (t.status === 'finished') parts.push({ text: 'Review finished work', tone });
  else if (t.agent || t.status !== 'working') parts.push({ text: t.line, tone });
  // A failed step that was tried again is old news.
  const failed = t.steps.findLast((s, n) => s.state === 'failed' && !t.steps.slice(n + 1).some((x) => x.name === s.name));
  if (failed) parts.push({ text: `${failed.name} failed`, tone: 'bad' });
  if (t.agent || t.status === 'working') parts.push({ text: line === 'Working' ? doingOf(t) : line, tone: usual(status).tone });
  return parts;
}
