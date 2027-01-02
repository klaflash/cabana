// The API's shape. It follows view() in src/cabana/web/app.py.
import type { Repeat } from '@/when';

export type Status =
  | 'need'
  | 'stopped'
  | 'finished'
  | 'undelivered'
  | 'working'
  | 'idle'
  | 'waiting'
  | 'blocked'
  | 'done'
  | 'cancelled';

export interface Option {
  key: string;
  label: string;
  detail: string;
  recommended: boolean;
  visual: string | null;
}

export interface Push {
  checks: string[]; // what has passed
  testing: 'waiting' | 'running' | null; // the tests, which run while you look. null: they have ended, or there are none
  flaky: string[]; // tests that passed only on a second try
  failed_before: string[]; // tests that also fail without the change
  files: number;
  added: number;
  removed: number;
  commit: string;
  pushed: boolean;
  local: string | null; // without a remote, the branch it merges into
  base: string | null;
  automerge: boolean;
  review_reason: string | null;
  approved_as?: number | null; // the push you approved before the agent resolved its conflict
  repo: string | null; // the project it is for, if the task changes several
  more: boolean; // the agent goes on with the task after the merge
  automatic: boolean; // cabana approved it by itself
  error: string | null;
  before_merge: string | null; // HTML
  description_extra: string | null; // plain text that the pull request gets after the brief and risks
  ruling?: { says: 'ask' | 'merge'; why: string } | null; // your own automerge rule that applied
  proof?: Proof | null; // null: the workflow has no verifier
  undone?: boolean; // you took your approval back before it merged
  steps_checked: string[]; // steps of the workflow whose check passed at this commit
  skipped: string[]; // and those that you skipped, or whose check
  tests_changed: string[]; // tests that it changes or deletes, if the workflow has a check
  pipeline_changed?: string[]; // files that can change what the pipeline checks, if one runs the tests
  partial?: boolean; // there are more files or lines than the server shows
  lost?: Earned | null; // sending it back ended automerge here
}

/** A workflow in a project, where it gained or lost automerge. */
export interface Earned {
  project: string;
  workflow: string;
}

/** What a second agent found when it tested the change against your request. */
export interface Proof {
  problem: string | null; // nothing was checked
  items: ProofItem[]; // what needs you comes first
  checked?: string | null; // the older commit that was tested, if the work changed after that
}
export interface ProofItem {
  n: number;
  from: string; // task, Q31 or M12
  asked: string; // your words
  result: 'fail' | 'untested' | 'yours' | 'pass';
  evidence: string; // program output, so plain text
  screenshot: string | null;
}

/** A risk or decision, numbered within its task so you can refer to it. */
export interface Point {
  code: string; // R1 or D1
  html: string;
  major?: true; // a risk that stands out
}

/** Where a message of yours is while the agent does not have it. */
export type MessageState = 'held' | 'failed' | 'sending' | 'queued';

export interface Unsent {
  id: number;
  text: string;
  state: MessageState;
}

export type Message =
  | { by: 'agent'; html: string }
  | { by: 'you'; text: string; id: number; state: MessageState | null }; // null: the agent has it

/** One question on a card that asks several. */
export interface Question {
  title: string;
  brief: string; // HTML
  visual: string | null;
  options: Option[];
  undo: string | null;
  risks: Point[] | null;
  thread: Message[];
  waiting: Item['waiting'];
  error: string | null;
  picked: string | null; // once answered, like an answered card
  typed: string;
}

export interface Item {
  id: number;
  task: number;
  project: string;
  name: string;
  kind: 'decision' | 'push' | 'finished' | 'stopped' | 'reminder';
  title: string;
  brief: string; // HTML
  visual: string | null;
  options: Option[];
  questions: Question[]; // that you answer together. Empty: the card itself asks
  push: Push | null;
  adds: boolean; // a question that adds a project
  check: string | null; // the step whose check failed too often, or that the agent asks to skip
  undo: string | null; // HTML: the cost of choosing wrong, on questions
  risks: Point[] | null; // null: this kind of card has no such list
  decided: Point[] | null;
  failed: string | null;
  problem: string | null; // the error that stopped the agent
  reply: boolean;
  ready: string | null;
  manual: string | null; // the pipeline that waits for a click on GitLab
  approval: string | null; // the pull request that waits for someone else's approval
  pipeline: string | null;
  conflict: string | null; // the pull request that conflicts with the base branch
  created_at: string;
  model: string | null;
  agent: string | null; // whose model it is. null for chats from before cabana recorded it
  workflow: string | null; // of its task. null: the lead has not chosen yet
  workflow_by: 'user' | 'lead' | null;
  thread: Message[];
  waiting: 'sending' | 'replying' | 'failed' | null;
  error: string | null;
  others: Record<string, string>; // the agents a stopped task can go on with. '' if it has no model set
  start: boolean; // it waited for another task and did not start
  has_chat: boolean;
  cloud: boolean; // its agent runs on Cursor's servers
  chat_url: string | null;
}

