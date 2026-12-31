import type { Model } from '@/api';

/** Finds models by typed or dictated names, such as "opus", "opus 5.6 low" or "opus five point six". */

export interface Choice {
  value: string; // like `claude-opus-5-6@low`
  label: string;
  effort: string; // what the value adds to the label
  words: string[];
}

const EFFORTS: Record<string, string> = { '': 'Default', xhigh: 'Extra high' };
export const effortName = (e: string) => EFFORTS[e] ?? e[0].toUpperCase() + e.slice(1);

/** `claude-opus-5-6@low` is a model and its effort. */
export function split(value: string): [string, string] {
  const [id, effort = ''] = value.split('@');
  return [id, effort];
}
/** The model without its effort and speed, because a plan's limit is for all of them. The same as
    plan_model() in src/cabana/runner/base.py. */
export const planModel = (value: string) =>
  split(value)[0]
    .replace(/^cursor-/, '')
    .replace(/-fast$/, '')
    .replace(/-thinking(?=-|$)/, '')
    .replace(/-(none|minimal|low|medium|high|xhigh|extra-high|(?<!codex-)max)$/, '');

/** The efforts to pick from, with '' for the agent's own default, unless the model has a standard one. */
export const effortsOf = (m: Model | null | undefined, current: string) => [
  ...new Set([...(m?.efforts.length && !m.standard ? [''] : []), ...(m?.efforts ?? []), ...(current ? [current] : [])]),
];
/** The same effort on another model, or its standard one. */
export const effortOn = (m: Model, effort: string) => (m.efforts.includes(effort) ? effort : m.standard);
export const joined = (id: string, effort: string) => (effort ? `${id}@${effort}` : id);

const RANK = ['none', 'minimal', 'low', 'medium', 'high', 'extra', 'max', 'ultra', 'persistent'];
const DIGITS = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine'];
const NOISE = new Set(['claude', '1m', '300k']); // part of a name that nobody has to say
// Words in names that say nothing about which model it is.
const COMMON = new Set([...RANK, ...NOISE, 'auto', 'model', 'thinking', 'no', 'fast', 'mini', 'nano', 'flash', 'pro']);
const AUTO = 'auto';
const isNumber = (word: string) => /^\d/.test(word);

/** The words of a name, however it was said: "Opus 5.6", "opus-5-6" and "opus five point six" are the same. */
function wordsOf(name: string): string[] {
  return name
    .toLowerCase()
    .replace(new RegExp(`\\b(?:${DIGITS.join('|')})\\b`, 'g'), (w) => String(DIGITS.indexOf(w)))
    .replace(/(\d)\s+(?:point|dot)\s+(?=\d)/g, '$1.')
    .replace(/\bxhigh\b/g, 'extra high')
    .replace(/\bv(?=\d)/g, '')
    .replace(/(?<![\d.])(\d)[\s-]+(\d)(?![\d.\w])/g, '$1.$2')
    .split(/[^\p{L}\p{N}.]+/u)
    .map((w) => w.replace(/^\.+|\.+$/g, ''))
    .filter(Boolean);
}
const said = (words: string[]) => words.filter((w) => !NOISE.has(w));

/** What you can pick. An agent that takes the effort apart gets one for each effort too. */
export function choicesOf(models: Model[], current: string): Choice[] {
  const effort = split(current)[1];
  return models.flatMap((m) => {
    const kept = effortOn(m, effort);
    const base = { value: joined(m.id, kept), label: m.label, effort: kept && effortName(kept), words: wordsOf(m.label) };
    const each = m.efforts.map((e) => ({
      value: joined(m.id, e),
      label: `${m.label} ${effortName(e)}`,
      effort: '',
      words: [...base.words, ...wordsOf(e)],
    }));
    return [base, ...each];
  });
}

