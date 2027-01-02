import type { Lead, Task } from '@/api';
import { isOver, matches } from '@/format';
import { type Choice, mentions, ordered } from '@/models';
import { spokenTime, type When } from '@/when';

/** Finds the project and options in plain words, such as "in cabana, fix the footer, make it simple".
    Made for dictation apps, which cannot type @ or / well. */

/** What the words set. `at` is where they were, and `words` is exactly what left the text. */
export type Spoken = { at: number; words: string; phrase: string } & (
  | { kind: 'project'; value: string }
  | { kind: 'workflow'; value: string }
  | { kind: 'lead'; value: Lead }
  | { kind: 'agent'; value: string }
  | { kind: 'after'; value: number }
  | { kind: 'at'; value: When }
  | { kind: 'merge'; value: 'auto' | 'ask' }
  | { kind: 'mockup' | 'save' | 'cloud'; value: true }
);
type Meaning = Pick<Spoken, 'kind' | 'value'>;

const LEAD = String.raw`(?:(?:in|for|at)\s+|@)`;
const REPO = String.raw`\s+(?:project|repo|repository)`;
/** "Project" may also come before the name, as in "in the project goals". */
const NAMED = String.raw`(?:the\s+)?(?:project|repo|repository)\s+`;
/** What you may say before the project, only at the start: later it is about the work. */
const OPENING = String.raw`(?:create\s+(?:a\s+)?(?:new\s+)?(?:task|project)\s+)?`;
const START = String.raw`(?<=^|[\s,.;:!?])`;
/** A workflow's name may be said with spaces for its hyphens. The longest first. */
const optionsOf = (workflows: string[]) => new RegExp(
  `${START}(?:(?:make (?:it|this)|(slash)) (${[...workflows].sort((a, b) => b.length - a.length).map((w) => w.replaceAll('-', '[ -]')).join('|') || '(?!)'})|with a (mock-?up)|slash (mock-?up)|save (?:it|this) for (later)|slash (save)|slash (cloud)|run (?:it|this) in the (cloud)|slash (auto[ -]?merge|ask)|slash (claude|cursor|codex)(?: code)?)(?![\\w-])`,
  'gi',
);

/** The word after the slash for an agent: `claude` for claude-code. */
export const commandOf = (agent: string) => agent.split('-')[0];

/** The end of a phrase. While you type, the end of the text may be the middle of a word. */
const stop = (ended: boolean) => String.raw`(?=[,;:!?]|\.(?:\s|$)|[ \t]*\n${ended ? String.raw`|\s*$` : ''})`;

/** The letters of a name, with any spaces or hyphens between them. */
const loose = (name: string) => (name.match(/[\p{L}\p{N}]/gu) ?? []).join('[ ._-]*');
const plain = (name: string) => name.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
const keyOf = (phrase: string) => phrase.toLowerCase().trim();
/** You put this project back, maybe with its opening: then "in cabana" alone stays text too. */
const refused = (phrase: string, ignore: string[]) => ignore.some((i) => i === keyOf(phrase) || i.endsWith(` ${keyOf(phrase)}`));

/** Takes the phrase out, with the punctuation that joined it to the rest. */
export function cut(text: string, from: number, length: number, meaning: Meaning): { text: string; found: Spoken } {
  const phrase = text.slice(from, from + length);
  const before = text.slice(0, from).replace(/(?:[\s,;]+and)?[\s,;]*$/i, '');
  let after = text.slice(from + length);
  if (!before || /[.!?]$/.test(before)) after = after.replace(/^[,.;:!?]+/, '');
  if (!before) after = after.trimStart();
  const words = text.slice(before.length, text.length - after.length);
  return { text: before + after, found: { ...meaning, at: before.length, words, phrase: keyOf(phrase) } as Spoken };
}