/** A card you answered. */
export interface Answered extends Item {
  answer: string;
  answered_at: string;
  picked: string | null; // the option's key, unless you wrote your own answer
  can_undo: boolean; // the agent has not made a card since
  can_change: boolean; // it has, but you can still pick another option
  changed_in: number | null; // the later card that replaces this answer
  changes: number | null; // the older card whose answer this one replaces
}

export interface Subagent {
  role: string;
  doing: string;
  model: string;
  state: string;
  started_at: string | null;
  done_at: string | null; // null while it works, or if cabana did not see it finish
}

/** How long the lead worked on a step, or how long an approval waited for you. */
export interface StepTime {
  spent: number; // seconds, without the time since `since`
  since: string | null; // null: it does not run now
}

/** One step of a task. cabana works these out in src/cabana/web/steps.py. */
export interface Step {
  name: string;
  state: 'done' | 'now' | 'next' | 'failed' | 'cancelled'; // cancelled: you stopped its sub-agent
  agent: Subagent | null; // null: the lead or you do it
  time: StepTime | null; // of a step without a sub-agent. null: not recorded, or not started
  model: string | null; // what the lead ran on, if it did the step. null: not started, or not its work
  part: { number: number; round: number; name: string } | null; // of a step that the lead split
  note: string | null; // about its check, like "try 2 of 3"
}

export interface Task {
  id: number;
  project: string; // empty: saved without one
  name: string;
  title: string;
  status: Status;
  line: string;
  card: boolean; // it has one in the queue
  after: number | null; // it has not started, and does once this task is done
  at: string | null; // or at this time
  repeats: Repeat | null; // then a new task waits for the next time
  questions: number | null; // open ones of a saved task. null: it has started, or was not scanned yet
  agent: { status: Status; line: string } | null; // while the line above is about an open card
  working_since: string | null;
  cloud: boolean;
  away: string | null; // why cabana cannot check on it in the cloud right now
  done_at: string | null;
  steps: Step[];
  cost: Total | null; // null: not over yet, or not known
}

/** What a finished task shipped, from its last approved push request. */
export interface Past {
  id: number;
  title: string; // the task's own, without such a request
  brief: string | null; // HTML. null: there is no such request
  text: string; // the brief as written, for search
  try_it: string | null; // HTML
  visual: string | null;
  pr_url: string | null;
  can_revert: boolean;
}

/** The lead's model, like `claude-opus-5-6@low`, and the agent whose list it is from. */
export interface Lead {
  agent: string;
  model: string;
}

/** An agent's plan had no usage left for this model, or for any, and no turn on it has worked since. */
export interface Limit {
  agent: string;
  model: string; // without its effort, as by planModel(). Empty: every model
  since: string;
  resets_at: string | null; // the server drops it then
}

/** What a task cost at API prices, in dollars. */
export interface Total {
  usd: number;
  complete: boolean; // false: part of it is not known, so this is a minimum
}

export interface Cost extends Total {
  chats: { role: string; doing: string; model: string; usd: number | null }[]; // the lead first
}

/** One file in ~/.cabana/workflows. */
export interface Workflow {
  name: string; // also its command
  label: string;
  description: string;
  auto: boolean; // the lead may choose it
  model: Role | 'quick'; // the setting that says what the lead runs on
  projects: string[]; // the ones it is for. Empty: all
  steps: PlannedStep[];
}

/** A step of a workflow, before any task. */
export interface PlannedStep {
  name: string;
  who: string;
  note: string | null;
  added: boolean; // by cabana, after the steps in the file
  ask: boolean | null; // you get a card, and the task waits for you
  optional: boolean | null;
  parts: boolean | null;
  check: string | null; // its command
  skill: string | null;
  loop: { to: number; says: string } | null; // it can go back to this step, by its place in the list
}

/** What an agent does right now. */
export interface Doing {
  role: string; // empty: the lead
  line: string;
  since: string | null; // null: between two commands
  command: string | null; // null: not a command
  recent: { text: string; command: boolean; line: string | null }[]; // the last two before it. `line`: what a command does
}

/** A file or folder on this computer that you added to a task. */
export interface Added {
  path: string;
  name: string;
  kind: 'image' | 'file' | 'folder';
}

/** One line of a scan. What is decided has the words that show it, and where they are from. */
export interface Found {
  text: string;
  quote?: string;
  from?: string;
}

