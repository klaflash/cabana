// Everything the page shows and what you can do to it. Drafts live here, above the pages, so moving
// between pages keeps them.

import { useEffect, useSyncExternalStore } from 'react';
import { flushSync } from 'react-dom';
import { toast } from 'sonner';
import { type Detail, get, type Model, type Item, type Lead, listen, type Past, type Runner, type ServerState, type Settings, type Setup, send, type Task } from '@/api';
import { isOver } from '@/format';
import type { Spoken } from '@/spoken';

/** An item's ID, a task's ID like T5, "new", "settings" or "project". */
type Key = number | string;

export type OpenDialog =
  | { kind: 'bar' } // the bar at the top is open
  | { kind: 'settings'; agent?: string; at?: 'Guide'; closed?: () => void } // agent: opens at its models. "cloud" is one here
  | { kind: 'project'; added?: (name: string) => void } // add one
  | { kind: 'link' | 'delete'; task: number }
  | { kind: 'revert'; task: number }
  | { kind: 'close' | 'done'; task: number; working: boolean }
  | { kind: 'cancel'; task: number; working: boolean; pr: boolean };

/** The models of one agent. */
export type Listed = { models: Model[]; error?: string };

interface Ui {
  server: ServerState | null; // the last state from the server
  lost: boolean; // the stream is down
  outdated: boolean; // the server has a newer page than this one
  hash: string; // which page
  open: number | null | undefined; // expanded item. undefined: open the first. null: you closed it
  picks: Record<number, string | undefined>;
  drafts: Record<Key, string>;
  edits: Record<number, string | undefined>; // by task, its text while you change it
  busy: ReadonlySet<Key>;
  shut: ReadonlySet<string>; // projects folded in the sidebar, like "paused/app"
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
    cloud?: boolean; // on Cursor's servers, which have their own models
    merge?: 'auto' | 'ask'; // of routine pushes. Without it, as the settings say
    workflow?: string;
    agent?: string; // replaces the project's agent
    lead?: Lead; // counts only while the task is on the same agent. "cloud" is one here
    save?: boolean;
    completed?: boolean; // no new task: search only the finished ones
    spoken?: Spoken[]; // set by words in the text, which come back if you remove it
    ignore?: string[]; // words you put back
    unsure?: boolean; // the project came from the text, and Enter has not confirmed it
    dropped?: string; // the workflow that ended because it is not for the project
  };
  handoff: number | null; // the task you just submitted, while its page plays the handoff
  minute: number; // changes now and then, to redraw ages
}

let ui: Ui = {
  server: null,
  lost: false,
  outdated: false,
  hash: location.hash,
  open: undefined,
  picks: {},
  drafts: {},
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
  minute: 0,
};
const listeners = new Set<() => void>();