/** Whether one letter is wrong, missing, extra or swapped with the next. */
function near(a: string, b: string): boolean {
  if (a.length < 4 || isNumber(a) || isNumber(b) || Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  while (i < a.length && a[i] === b[i]) i++;
  const [x, y] = [a.slice(i), b.slice(i)];
  return (
    x.slice(1) === y.slice(1) || x === y.slice(1) || x.slice(1) === y || (x[0] === y[1] && x[1] === y[0] && x.slice(2) === y.slice(2))
  );
}

/** 0: no match, 1: almost, 2: every word is in the name. The last word may be unfinished. */
function score(choice: Choice, query: string[], partial: boolean): number {
  const left = [...choice.words];
  let sure = 2;
  for (const [n, q] of query.entries()) {
    let at = left.indexOf(q);
    if (at < 0 && partial && n === query.length - 1) at = left.findIndex((w) => w.startsWith(q));
    // Auto hands the choice to Cursor, so a typo never leads to it.
    if (at < 0 && choice.words[0] !== AUTO) {
      at = left.findIndex((w) => near(q, w));
      sure = 1;
    }
    if (at < 0) return 0;
    left.splice(at, 1);
  }
  return sure;
}

const same = (a: string[], b: string[]) => a.length === b.length && [...a].sort().join(' ') === [...b].sort().join(' ');

/** The models that match, the best first: the whole name, then the newest and plainest. Auto is last. */
export function search(choices: Choice[], text: string, partial = true): Choice[] {
  const query = wordsOf(text);
  const effort = query.some((q) => RANK.includes(q));
  const key = (c: Choice): number[] => {
    const version = Number(c.words.find((w) => /^\d(\.\d+)?$/.test(w)) ?? 0);
    const rank = Math.max(...c.words.map((w) => RANK.indexOf(w)));
    const extra = c.words.filter((w) => !NOISE.has(w) && !RANK.includes(w)).length;
    const auto = c.words[0] === AUTO ? 1 : 0;
    return query.length
      ? [same(said(c.words), said(query)) ? 0 : 1, auto, -score(c, query, partial), -version, extra, rank]
      : [auto];
  };
  const seen = new Set<string>(); // without an effort in the text, each model shows once
  return choices
    .filter((c) => score(c, query, partial))
    .filter((c) => effort || (!seen.has(split(c.value)[0]) && seen.add(split(c.value)[0])))
    .map((c) => ({ c, k: key(c) }))
    .sort((a, b) => a.k.map((x, n) => x - b.k[n]).find((d) => d) ?? 0)
    .map(({ c }) => c);
}

/** The one model with exactly this name. "Claude" and "1M" may be left out. */
export function named(choices: Choice[], text: string): Choice | undefined {
  const query = said(wordsOf(text));
  return choices.find((c) => query.length > 0 && same(said(c.words), query));
}

/** Names such as opus and gpt, without versions and efforts. */
const families = (choices: Choice[]) => new Set(choices.flatMap((c) => c.words.filter((w) => !isNumber(w) && !COMMON.has(w))));

/** How many models the text talks about. */
export function mentions(choices: Choice[], text: string): number {
  const known = families(choices);
  const words = wordsOf(text);
  // "GPT-6.2-Sol" is one model with two such words.
  const prefix = (n: number) => words[n] === 'gpt' && isNumber(words[n + 1] ?? '') && known.has(words[n + 2]);
  return words.filter((w, n) => known.has(w) && !prefix(n)).length;
}

const CUE = String.raw`(?:(?:use|using|with|on)\s+(?:the\s+)?)?`;
/** What a sentence can be to set the model: the name alone, or with one of these words. */
const PHRASE = new RegExp(String.raw`^(?:and\s+)?(?:(?:\/|slash\s+)model\s+|${CUE}(?:model\s+)?)(.+?)(\s+model)?$`, 'i');

/** A sentence, or a part between commas, that is only the full name of a model. */
export function ordered(choices: Choice[], part: string): Choice | undefined {
  const m = PHRASE.exec(part);
  const choice = m && named(choices, m[1]);
  // "Auto" is an ordinary word, so it needs "model" beside it.
  return choice && (choice.words[0] !== AUTO || /\bmodel\b/i.test(part)) ? choice : undefined;
}

export interface Hit {
  from: number;
  length: number;
  rows: Choice[];
  blank?: boolean; // no name typed yet
}

/** After /model: the longest run of words that matches something. */
export function command(choices: Choice[], text: string, caret: number): Hit | undefined {
  const m = [...text.slice(0, caret).matchAll(/(?<=^|\s)(?:\/|slash\s+)model\s+/gi)].at(-1);
  if (!m) return;
  const start = m.index + m[0].length;
  const words = [...text.slice(start).split(/[\n,;:!?]/)[0].matchAll(/\S+/g)].slice(0, 7);
  if (!words.length) return caret === start ? { from: m.index, length: m[0].length, rows: search(choices, ''), blank: true } : undefined;
  for (let n = words.length; n; n--) {
    const end = start + words[n - 1].index + words[n - 1][0].length;
    const rows = search(choices, text.slice(start, end), end === caret);
    if (rows.length) return { from: m.index, length: end - m.index, rows };
  }
}

/** The model named just before the cursor in an ordinary sentence. Only a suggestion, and never Auto. */
export function suggested(choices: Choice[], text: string, caret: number): Hit | undefined {
  if (/^[\w-]/.test(text.slice(caret))) return; // inside a word
  const line = text.slice(0, caret).split('\n').at(-1)!;
  const words = [...line.matchAll(/[^\s,;:!?]+/g)].slice(-7);
  const known = families(choices);
  for (let n = 0; n < words.length; n++) {
    const phrase = line.slice(words[n].index).trimEnd();
    if (/[,;:!?]/.test(phrase)) continue;
    const name = phrase.replace(/\s+model$/i, '');
    const query = wordsOf(name);
    // Almost right is enough only with a version, or "table" would suggest Fable.
    const family = query.some((q) => known.has(q));
    if (!family && !query.some(isNumber)) continue;
    if (NOISE.has(query[0]) && !family) continue;
    const rows = search(choices, name).filter((c) => c.words[0] !== AUTO && (family || !isOnlyCommon(query)));
    if (!rows.length) continue;
    const cue = new RegExp(String.raw`(?<=^|\s)${CUE}$`, 'i').exec(line.slice(0, words[n].index))?.[0].length ?? 0;
    const from = caret - line.length + words[n].index - cue;
    return { from, length: phrase.length + cue, rows };
  }
}
const isOnlyCommon = (query: string[]) => query.every((q) => isNumber(q) || COMMON.has(q));