export interface Detail {
  id: number;
  scan: Record<'open' | 'decided' | 'waits', Found[]> | null; // null: its text was not scanned yet
  body: string; // HTML
  text: string | null; // the title and body as written. null once it has a chat
  draft: string | null; // the same, to edit. Also while the chat only asks its open questions
  workflow: string | null; // null: the lead has not chosen yet
  automerge: boolean | null; // null: as the settings say
  workflow_by: 'user' | 'lead' | null;
  summary: string; // HTML
  links: { url: string; note: string }[];
  files: Added[];
  unsent: Unsent[]; // what you sent from the task page
  decisions: { point: Point | null; card: Answered | null }[]; // a point: the agent decided alone
  branch: string | null;
  pr_url: string | null;
  merged: boolean; // its pull request
  can_revert: boolean; // it is done, and what it merged can be taken back
  kept: string | null; // why folders and branches of a task that is over are still there, and where
  wake_at: string | null;
  waiting: string | null;
  chat: 'open' | 'closed' | null;
  chat_url: string | null;
  chat_path: string | null; // where cabana stores the chat. null: another app has it
  doing: Doing[]; // the lead, then its sub-agents. Empty: none works, or the runner cannot tell
  working: boolean;
  busy: boolean; // there is something to stop
  model: string | null;
  agent: string | null; // like an item's
  lead: Lead | null; // what it will start on. null once it has a chat or is done
  steps: Step[];
  cost: Cost | null; // null: not started, or its agent does not report it, like Cursor
}

export interface Link {
  id: number;
  url: string;
  note: string;
  title: string;
  project: string;
  created_at: string;
  task: number;
  name: string;
}

export interface ServerState {
  update: { running: boolean; error: string | null }; // of cabana itself
  version: string; // of the built page that the server has
  runner: { error: string | null; checked_at: string | null };
  projects: string[];
  agents: Record<string, string>; // names by ID, like Cursor
  standards: Record<Role, Record<string, Record<string, string>>>; // standard model by project, then agent. '' if not set
  workflows: Workflow[];
  workflow_problems: string[]; // files that cannot be used, or have a newer version
  lead: Lead; // what a new task runs on, unless its project has its own
  leads: Record<string, Lead>; // by project
  cloud_models: Settings['cloud']; // what a task in the cloud runs on
  // What a workflow on the quick model runs on: this agent if it has standard models, or else the project's.
  quick: { agent: string | null; models: Record<string, string> }; // models: only of agents with a fast one
  repos: Record<string, { url: string; forge: Forge }>; // by project, only those with a web page
  cloud: boolean; // the cloud is connected
  cloud_agent: { id: string; label: string }; // whose servers and models it uses, like Cursor
  // Set if Cabana runs on a server with accounts. These are its own pages. null: it runs on this computer.
  hosted: { login: string; account: string; add_project: string } | null;
  // By project. A problem stops it from running in the cloud, a warning does not. Missing: not checked yet.
  cloud_checks: Record<string, { problem: string | null; warnings: { text: string; url: string | null }[] }>;
  undelivered: { task: number; name: string; error: string }[];
  limits: Limit[];
  items: Item[];
  tasks: Task[];
  merges: number; // of all tasks. It grows when one merges
  detail: Detail | null;
  links: Link[]; // of every task, the newest first
  created?: number; // only after creating a task
  dropped?: string | null; // only after giving a task its project: the workflow that is not for it
  settings?: Settings; // only after saving them
  lost?: Earned[]; // only after an answer or a revert: where that ended automerge
  reached?: Earned | null; // only after an approval: where automerge starts
}

export type Role = 'lead' | 'cheap' | 'strong' | 'review';

/** An agent and the model of each role, like `claude-opus-5-6@low`. The part after @ is the effort. */
export interface Setup {
  agent: string;
  models: Record<Role, string>;
}


/** Whether routine pushes merge without asking: never, always, or once a workflow has earned it in a project. */
export type Asking = boolean | 'earned';

export interface Settings {
  agents: { id: string; label: string }[];
  all: Setup;
  quick: Record<string, string>; // by agent, only those with a fast model
  cloud: Record<Role | 'quick', string>; // of tasks on Cursor's servers
  automerge: {
    all: Asking;
    projects: Record<string, Asking | null>; // null: as `all`
    after: number; // approvals in a row until a workflow has earned it
    counts: Record<string, Record<string, number>>; // your approvals in a row, by workflow and project. Not if none
    asks: string[]; // what still asks you, by the header of ~/.cabana/automerge.md
    own: boolean; // the file also has rules in your own words
    problem: string | null; // of that file
  };
  others: Record<string, Setup['models'] | null>; // agents that are not the one in `all`
  projects: Record<string, Setup & { own: boolean }>; // not own: the same as `all`
}

