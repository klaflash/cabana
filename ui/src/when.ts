import { timeOf } from '@/format';

export const REPEATS = { daily: 'every day', weekdays: 'every weekday', weekly: 'every week' } as const;
export type Repeat = keyof typeof REPEATS;
/** When a task starts by itself. */
export interface When {
  at: string; // ISO
  repeats: Repeat | null;
}

/** Like "at 9:00 AM" or "on Jan 3 at 9:00 AM, every day". */
export const whenText = ({ at, repeats }: When) => `${timeOf(at)}${repeats ? `, ${REPEATS[repeats]}` : ''}`;

const DAYS = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday'];
const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
const DAY = String.raw`(?:on )?(?:daily|weekdays|today|tonight|tomorrow|\d{4}-\d\d-\d\d|(?:${MONTHS.join('|')})[a-z]* \d{1,2}|(?:(?:every|each|next) )?(?:${DAYS.map((d) => `${d}|${d.slice(0, 3)}`).join('|')})|(?:every|each) (?:week)?day)`;
const TIME = String.raw`(?:at )?(?:noon|midnight|\d{1,2}(?::\d\d)? ?[ap]m|\d{1,2}:\d\d)`;
const SAID = new RegExp(`^(?:(?<d1>${DAY})(?: (?<t1>${TIME}))?|(?<t2>${TIME})(?: (?<d2>${DAY}))?)$`);

/** Hours and minutes, or undefined if there is no such time. */
function clock(time: string): [number, number] | undefined {
  const t = time.replace(/^at /, '');
  if (t === 'noon') return [12, 0];
  if (t === 'midnight') return [0, 0];
  const [, h, m, half] = /^(\d+)(?::(\d+))? ?([ap]m)?$/.exec(t)!;
  const hour = Number(h);
  const minute = Number(m ?? 0);
  if (minute > 59 || (half ? hour < 1 || hour > 12 : hour > 23)) return;
  return [half ? (hour % 12) + (half === 'pm' ? 12 : 0) : hour, minute];
}

/** The time that words such as "9am", "tomorrow 14:00", "every weekday at 9am" or "in 2 hours" name.
    A day alone means 9 AM. Undefined: they name none, or one that has passed. */
export function whenOf(said: string, now = new Date()): When | undefined {
  const words = said.toLowerCase().replace(/([ap])\.m\.?/g, '$1m').replace(/[.,]?\s+/g, ' ').replace(/[.]$/, '').trim();
  const soon = /^in (an?|\d{1,3}) (hour|hr|minute|min)s?$/.exec(words);
  if (soon) {
    const n = Number(soon[1]) || (soon[1] === '0' ? 0 : 1);
    return n ? { at: new Date(now.getTime() + n * (soon[2].startsWith('h') ? 60 : 1) * 60_000).toISOString(), repeats: null } : undefined;
  }
  const m = SAID.exec(words)?.groups;
  if (!m) return;
  let day = (m.d1 ?? m.d2)?.replace(/^on /, '');
  const time = m.t1 ?? m.t2;
  if (!time && (day === 'today' || day === 'tonight')) return;
  const hours = clock(time ?? '9am');
  if (!hours) return;
  const dated = /^([a-z]{3})[a-z]* (\d+)$/.exec(day ?? '');
  if (dated && MONTHS.includes(dated[1])) {
    // The next such date, which can be next year.
    const month = MONTHS.indexOf(dated[1]);
    const year = now.getFullYear() + +(new Date(now.getFullYear(), month, Number(dated[2]), ...hours) <= now);
    day = `${year}-${month + 1}-${dated[2]}`;
  }
  const named = day === undefined ? -1 : DAYS.findIndex((d) => [d, d.slice(0, 3)].includes(day.replace(/^(?:every|each|next) /, '')));
  const again = /^(?:every|each) /.test(day ?? '');
  const repeats = day === 'weekdays' || (again && day!.endsWith(' weekday')) ? 'weekdays' : day === 'daily' || (again && day!.endsWith(' day')) ? 'daily' : again ? 'weekly' : null;
  const [year, month, date] = /^\d/.test(day ?? '') ? day!.split('-').map(Number) : [now.getFullYear(), now.getMonth() + 1, now.getDate()];
  const on = (add: number) => new Date(year, month - 1, date + add, ...hours);
  if (on(0).getMonth() !== month - 1) return; // such as February 30
  if (/^\d/.test(day ?? '') || day === 'today' || day === 'tonight') return on(0) > now ? { at: on(0).toISOString(), repeats } : undefined;
  let add = day === 'tomorrow' ? 1 : 0;
  const fits = (at: Date) => at > now && (named < 0 || at.getDay() === named) && (repeats !== 'weekdays' || at.getDay() % 6 !== 0);
  while (!fits(on(add))) add++;
  return { at: on(add).toISOString(), repeats };
}

/** What the list offers before you type a time. */
export const suggestedTimes = (): When[] =>
  ['in 1 hour', 'today 6pm', 'tomorrow 9am', 'monday 9am', 'every day 9am', 'every weekday 9am']
    .map((x) => whenOf(x))
    .filter((x) => x !== undefined)
    .filter((x, i, all) => all.findIndex((y) => y.at === x.at && y.repeats === x.repeats) === i);

/** The longest run of words from `start` that names a time, and where it ends. */
function timeAt(text: string, start: number, now?: Date) {
  const words = [...text.slice(start).split(/[\n,;!?]/)[0].matchAll(/\S+/g)].slice(0, 6);
  for (let n = words.length; n; n--) {
    const last = words[n - 1];
    const end = start + last.index + last[0].length - (/\.$/.test(last[0]) && !/[ap]\.m\.$/i.test(last[0]) ? 1 : 0);
    const when = whenOf(text.slice(start, end), now);
    if (when) return { when, end };
  }
}

/** After /at: the time it names, or some to pick from while there is none yet. */
export function whenAt(text: string, caret: number) {
  const m = [...text.slice(0, caret).matchAll(/(?<=^|\s)\/at\s+/gi)].at(-1);
  if (!m) return;
  const start = m.index + m[0].length;
  if (caret === start) return { from: m.index, length: m[0].length, times: suggestedTimes() };
  const found = timeAt(text, start);
  return found && { from: m.index, length: found.end - m.index, times: [found.when] };
}

/** "start it tomorrow at 9am", said or pasted. The time must end the phrase, so "start it at 9am jobs" is text. */
export function spokenTime(text: string, ended: boolean) {
  for (const m of text.matchAll(/(?<=^|[\s,.;:!?])(?:\/at|slash at|start (?:it|this))\s+(?!after\b)/gi)) {
    const found = timeAt(text, m.index + m[0].length);
    if (!found) continue;
    const rest = text.slice(found.end);
    if (/^(?:[,;!?\n]|\.\s)/.test(rest) || (ended && /^[\s.]*$/.test(rest))) return { from: m.index, length: found.end - m.index, when: found.when };
  }
}

/** There is an /at in the text that set nothing. */
export const unsetAt = (text: string) => /(?:^|\s)\/at(?:\s|$)/i.test(text);