function option(text: string, agents: string[], workflows: string[], ended: boolean, set: ReadonlySet<string>, ignore: string[]) {
  const end = new RegExp(`^${stop(ended)}`);
  for (const m of text.matchAll(optionsOf(workflows))) {
    const [phrase, slash, workflow, , mockup, , save, cloud, , merge, named] = m;
    const agent = named && agents.find((a) => commandOf(a) === named.toLowerCase());
    if (named && !agent) continue;
    // "Make it simple to use" is about the work. After "slash" it can only be an option.
    const spoken = slash || mockup || save || cloud || merge || agent;
    const rest = text.slice(m.index + phrase.length);
    if (!end.test(rest) && !(spoken && /^\s/.test(rest))) continue;
    const meaning = (
      workflow
        ? { kind: 'workflow', value: workflow.toLowerCase().replaceAll(' ', '-') }
        : agent
          ? { kind: 'agent', value: agent }
          : merge
          ? { kind: 'merge', value: /ask/i.test(merge) ? 'ask' : 'auto' }
          : { kind: /mock/i.test(phrase) ? 'mockup' : /cloud/i.test(phrase) ? 'cloud' : 'save', value: true }
    ) as Meaning;
    if (set.has(meaning.kind) || ignore.includes(keyOf(phrase))) continue;
    return cut(text, m.index, phrase.length, meaning);
  }
}

const AFTER = String.raw`(?:\/after|slash after|start (?:it|this) after)`;

/** "/after T12": a whole task number, so it needs no pick from the list. */
function after(text: string, tasks: number[], ended: boolean, ignore: string[]) {
  for (const m of text.matchAll(new RegExp(String.raw`${START}${AFTER}\s+t ?(\d+)(?:(?=\s)|${stop(ended)})`, 'gi'))) {
    const id = Number(m[1]);
    if (tasks.includes(id) && !ignore.includes(keyOf(m[0]))) return cut(text, m.index, m[0].length, { kind: 'after', value: id });
  }
}

function timed(text: string, ended: boolean, ignore: string[]) {
  const t = spokenTime(text, ended);
  if (t && !ignore.includes(keyOf(text.slice(t.from, t.from + t.length)))) return cut(text, t.from, t.length, { kind: 'at', value: t.when });
}

/** After /after: the unfinished tasks that the longest run of words matches. */
export function afterAt(tasks: Task[], text: string, caret: number) {
  const m = [...text.slice(0, caret).matchAll(/(?<=^|\s)\/after\s+/gi)].at(-1);
  if (!m) return;
  const open = tasks.filter((t) => !isOver(t));
  const start = m.index + m[0].length;
  if (caret === start) return { from: m.index, length: m[0].length, tasks: open };
  const words = [...text.slice(start).split(/[\n,;:!?]/)[0].matchAll(/\S+/g)];
  for (let n = words.length; n; n--) {
    const end = start + words[n - 1].index + words[n - 1][0].length;
    const said = text.slice(start, end);
    const found = open.filter((t) => matches(said, `T${t.id} ${t.name} ${t.title}`));
    const exact = (t: Task) => +(`t${t.id}` === said.toLowerCase());
    if (found.length) return { from: m.index, length: end - m.index, tasks: found.sort((a, b) => exact(b) - exact(a)) };
  }
}

/** There is an /after in the text that set nothing. */
export const unsetAfter = (text: string) => /(?:^|\s)\/after(?:\s|$)/i.test(text);

/** The task's agent, or "cloud", and the models it offers. */
export type Offer = (project: string | undefined, agent: string | undefined, workflow: string | undefined) => { agent: string; choices: Choice[] };

/** A model's full name, as a sentence or between commas. A text about several models sets none. */
function lead(text: string, { agent, choices }: ReturnType<Offer>, ended: boolean, ignore: string[]) {
  if (mentions(choices, text) > 1) return;
  for (const m of text.matchAll(/(?<=^|[,;:!?\n]|\.\s)[^,;:!?\n]+?(?=[,;:!?\n]|\.(?:\s|$)|$)/g)) {
    const part = m[0].trim();
    const from = m.index + m[0].indexOf(part);
    // "opus 5" may still become "opus 5.6".
    if (!part || (!ended && /^\.?\s*$/.test(text.slice(from + part.length)))) continue;
    const choice = ignore.includes(keyOf(part)) ? undefined : ordered(choices, part);
    if (choice) return cut(text, from, part.length, { kind: 'lead', value: { agent, model: choice.value } });
  }
}