export const getUi = () => ui;
export function set(change: Partial<Ui>): void {
  ui = { ...ui, ...change };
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

function receive(next: ServerState): void {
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

let version: string | undefined; // the first one the server named, so this page's own

/** Something you typed or picked that a reload would lose. An answered card keeps its own. */
const unsaved = () =>
  !!ui.dialog ||
  ui.busy.size > 0 ||
  !!draftOf('new') ||
  !!ui.server?.tasks.some((t) => t.line === 'Not started' && ui.edits[t.id] !== undefined) ||
  // A finished task has no box for its draft any more.
  !!ui.server?.tasks.some((t) => !isOver(t) && draftOf(`T${t.id}`)) ||
  !!ui.server?.items.some((i) => draftOf(i.id) || ui.picks[i.id]);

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
      set({ lost: false, outdated: state.version !== version });
      receive(state);
      renew();
    },
    () => set({ lost: true }),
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
/** Without a text, the task's text is no longer being edited. */
export const setEdit = (id: number, text?: string) => set({ edits: { ...ui.edits, [id]: text } });
export const setDraft = (key: Key, text: string) => set({ drafts: { ...ui.drafts, [key]: text } });

/** With nothing picked or typed, the button answers with the recommendation. */
export const choice = (i: Item) =>
  ui.picks[i.id] ?? (draftOf(i.id) ? undefined : i.options.find((o) => o.recommended)?.key);

const quoted = (passage: string) => passage.replace(/\n{2,}/g, '\n').replace(/^/gm, '> ');

const PIPELINE = 'Merged, watching the pipeline';

const undoOf = (id: number): Offer => ({ label: 'Undo', run: () => void act.undo(id) });

export const act = {
  toggle: (i: Item) => set({ open: ui.open === i.id ? null : i.id }),
  pick: (i: Item, key: string) =>
    set({ picks: { ...ui.picks, [i.id]: ui.picks[i.id] === key ? undefined : key } }),
  type: (i: Item) => byId(`text${i.id}`)?.focus(),
  explain: (i: Item, passage: string) => act.quick(i, `Explain this:\n\n${quoted(passage)}`),
  /** Puts the passage in the text field, after anything you already typed. */
  quote(i: Item, passage: string) {
    const before = draftOf(i.id);
    const text = `${before ? `${before}\n\n` : ''}${quoted(passage)}\n\n`;
    flushSync(() => setDraft(i.id, text));
    act.type(i);
    const box = byId(`text${i.id}`) as HTMLTextAreaElement | null;
    box?.setSelectionRange(text.length, text.length);
    box?.scrollTo(0, box.scrollHeight);
  },
  quick: (i: Item, text: string) => post(i.id, `/api/items/${i.id}/followup`, { text }),
  async ask(i: Item) {
    const text = draftOf(i.id);
    if (text && (await act.quick(i, text))) setDraft(i.id, '');
  },
  async answer(i: Item) {
    const data = { option: choice(i) ?? null, text: draftOf(i.id) };
    if (!(await post(i.id, `/api/items/${i.id}/answer`, data))) return;
    say('Answer saved', undoOf(i.id));
    if (document.activeElement === document.body) toTop(); // with the keys, you are on the next card
  },
  async changes(i: Item) {
    if (await post(i.id, `/api/items/${i.id}/answer`, { text: draftOf(i.id) })) say('Changes requested', undoOf(i.id));
  },
  async approve(i: Item) {
    const { local, more, before_merge, testing } = i.push!;
    if (!(await post(i.id, `/api/items/${i.id}/approve`, {}))) return;
    // The page can be a moment behind, and the message is then only less exact.
    if (testing) return say('Approved, goes on once the tests pass');
    // A local merge is done at once, so there is nothing to undo.
    if (local) say(`Merged into ${local}, ${more ? 'the agent goes on' : 'task done'}`);
    else say(before_merge ? 'Pushed, PR open' : 'Pushed, merges when checks pass', undoOf(i.id));
  },
  /** Opens an answered card again. */
  async undo(id: number) {
    if (!(await post(id, `/api/items/${id}/undo`, {}, 'The card is open again'))) return;
    flushSync(() => set({ open: id }));
    showItem(id);
  },
  change: (id: number, option: string) => post(id, `/api/items/${id}/change`, { option }, 'Decision changed'),
  merge: (i: Item) => post(i.id, `/api/tasks/${i.task}/merge`, {}, PIPELINE),
  finish: (i: Item) => post(i.id, `/api/items/${i.id}/finish`, {}, 'Done'),
  async send(i: Item) {
    const text = draftOf(i.id);
    if (!text || !(await post(i.id, `/api/tasks/${i.task}/message`, { text }, 'Sent'))) return;
    setDraft(i.id, '');
  },
  dismiss: (i: Item) => post(i.id, `/api/items/${i.id}/dismiss`, {}),
  resume: (i: Item) => post(i.id, `/api/tasks/${i.task}/resume`, {}, 'Resumed'),
};

/** What all projects share. Only what changes, except the default agent. */
export const saveModels = (all: { agent: string; models: Record<string, Setup['models']>; quick: Record<string, string>; cloud?: Settings['cloud'] }) =>
  post('settings', '/api/settings', all, 'Saved');
/** Without a setup, the project goes back to what all projects use. */
export const saveProject = (project: string, setup: Setup | null, runner: Runner) =>
  post('settings', '/api/settings/project', { project, ...setup, runner }, 'Saved');
/** Ends the warning that a plan has no usage left for this model, until it happens again. */
export const dismissLimit = ({ agent, model }: Lead) => post('limit', '/api/limits/dismiss', { agent, model });
/** Whether routine pushes merge without asking. Without a project, in all of them. */
export const saveAutomerge = (project: string | null, value: boolean | null) =>
  post('settings', '/api/settings/automerge', { project, value }, 'Saved');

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
    const out = await onTask(id, 'text', { text }, 'Saved');
    if (out) setEdit(id);
    return out;
  },
  workflow: (id: number, workflow: string | null) => onTask(id, 'workflow', { workflow }, 'Saved'),
  lead: (id: number, lead: Lead) => onTask(id, 'lead', lead, 'Saved'),
  start: (id: number) => onTask(id, 'start', {}, 'Started'),
  resume: (id: number) => onTask(id, 'resume', {}, 'Chat open'),
  merge: (id: number) => onTask(id, 'merge', {}, PIPELINE),
  retry: (id: number) => onTask(id, 'retry', {}, 'Retrying'),
  close: (id: number, data: object) => onTask(id, 'close', data, 'Chat closed'),
  finish: (id: number, force: boolean) => onTask(id, 'done', { force }, 'Done'),
  cancel: (id: number) => onTask(id, 'cancel', {}, 'Cancelled'),
  async revert(id: number) {
    if (!(await onTask(id, 'revert', {}, 'The agent prepares the revert'))) return false;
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
    setDraft(`T${id}`, ''); // the next task can get this number
    setEdit(id);
    if (taskId() === id) goTo('queue');
    return true;
  },
  stop: (id: number) => onTask(id, 'stop', {}, 'Stopped'),
  /** With `now`, stops the agent first. */
  async message(id: number, now = false) {
    const text = draftOf(`T${id}`);
    if (text && (await onTask(id, 'message', { text, now }, 'Saved'))) setDraft(`T${id}`, '');
  },
  async create(data: object, start: boolean) {
    const out = await post('new', '/api/tasks', data, start ? undefined : 'Saved for later');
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
  flushSync(() => setDraft(key, before ? `${before}\n\n${m.text}` : m.text));
  byId(`text${key}`)?.focus();
}
export const sendNow = (key: Key, m: { id: number }) => post(key, `/api/messages/${m.id}/now`, {});