export interface Model {
  id: string;
  label: string;
  efforts: string[]; // empty if it takes none
  standard: string; // the effort without a picked one. '' if the agent decides
}

export type Forge = 'github' | 'gitlab';

/** A repository on this computer that is not a project yet. */
/** A repository on this computer. `remote` is where its `origin` is, if that is clear. */
export interface Repository {
  name: string;
  path: string;
  remote?: RemoteRepository;
}

/** A repository on GitHub or GitLab. */
export interface RemoteRepository {
  forge: Forge;
  host: string;
  name: string; // owner/name
}

export interface RemoteRepositories {
  repositories: RemoteRepository[]; // the latest of each account
  accounts: { forge: Forge; host: string }[]; // those you are logged in to
  problems: string[];
}

/** An install or login that waits for you in the browser. */
export interface SetupJob {
  doing: string;
  running: boolean;
  error: string;
  url: string | null; // its login page
  code: string | null; // what to enter there
}

export interface SetupState {
  agents: Record<string, 'missing' | 'login' | 'ready'>;
  agent: string | null; // the one in use, once it is ready
  unknown_models: string[]; // of that agent, not in its list
  github: boolean;
  gitlab: string[]; // hosts
  git: { name: string; email: string };
  suggested: { name: string; email: string } | null;
  cloud: boolean; // Cursor's cloud is connected
  notifications: 'on' | 'off' | 'ask';
  dock_app: boolean; // the one that Safari or Chrome makes
  jobs: Record<string, SetupJob | undefined>; // by agent, github or gitlab
}

/** What `origin` says about where to push. */
export interface Remote {
  state: 'found' | 'unclear' | 'none' | 'unusable';
  forge: Forge | '';
  host: string; // for an unclear one only a suggestion
  problem: string; // for unclear and unusable
}

/** What to fill in for a picked repository. */
export interface Checked {
  path: string;
  name: string;
  base: string;
  remote: Remote;
}

/** Whether the page is open on your phone, through Tailscale (phone.tsx). */
export interface PhoneAccess {
  state: 'missing' | 'login' | 'ready'; // of Tailscale on this computer
  on: boolean;
  secure: boolean; // its certificate is there, so your phone does not warn you
  address: string | null;
  login: string | null; // the only one who can open it
  allow: string | null; // where you let Tailscale serve pages, if it asks
  problem: string;
}

/** The page is open on another device than the computer that Cabana runs on. A hosted Cabana has its
    own pages for what needs that computer, so check for it first. */
export const elsewhere = !['127.0.0.1', 'localhost'].includes(location.hostname);

const LOGIN = '/login'; // only a hosted Cabana asks for one

/** Throws a message to show if it fails. */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let r: Response;
  try {
    r = await fetch(path, init);
  } catch {
    throw new Error(`${elsewhere ? 'Cabana cannot be reached.' : 'cabana serve is not running.'}${init ? ' Nothing was saved.' : ''}`);
  }
  if (r.status === 401) location.assign(LOGIN);
  const out = await r.json().catch(() => null);
  if (!r.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `Failed (${r.status}).`);
  return out;
}

export const get = <T,>(path: string) => request<T>(path);

export const post = <T,>(path: string, data: object) =>
  request<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });

/** Keep a copy of what you pasted or dropped. */
export const upload = (file: File, name: string) =>
  request<Added>(`/api/files?name=${encodeURIComponent(name)}`, { method: 'POST', body: file });

/** Send an action. Every action returns the new state. */
export const send = (path: string, data: object, task: number | null) =>
  post<ServerState>(path + (task ? `?task=${task}` : ''), data);

let stream: EventSource | undefined;
const RETRY_MS = 3000;

/** One stream per page, because a task page adds that task's details. */
export function listen(
  query: string,
  onState: (state: ServerState, first: boolean) => void,
  onLost: () => void,
  onShow: (item: number) => void,
): void {
  stream?.close();
  const own = (stream = new EventSource(`/api/stream${query}`));
  let first = true;
  stream.onmessage = (e) => {
    onState(JSON.parse(e.data), first);
    first = false;
  };
  stream.onerror = () => {
    onLost();
    // The browser tries again by itself, unless a server in front of Cabana answered with an error.
    if (own.readyState !== EventSource.CLOSED) return;
    setTimeout(() => {
      if (stream !== own) return;
      void get('/api/settings').catch(() => {}); // goes to the login if that is why
      listen(query, onState, onLost, onShow);
    }, RETRY_MS);
  };
  stream.addEventListener('show', (e) => onShow(Number(e.data)));
}