function project(text: string, projects: string[], ended: boolean, ignore: string[]) {
  // The longest first, so "in cabana ui" is not taken for "cabana".
  for (const name of [...projects].sort((a, b) => plain(b).length - plain(a).length)) {
    const letters = loose(name);
    if (!letters) continue;
    // While you type "in cabana", it may still become "in cabana-ui".
    const unsure = !ended && projects.some((p) => p !== name && plain(p).startsWith(plain(name)));
    const said = `${LEAD}(?:the ${letters}${REPO}|(?:${NAMED})?${letters}(?:${REPO})?)`;
    const tries = [
      new RegExp(String.raw`^\s*(${OPENING}${said})(?:${stop(ended)}${unsure ? '' : String.raw`|(?=\s)`})`, 'iu'),
      new RegExp(String.raw`^\s*(${letters})(?=\s*:\s)`, 'iu'),
      ...(ended ? [new RegExp(String.raw`${START}(${said})(?=[\s.!?]*$)`, 'iu')] : []),
    ];
    for (const t of tries) {
      const m = t.exec(text);
      if (!m || refused(m[1], ignore)) continue;
      return cut(text, m.index + m[0].indexOf(m[1]), m[1].length, { kind: 'project', value: name });
    }
  }
}

/** Every option and project in the text, and the text without them. `ended` means that nothing more
    is being typed. What is already `set` stays in the text, and so does a phrase you put back. */
export function hear(
  text: string,
  projects: string[],
  { tasks, agents, agent, workflows, workflow, ended, set, ignore, chosen, offer }: { tasks: number[]; agents: string[]; agent?: string; workflows: string[]; workflow?: string; ended: boolean; set: Iterable<string>; ignore: string[]; chosen?: string; offer: Offer },
) {
  const done = new Set(set);
  const found: Spoken[] = [];
  for (;;) {
    // The model comes last, because the project and the agent decide which ones there are.
    const next =
      (done.has('after') ? undefined : after(text, tasks, ended, ignore)) ??
      (done.has('at') ? undefined : timed(text, ended, ignore)) ??
      option(text, agents, workflows, ended, done, ignore) ??
      (done.has('project') ? undefined : project(text, projects, ended, ignore)) ??
      (done.has('lead') ? undefined : lead(text, offer(chosen, agent, workflow), ended, ignore));
    if (!next) return { text, found };
    text = next.text;
    found.push(next.found);
    done.add(next.found.kind);
    if (next.found.kind === 'project') chosen = next.found.value;
    if (next.found.kind === 'agent') agent = next.found.value;
    if (next.found.kind === 'cloud') {
      agent = 'cloud'; // it has its own models
      done.add('agent');
    }
    if (next.found.kind === 'workflow') workflow = next.found.value;
  }
}

/** Puts the words back where they were, or at the end if the text got shorter. */
export function unhear(text: string, { at, words }: Spoken) {
  if (!at) return words + text;
  const end = text.length - (/[\s.!?]*$/.exec(text)?.[0].length ?? 0);
  // You may have edited the text since: never split a word.
  const to = at < end && /^[\s,.;:!?]/.test(text.slice(at)) ? at : end;
  return text.slice(0, to) + words + text.slice(to);
}

/** How many letters to change, add or remove. */
function distance(a: string, b: string) {
  let row = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    const next = [i];
    for (let j = 1; j <= b.length; j++)
      next[j] = Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    row = next;
  }
  return row[b.length];
}

/** A project whose name sounds almost like what you said, such as "in orc". Only a suggestion. */
export function almost(text: string, projects: string[], ignore: string[]) {
  const word = String.raw`[\p{L}\p{N}._-]*[\p{L}\p{N}]`;
  let best: { text: string; found: Spoken; off: number } | undefined;
  for (let n = 3; n; n--) {
    const words = String.raw`(${word}(?:\s+${word}){${n - 1}})`;
    // First without "project", which may be part of the name.
    for (const t of ['', NAMED].flatMap((named) => [
      new RegExp(String.raw`^\s*(${OPENING}${LEAD}${named}${words})(?=[\s,.;:!?]|$)`, 'iu'),
      new RegExp(String.raw`${START}(${LEAD}${named}${words})(?=[\s.!?]*$)`, 'iu'),
    ])) {
      const m = t.exec(text);
      if (!m || refused(m[1], ignore)) continue;
      for (const name of projects) {
        const off = distance(plain(m[2]), plain(name));
        const most = plain(name).length < 4 ? 0 : plain(name).length < 7 ? 1 : 2;
        if (off > most || (best && best.off <= off)) continue;
        const from = m.index + m[0].indexOf(m[1]);
        best = { ...cut(text, from, m[1].length, { kind: 'project', value: name }), off };
      }
    }
  }
  return best;
}
