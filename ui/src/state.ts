// Everything the page shows and what you can do to it. Drafts live here, above the pages, so moving
// between pages keeps them.

import { useEffect, useSyncExternalStore } from 'react';
import { flushSync } from 'react-dom';
import { toast } from 'sonner';
import { type Added, type Asking, type Detail, elsewhere, get, type Model, type Item, type Lead, listen, type Past, type ServerState, type Settings, type Setup, post as call, send, type Task, upload } from '@/api';
import { REACTIONS, type Reaction } from '@/components/robot';
import { filesIn, isOver, labelOf } from '@/format';
import type { Spoken } from '@/spoken';
import { type Repeat, type When, whenText } from '@/when';

/** An item's ID, one of its questions like 31.2 as text, a task's ID like T5, "new", "settings" or "project". */
export type Key = number | string;

export type OpenDialog =
  | { kind: 'bar' } // the bar at the top is open
  // agent: opens at its models. "cloud" is one here. workflow: shows its steps
  | { kind: 'settings'; agent?: string; at?: 'Guide' | 'Workflows'; workflow?: string; closed?: () => void }
  | { kind: 'project'; added?: (name: string) => void } // add one
  | { kind: 'link' | 'delete'; task: number }
  | { kind: 'revert'; task: number }
  | { kind: 'at'; task: number; at: string | null; repeats: Repeat | null }
  | { kind: 'close' | 'done'; task: number; working: boolean }
  | { kind: 'table'; html: string }
  | { kind: 'cancel'; task: number; working: boolean; pr: boolean };

/** The models of one agent. */
export type Listed = { models: Model[]; error?: string };

interface Ui {
  server: ServerState | null; // the last state from the server
  lost: boolean; // the stream is down
  gone: boolean; // for longer than a restart takes
  outdated: boolean; // the server has a newer page than this one
  hash: string; // which page
  open: number | null | undefined; // expanded item. undefined: open the first. null: you closed it
  picks: Record<Key, string | undefined>;
  at: Record<number, number | undefined>; // the question a card with several shows, from 0
  drafts: Record<Key, string>;
  files: Record<Key, Added[] | undefined>; // added to a draft. Those of a new task are in `fresh`
  edits: Record<number, string | undefined>; // by task, its text while you change it
  busy: ReadonlySet<Key>;
  shut: ReadonlySet<string>; // projects folded in the sidebar, like "waiting/app"
  flippedSections: ReadonlySet<string>; // on a task page, opened or closed by you
  sizes: Record<string, { width: number; height: number }>; // what each mockup frame reported
  linksTab: string | null; // the one you used last
  catalogs: Record<string, Listed | undefined>; // by agent
  completed: Record<number, Past | undefined>; // by task, once a page needs them
  menu: boolean; // the sidebar in a narrow window
  dialog: OpenDialog | null;
  // The new task's options, like its draft. No workflow: the lead chooses.
  fresh: {
    project?: string; // empty: "No project" was picked
    name?: string;
    mockup?: boolean;
    cloud?: boolean; // on its provider's servers, which have their own models. Always, if hosted
    merge?: 'auto' | 'ask'; // of routine pushes. Without it, as the settings say
    workflow?: string;
    agent?: string; // replaces the project's agent
    lead?: Lead; // counts only while the task is on the same agent. "cloud" is one here
    save?: boolean;
    files?: Added[]; // for its agents to read
    after?: number; // it starts once this task is done
    at?: When; // or at this time
    completed?: boolean; // no new task: search only the finished ones
    spoken?: Spoken[]; // set by words in the text, which come back if you remove it
    ignore?: string[]; // words you put back
    unsure?: boolean; // the project came from the text, and Enter has not confirmed it
    dropped?: string; // the workflow that ended because it is not for the project
  };
  handoff: number | null; // the task you just submitted, while its page plays the handoff
  reaction: { pose: Reaction; turn: number } | null; // what the robot in the logo plays once
  minute: number; // changes now and then, to redraw ages
}

let ui: Ui = {
  server: null,
  lost: false,
  gone: false,
  outdated: false,
  hash: location.hash,
  open: undefined,
  picks: {},
  at: {},
  drafts: {},
  files: {},
  edits: {},
  busy: new Set(),
  shut: new Set(),
  flippedSections: new Set(),
  sizes: {},
  linksTab: null,
  catalogs: {},
  completed: {},
  menu: false,
  dialog: null,
  fresh: {},
  handoff: null,
  reaction: null,
  minute: 0,
};
const listeners = new Set<() => void>();

export const getUi = () => ui;
export function set(change: Partial<Ui>): void {
  ui = { ...ui, ...change };
  if (ui.server?.hosted && !ui.fresh.cloud) ui = { ...ui, fresh: { ...ui.fresh, cloud: true } };
  for (const f of listeners) f();
}
function subscribe(f: () => void) {
  listeners.add(f);
  return () => listeners.delete(f);
}
export const useUi = () => useSyncExternalStore(subscribe, getUi);

export function toggled<T>(from: ReadonlySet<T>, x: T): Set<T> {
  const out = new Set(from);
  if (!out.delete(x)) out.add(x);
  return out;
}

// ---------- which page ----------

export const taskId = () => Number(/^#task\/(\d+)$/.exec(ui.hash)?.[1]) || null;
export const onLinks = () => ui.hash === '#links';
export const onCompleted = () => /^#completed(\/|$)/.test(ui.hash);
export const onSetup = () => ui.hash === '#setup';
/** Any address that is no other page. */
export const onQueue = () => !taskId() && !onLinks() && !onCompleted() && !onSetup();
/** The page of finished tasks, or its tab for one project. Compare these addresses, never decode one. */
export const completedHref = (project?: string) => `#completed${project ? `/${encodeURIComponent(project)}` : ''}`;

const LINKS_TAB = 'links-tab';
export function pickLinksTab(id: string): void {
  set({ linksTab: id });
  try {
    localStorage.setItem(LINKS_TAB, id);
  } catch {
    // Storage may be blocked. The choice still holds for this page.
  }
}
try {
  ui.linksTab = localStorage.getItem(LINKS_TAB);
} catch {
  // The first tab opens.
}

const FOLDED = 'cabana.folded';
export function fold(key: string): void {
  set({ shut: toggled(ui.shut, key) });
  try {
    localStorage.setItem(FOLDED, JSON.stringify([...ui.shut]));
  } catch {
    // As above.
  }
}
try {
  ui.shut = new Set(JSON.parse(localStorage.getItem(FOLDED) ?? '[]') as string[]);
} catch {
  // Every project is open.
}

/** From a notification: open this item in the queue. */
const linkedItem = () => Number(/^#item\/(\d+)$/.exec(ui.hash)?.[1]) || null;

export const endHandoff = () => set({ handoff: null });

export function goTo(hash: string): void {
  location.hash = hash;
  set({ hash: location.hash }); // the browser's own event comes later
}

export const byId = (id: string) => document.getElementById(id);
export const showItem = (id: number) => byId(`item${id}`)?.scrollIntoView({ block: 'nearest' });
export const toTop = () => byId('main')?.scrollTo(0, 0);

// ---------- news from the server ----------

/** What a message can offer to do, like a button beside it. */
export interface Offer {
  label: string;
  run: () => void;
}

let shown = 1; // the message on screen, which the next one replaces

export function say(text: string, offer?: Offer): void {
  const id = shown;
  // While a message leaves, it would take the next one with it. So that one starts anew.
  const leave = () => {
    if (shown === id) shown++;
  };
  const press = (run: () => void) => () => {
    leave();
    run();
  };
  const action = offer && { label: offer.label, onClick: press(offer.run) };
  const duration = offer ? 8000 : 1800 + text.length * 30;
  toast(text, { id, duration, action, onAutoClose: leave, onDismiss: leave });
}

let reactions = 0;
function react(pose: Reaction): void {
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const turn = ++reactions;
  set({ reaction: { pose, turn } });
  setTimeout(() => reactions === turn && set({ reaction: null }), REACTIONS[pose]);
}

function receive(next: ServerState): void {
  if (ui.server && next.merges > ui.server.merges) react('success');
  const has = (id: number | undefined) => next.items.some((i) => i.id === id);
  let { open } = ui;
  const at = ui.server ? ui.server.items.findIndex((i) => i.id === open) : -1;
  const linked = linkedItem();
  if (linked) {
    history.replaceState(null, '', '#queue');
    if (has(linked)) open = linked;
    else say(`Q${linked} is no longer open`);
  }
  // When the open item leaves the queue, the one that takes its place opens.
  if (open !== null && !has(open)) open = (next.items[at] ?? next.items.at(at > 0 ? -1 : 0))?.id;
  flushSync(() => set({ server: next, open, hash: location.hash }));
  if (linked && has(linked)) showItem(linked);
}

const GONE_MS = 10_000;
let going: ReturnType<typeof setTimeout> | undefined;
let version: string | undefined; // the first one the server named, so this page's own

/** Something you typed or picked that a reload would lose. An answered card keeps its own. */
const unsaved = () =>
  !!ui.dialog ||
  ui.busy.size > 0 ||
  wrote('new') ||
  !!ui.server?.tasks.some((t) => (t.line === 'Not started' || t.after !== null || t.at !== null) && ui.edits[t.id] !== undefined) ||
  // A finished task has no box for its draft any more.
  !!ui.server?.tasks.some((t) => !isOver(t) && wrote(`T${t.id}`)) ||
  !!ui.server?.items.some((i) => [i, ...partsOf(i)].some(answered));

/** Never called while you type or act, so the page does not go away under your hands. */
function renew(): void {
  if (ui.outdated && !ui.lost && !unsaved()) location.reload();
}

function connect(): void {
  const task = taskId();
  const query = new URLSearchParams();
  if (task) query.set('task', String(task));
  // Only the Dock app hears about a click on a notification. A Safari tab is found by its address.
  if (matchMedia('(display-mode: standalone)').matches) query.set('app', 'true');
  listen(
    query.size ? `?${query}` : '',
    (state) => {
      version ??= state.version;
      const back = ui.lost;
      clearTimeout(going);
      going = undefined;
      set({ lost: false, gone: false, outdated: state.version !== version });
      receive(state);
      if (back) react('waking');
      renew();
    },
    () => {
      set({ lost: true });
      going ??= setTimeout(() => set({ gone: true }), GONE_MS); // every retry ends up here
    },
    (item) => goTo(`#item/${item}`),
  );
}

export function begin(): void {
  addEventListener('hashchange', () => {
    toTop();
    set({ hash: location.hash });
    connect();
  });
  setInterval(() => {
    set({ minute: ui.minute + 1 });
    renew();
  }, 30_000);
  connect();
}

// ---------- actions ----------

/** `key` is what to disable meanwhile. Returns null if the server refused, and then `offer` comes
    with the reason. */
async function post(key: Key, path: string, data: object, done?: string, offer?: Offer): Promise<ServerState | null> {
  if (ui.busy.has(key)) return null;
  set({ busy: toggled(ui.busy, key) });
  try {
    const page = taskId();
    const out = await send(path, data, page);
    set({ busy: toggled(ui.busy, key) });
    // You may have opened another task meanwhile. Its page must not go blank.
    receive(taskId() === page ? out : { ...out, detail: ui.server?.detail ?? null });
    if (done) say(done);
    return out;
  } catch (e) {
    set({ busy: toggled(ui.busy, key) });
    say((e as Error).message, offer);
    return null;
  }
}

export const draftOf = (key: Key) => (ui.drafts[key] ?? '').trim();
/** The files added to a draft. */
export const filesOf = (key: Key): Added[] => (key === 'new' ? ui.fresh.files : ui.files[key]) ?? [];
/** There is something of yours to send. */
export const wrote = (key: Key) => !!draftOf(key) || filesOf(key).length > 0;
/** What to send. */
const draft = (key: Key) => ({ text: draftOf(key), files: filesOf(key).map((f) => f.path) });
const clear = (key: Key) => set({ drafts: { ...ui.drafts, [key]: '' }, files: { ...ui.files, [key]: undefined } });
/** Empties the box once `was` is sent. What you added to it meanwhile stays. */
function sent(key: Key, was: ReturnType<typeof draft>): void {
  const now = ui.drafts[key] ?? '';
  const text = now.trimStart().startsWith(was.text) ? now.trimStart().slice(was.text.length).trimStart() : now;
  set({
    drafts: { ...ui.drafts, [key]: text },
    files: { ...ui.files, [key]: filesOf(key).filter((f) => !was.files.includes(f.path)) },
  });
}
/** What is busy while files are added to this draft. */
export const addingTo = (key: Key) => `files ${key}`;
/** Sending now would leave a file behind. */
function early(key: Key): boolean {
  const is = ui.busy.has(addingTo(key));
  if (is) say('Still adding files');
  return is;
}
/** The files of a task while you edit its text. */
export const briefKey = (id: number): Key => `brief${id}`;
export const setEdit = (id: number, text: string) => set({ edits: { ...ui.edits, [id]: text } });
export const startEdit = (id: number, text: string, list: Added[]) =>
  set({ edits: { ...ui.edits, [id]: text }, files: { ...ui.files, [briefKey(id)]: list } });
export const endEdit = (id: number) =>
  set({ edits: { ...ui.edits, [id]: undefined }, files: { ...ui.files, [briefKey(id)]: undefined } });
export const setDraft = (key: Key, text: string) => set({ drafts: { ...ui.drafts, [key]: text } });

/** A card, or one of the questions on it as a card of its own. `n` is its number, from 1, and
    `typed` what you wrote once it is answered. */
export type Asked<T extends Item = Item> = T & { n?: number; typed?: string };
export const keyOf = (i: Asked): Key => (i.n ? `${i.id}.${i.n}` : i.id);

/** One question of a card with several. What the agent decided is about all, so only the first has it. */
export const partOf = <T extends Item>(i: T, at: number): Asked<T> => {
  const q = i.questions[at];
  return { ...i, ...q, visual: q.visual ?? i.visual, decided: at ? null : i.decided, questions: [], n: at + 1 };
};
export const partsOf = (i: Item) => i.questions.map((_, at) => partOf(i, at));
/** What you see of a card: itself, or the question it is at. */
export const shownOf = (i: Item): Asked =>
  i.questions.length ? partOf(i, Math.min(ui.at[i.id] ?? 0, i.questions.length - 1)) : i;
export const answered = (i: Asked) => !!ui.picks[keyOf(i)] || wrote(keyOf(i));

/** Shows another question of a card, from its start. */
export function turn(id: number, at: number): void {
  flushSync(() => set({ at: { ...ui.at, [id]: at } }));
  byId(`question${id}`)?.scrollIntoView({ block: 'nearest' });
}

/** With nothing picked or typed, the button answers with the recommendation. One question of several
    has no such default: you answer each. */
export const choice = (i: Asked) =>
  i.n ? ui.picks[keyOf(i)] : ui.picks[i.id] ?? (wrote(i.id) ? undefined : i.options.find((o) => o.recommended)?.key);

const quoted = (passage: string) => passage.replace(/\n{2,}/g, '\n').replace(/^/gm, '> ');

/** Questions that a button asks for you. */
export const QUICK: Partial<Record<Item['kind'], string[]>> = {
  decision: ['Show me a mockup'],
  push: ['Show me how it looks'],
};
const EXPLAIN = 'Explain this:';

/** Asks for what you already wrote on the card. Without a message of your own there, it is empty. */
function discussed(i: Item): string {
  const canned = (text: string) => text.startsWith(EXPLAIN) || !!QUICK[i.kind]?.includes(text);
  const last = i.thread.findLast((m) => m.by === 'you' && !canned(m.text));
  return last?.by === 'you' ? `Make the changes we discussed on this card. My last message was:\n\n${quoted(last.text)}` : '';
}

const PIPELINE = 'Merged, watching the pipeline';

/** Says where automerge ended, after another sentence. */
const lostIn = (out: ServerState) =>
  (out.lost ?? []).map(({ project, workflow }) => `. Automerge is off for ${labelOf(out, workflow)} in ${project}`).join('');
const undoOf = (id: number): Offer => ({ label: 'Undo', run: () => void act.undo(id) });

export const act = {
  toggle: (i: Item) => set({ open: ui.open === i.id ? null : i.id }),
  pick: (i: Asked, key: string) =>
    set({ picks: { ...ui.picks, [keyOf(i)]: ui.picks[keyOf(i)] === key ? undefined : key } }),
  type: (i: Asked) => byId(`text${keyOf(i)}`)?.focus(),
  explain: (i: Asked, passage: string) => act.quick(i, `${EXPLAIN}\n\n${quoted(passage)}`),
  /** Puts the passage in the text field, after anything you already typed. */
  quote(i: Asked, passage: string) {
    const before = draftOf(keyOf(i));
    const text = `${before ? `${before}\n\n` : ''}${quoted(passage)}\n\n`;
    flushSync(() => setDraft(keyOf(i), text));
    act.type(i);
    const box = byId(`text${keyOf(i)}`) as HTMLTextAreaElement | null;
    box?.setSelectionRange(text.length, text.length);
    box?.scrollTo(0, box.scrollHeight);
  },
  quick: (i: Asked, text: string, files: string[] = []) => post(i.id, `/api/items/${i.id}/followup`, { text, files, question: i.n }),
  async ask(i: Asked) {
    const key = keyOf(i);
    const was = draft(key);
    if (wrote(key) && !early(key) && (await act.quick(i, was.text, was.files))) sent(key, was);
  },
  /** Goes to the next question without an answer, or to the button that sends them all. */
  next(id: number) {
    const card = ui.server?.items.find((x) => x.id === id);
    if (!card) return;
    const parts = partsOf(card);
    const at = ui.at[id] ?? 0;
    const open = [...parts.keys()].filter((n) => !answered(parts[n]));
    const to = open.find((n) => n > at) ?? open.find((n) => n !== at);
    if (to !== undefined) turn(id, to);
    else if (!open.length) byId(`item${id}`)?.querySelector<HTMLElement>('[data-main]')?.focus();
  },
  recommended(i: Asked) {
    const key = i.options.find((o) => o.recommended)?.key;
    flushSync(() => set({ picks: { ...ui.picks, [keyOf(i)]: key } }));
    act.next(i.id);
  },
  /** Sends the answers to all questions of a card. */
  async submit(i: Item) {
    const parts = partsOf(i);
    if (!parts.every(answered) || parts.some((p) => early(keyOf(p)))) return;
    const answers = parts.map((p) => ({ option: choice(p) ?? null, ...draft(keyOf(p)) }));
    if (!(await post(i.id, `/api/items/${i.id}/answer`, { answers }))) return;
    react('acknowledging');
    say('Answers saved', undoOf(i.id));
    if (document.activeElement === document.body) toTop();
  },
  async answer(i: Asked) {
    if (i.n) return act.next(i.id); // only the button sends the answers to several questions
    if (early(i.id)) return;
    const data = { option: choice(i) ?? null, ...draft(i.id) };
    if (!(await post(i.id, `/api/items/${i.id}/answer`, data))) return;
    react('acknowledging');
    say('Answer saved', undoOf(i.id));
    if (document.activeElement === document.body) toTop(); // with the keys, you are on the next card
  },
  /** With an empty box it asks for what you discussed, or lets you type if that is nothing. */
  async changes(i: Item) {
    if (early(i.id)) return;
    const data = wrote(i.id) ? draft(i.id) : { text: discussed(i), files: [] };
    if (!data.text && !data.files.length) return act.type(i);
    const out = await post(i.id, `/api/items/${i.id}/answer`, data);
    if (!out) return;
    react('acknowledging');
    say(`Changes requested${lostIn(out)}`, undoOf(i.id));
  },
  async approve(i: Item) {
    const { local, more, before_merge, testing } = i.push!;
    const out = await post(i.id, `/api/items/${i.id}/approve`, {});
    if (!out) return;
    const { reached } = out;
    const tip = reached ? `. ${labelOf(out, reached.workflow)} now automerges in ${reached.project}` : '';
    if (testing || !local) react('acknowledging'); // a local merge has its own
    // The page can be a moment behind, and the message is then only less exact.
    if (testing) return say('Approved, goes on once the tests pass');
    // A local merge is done at once, so there is nothing to undo.
    if (local) say(`Merged into ${local}, ${more ? 'the agent goes on' : 'task done'}${tip}`);
    else say(`${before_merge ? 'Pushed, PR open' : 'Pushed, merges when checks pass'}${tip}`, undoOf(i.id));
  },
  /** Opens an answered card again. */
  async undo(id: number) {
    if (!(await post(id, `/api/items/${id}/undo`, {}, 'The card is open again'))) return;
    flushSync(() => set({ open: id }));
    showItem(id);
  },
  /** `to` has the option, or for several questions one each: null keeps that answer. */
  change: (id: number, to: { option: string } | { options: (string | null)[] }) =>
    post(id, `/api/items/${id}/change`, to, 'Decision changed'),
  merge: (i: Item) => post(i.id, `/api/tasks/${i.task}/merge`, {}, PIPELINE),
  finish: (i: Item) => post(i.id, `/api/items/${i.id}/finish`, {}, 'Done'),
  async send(i: Item) {
    const was = draft(i.id);
    if (!wrote(i.id) || early(i.id) || !(await post(i.id, `/api/tasks/${i.task}/message`, was, 'Sent'))) return;
    sent(i.id, was);
  },
  dismiss: (i: Item) => post(i.id, `/api/items/${i.id}/dismiss`, {}),
  start: (i: Item) => post(i.id, `/api/tasks/${i.task}/start`, {}, 'Started'),
  resume: (i: Item) => post(i.id, `/api/tasks/${i.task}/resume`, {}, 'Resumed'),
  continueOn: (i: Item, agent: string) =>
    post(i.id, `/api/tasks/${i.task}/continue`, { agent }, `Continued on ${ui.server?.agents[agent] ?? agent}`),
};

function putFiles(key: Key, list: Added[]): void {
  set(key === 'new' ? { fresh: { ...ui.fresh, files: list } } : { files: { ...ui.files, [key]: list } });
}

const adds = new Map<Key, number>(); // how many are under way
let lastAdd: Promise<unknown> = Promise.resolve();

/** Adds what `load` gives to a draft, one after the other. Returns how many, or null if it failed. */
function adding(key: Key, load: () => Promise<Added[]>): Promise<number | null> {
  const count = (by: number) => {
    const was = adds.get(key) ?? 0;
    adds.set(key, was + by);
    if (!was || !(was + by)) set({ busy: toggled(ui.busy, addingTo(key)) });
  };
  count(1);
  const now = lastAdd.then(async () => {
    try {
      const got = await load();
      const more = got.filter((f) => !filesOf(key).some((x) => x.path === f.path));
      if (key === 'new' && more.length) set({ fresh: { ...ui.fresh, completed: undefined } });
      if (more.length) putFiles(key, [...filesOf(key), ...more]);
      return got.length;
    } catch (e) {
      say((e as Error).message);
      return null;
    } finally {
      count(-1);
    }
  });
  lastAdd = now;
  return now;
}

/** Every screenshot you paste is called image.png, so the next one becomes image-2.png. */
function freeName(key: Key, name: string): string {
  const taken = (x: string) => filesOf(key).some((f) => f.name === x);
  const [, stem, end] = /^(.+?)(\.[^.]*)?$/.exec(name) ?? [name, 'file', ''];
  let free = name || stem;
  for (let n = 2; taken(free); n++) free = `${stem}-${n}${end ?? ''}`;
  return free;
}

function pickHere(key: Key): void {
  const input = document.createElement('input');
  input.type = 'file';
  input.multiple = true;
  input.onchange = () => files.copy(key, [...(input.files ?? [])]);
  input.click();
}

/** Files and folders for a draft. */
export const files = {
  copy: (key: Key, list: File[]) => list.forEach((f) => void adding(key, async () => [await upload(f, freeName(key, f.name))])),
  find: (key: Key, paths: string[]) => adding(key, () => call<Added[]>('/api/files/find', { paths })),
  /** The computer's own picker, or on your phone the phone's. */
  pick: (key: Key) => (elsewhere ? pickHere(key) : adding(key, () => call<Added[]>('/api/files/pick', {}))),
  remove: (key: Key, path: string) => putFiles(key, filesOf(key).filter((f) => f.path !== path)),
};

/** What all projects share. Only what changes, except the default agent. */
export const saveModels = (all: { agent: string; models: Record<string, Setup['models']>; quick: Record<string, string>; cloud?: Settings['cloud'] }) =>
  post('settings', '/api/settings', all, 'Saved');
/** Without a setup, the project goes back to what all projects use. */
export const saveProject = (project: string, setup: Setup | null) =>
  post('settings', '/api/settings/project', { project, ...setup }, 'Saved');
/** Ends the warning that a plan has no usage left for this model, until it happens again. */
export const dismissLimit = ({ agent, model }: Lead) => post('limit', '/api/limits/dismiss', { agent, model });
/** Whether routine pushes merge without asking. Without a project, in all of them. */
export const saveAutomerge = (project: string | null, value: Asking | null) =>
  post('settings', '/api/settings/automerge', { project, value }, 'Saved');
/** Which projects a workflow is for. None means all. */
export const saveWorkflowProjects = (workflow: string, projects: string[]) =>
  post('settings', '/api/settings/workflow', { workflow, projects }, 'Saved');
/** Show the folder of the workflow files in Finder. */
export const openWorkflows = () => post('folder', '/api/settings/workflows/open', {});

const loading = new Set<string>();
/** Ask for the models of an agent, or of "cloud". A list we already have stays if that fails. */
export function loadModels(agent: string): void {
  if (loading.has(agent)) return;
  loading.add(agent);
  const keep = (list: Listed) => {
    loading.delete(agent);
    if (list.models.length || !ui.catalogs[agent]?.models.length) set({ catalogs: { ...ui.catalogs, [agent]: list } });
  };
  get<Model[]>(`/api/models/${encodeURIComponent(agent)}`).then(
    (models) => keep({ models, error: models.length ? undefined : 'the list is empty' }),
    (e: Error) => keep({ models: [], error: e.message }),
  );
}

/** Loads what the finished tasks shipped, and again when another one finishes. If it fails, it tries
    again every 30 seconds. */
export function useCompleted(on = true): void {
  const { server, lost, minute } = useUi();
  const done = server?.tasks.filter((t) => t.status === 'done').length;
  useEffect(() => {
    if (!on || lost || !ui.server?.tasks.some((t) => t.status === 'done' && !ui.completed[t.id])) return;
    get<Past[]>('/api/completed').then(
      (list) => set({ completed: Object.fromEntries(list.map((p) => [p.id, p])) }),
      (e: Error) => say(e.message),
    );
  }, [on, lost, done, minute]);
}

export const addProject = (data: { name: string }) =>
  post('project', '/api/projects', data, `Added ${data.name}. The sidebar shows it once it has a task.`);

const onTask = (id: number, action: string, data: object, done?: string) =>
  post(`T${id}`, `/api/tasks/${id}/${action}`, data, done);

/** What the task page's own buttons do. */
export const task = {
  async assign(id: number, project: string) {
    const out = await onTask(id, 'project', { project });
    if (out) say(`Saved in ${project}${out.dropped ? `. ${out.dropped} is not for it, so the lead chooses.` : ''}`);
    return out;
  },
  async edit(id: number, text: string) {
    const key = briefKey(id);
    if (early(key)) return null;
    const out = await onTask(id, 'text', { text, files: filesOf(key).map((f) => f.path) }, 'Saved');
    if (out) endEdit(id);
    return out;
  },
  workflow: (id: number, workflow: string | null) => onTask(id, 'workflow', { workflow }, 'Saved'),
  after: (id: number, first: number | null) => onTask(id, 'after', { task: first }, 'Saved'),
  at: (id: number, when: When | null) => onTask(id, 'at', when ?? { at: null }, 'Saved'),
  lead: (id: number, lead: Lead) => onTask(id, 'lead', lead, 'Saved'),
  start: (id: number) => onTask(id, 'start', {}, 'Started'),
  questions: (id: number) => onTask(id, 'questions', {}, 'Looking for open questions'),
  resume: (id: number) => onTask(id, 'resume', {}, 'Chat open'),
  merge: (id: number) => onTask(id, 'merge', {}, PIPELINE),
  retry: (id: number) => onTask(id, 'retry', {}, 'Retrying'),
  close: (id: number, data: object) => onTask(id, 'close', data, 'Chat closed'),
  finish: (id: number, force: boolean) => onTask(id, 'done', { force }, 'Done'),
  cancel: (id: number) => onTask(id, 'cancel', {}, 'Cancelled'),
  async revert(id: number) {
    const out = await onTask(id, 'revert', {});
    if (!out) return false;
    say(`The agent prepares the revert${lostIn(out)}`);
    // What it shipped changes with the revert, so load that again once it is done.
    const { [id]: _, ...completed } = ui.completed;
    set({ completed });
    goTo(`task/${id}`);
    return true;
  },
  link: (id: number, data: object) => onTask(id, 'links', data),
  done(t: Task, d: Detail) {
    if (d.working) set({ dialog: { kind: 'done', task: t.id, working: true } });
    else void task.finish(t.id, false);
  },
  async remove(id: number) {
    if (!(await onTask(id, 'delete', {}, 'Deleted'))) return false;
    clear(`T${id}`); // the next task can get this number
    endEdit(id);
    if (taskId() === id) goTo('queue');
    return true;
  },
  stop: (id: number) => onTask(id, 'stop', {}, 'Stopped'),
  /** With `now`, stops the agent first. */
  async message(id: number, now = false) {
    const key = `T${id}`;
    const was = draft(key);
    if (wrote(key) && !early(key) && (await onTask(id, 'message', { ...was, now }, 'Saved'))) sent(key, was);
  },
  async create(data: { after?: number; at?: string; repeats?: Repeat | null }, start: boolean) {
    const { after, at, repeats = null } = data;
    const saved = at ? `Starts ${whenText({ at, repeats })}` : after === undefined ? 'Saved for later' : `Starts after T${after}`;
    const out = await post('new', '/api/tasks', data, start ? undefined : saved);
    if (!out?.created) return false;
    setDraft('new', '');
    const id = out.created;
    set({ fresh: {}, handoff: start ? id : null });
    goTo(`task/${id}`);
    // Takes a while, and the page shows it.
    if (start) void task.start(id).then((ok) => !ok && ui.handoff === id && endHandoff());
    return true;
  },
};

/** Takes back a message of task `of`, into the box `key`, after what is in it. */
export async function unsend(key: Key, m: { id: number; text: string }, of: number): Promise<void> {
  const stop = { label: 'Stop', run: () => void task.stop(of) };
  if (!(await post(key, `/api/messages/${m.id}/unsend`, {}, undefined, stop))) return;
  const before = (ui.drafts[key] ?? '').trimEnd();
  const { text, files: back } = filesIn(m.text);
  const now = filesOf(key);
  flushSync(() => {
    setDraft(key, [before, text].filter(Boolean).join('\n\n'));
    putFiles(key, [...now, ...back.filter((f) => !now.some((x) => x.path === f.path))]);
  });
  byId(`text${key}`)?.focus();
}
export const sendNow = (key: Key, m: { id: number }) => post(key, `/api/messages/${m.id}/now`, {});
