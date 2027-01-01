import { type Dispatch, type ReactNode, type SetStateAction, useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { COUNTS, lookOf, setLook, THEMES } from '@/appearance';
import { get, type Role, type Runner, type Settings as Saved, type Setup } from '@/api';
import { Guide } from '@/components/guide';
import { Icon, type IconName } from '@/components/icons';
import { AgentLogo } from '@/components/model-name';
import { ModelPicker, useModels } from '@/components/model-picker';
import { Row } from '@/components/settings-dialog';
import { CloudItem } from '@/components/setup-page';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Combobox, ComboboxContent, ComboboxItem, ComboboxTrigger } from '@/components/ui/combobox';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group';
import {
  ItemNote,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { WorkflowProjects } from '@/components/workflow-projects';
import { labelOf, matches } from '@/format';
import { effortName, split } from '@/models';
import { commandOf } from '@/spoken';
import { loadModels, saveAutomerge, saveEarned, saveModels, saveProject, set, useUi } from '@/state';

const ROLES: [Role, string, string][] = [
  ['lead', 'Lead', 'Runs the task'],
  ['cheap', 'Cheap', 'Researches'],
  ['strong', 'Strong', 'Plans and builds'],
  ['review', 'Review', 'Checks the work'],
];
const CLOUD_ROLES: [keyof Saved['cloud'], string, string][] = [...ROLES, ['quick', 'Quick', 'Runs /quick tasks']];
const ALL = '*'; // the scope that is not a project
const CLOUD = 'cloud'; // the tab beside the agents
const NONE: Setup['models'] = { lead: '', cheap: '', strong: '', review: '' };
type Own = Setup & { own: boolean };
/** What you changed for all projects. The rest is as saved. */
type Shared = { agent?: string; models?: Record<string, Setup['models']>; quick?: Record<string, string>; cloud?: Partial<Saved['cloud']> };

/** One side of the settings, with what belongs under it. */
const Section = ({ title, hidden, footer, children }: { title: string; hidden?: boolean; footer?: ReactNode; children: ReactNode }) => (
  <section hidden={hidden} aria-label={title} className="flex h-full flex-col">
    <div className="flex-1 overflow-y-auto px-6 py-5 max-sm:px-4">
      <h3 className="mb-4 text-base font-semibold max-[768px]:sr-only">{title}</h3>
      <div className="grid gap-3.5">{children}</div>
    </div>
    {footer && <div className="flex shrink-0 justify-end border-t px-6 py-3.5 max-sm:px-4">{footer}</div>}
  </section>
);

type Values = readonly (readonly [string, string])[];
/** One of a few values, applied at once. */
function Segments({ label, value, of, onPick }: { label: string; value: string; of: Values; onPick: (value: string) => void }) {
  return (
    <div role="group" data-row aria-label={label} className="flex gap-1 rounded-2xl border bg-background p-1">
      {of.map(([v, name]) => (
        <button
          key={v}
          type="button"
          aria-pressed={v === value}
          onClick={() => v !== value && onPick(v)}
          className="flex-1 rounded-lg py-1.75 text-sm text-muted-foreground hover:text-foreground aria-pressed:bg-sidebar-accent aria-pressed:font-medium aria-pressed:text-foreground"
        >
          {name}
        </button>
      ))}
    </div>
  );
}

function Choice({ look, label, of }: { look: 'theme' | 'counts'; label: string; of: Values }) {
  const [value, setValue] = useState(lookOf(look) ?? of[0][0]);
  const pick = (v: string) => {
    setLook(look, v);
    setValue(v);
  };
  return <Segments label={label} value={value} of={of} onPick={pick} />;
}

const RUNNERS: Values = [['ao', 'Orchestrator'], ['acp', 'Cabana']];
const ASKS: Values = [['false', 'Ask me'], ['true', 'Automerge']];
const LIST = new Intl.ListFormat('en-US');
/** Whether routine pushes merge without asking, in all projects and in each one. */
function Pushes() {
  const { server } = useUi();
  const [saved, setSaved] = useState<Saved['automerge']>();
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    get<Saved>('/api/settings').then((s) => setSaved(s.automerge), (e: Error) => setError(e.message));
  }, []);
  if (!saved) return error && <p role="alert" className="text-sm text-bad wrap-anywhere">{error}</p>;
  const pick = async (project: string | null, value: string) => {
    const out = await saveAutomerge(project, value === 'null' ? null : value === 'true');
    if (out?.settings) setSaved(out.settings.automerge);
  };
  const turn = async (project: string, workflow: string, on: boolean) => {
    const out = await saveEarned(project, workflow, on);
    if (out?.settings) setSaved(out.settings.automerge);
  };
  // A setting for all workflows decides before these.
  const earned = (name: string) => (saved.all || saved.projects[name] !== null ? [] : saved.workflows[name] ?? []);
  const names = Object.keys(saved.projects);
  const found = names.filter((name) => matches(query, name));
  return (
    <>
      <Row label="Routine pushes" hint="In all projects">
        <Segments label="Routine pushes" value={`${saved.all}`} of={ASKS} onPick={(v) => void pick(null, v)} />
      </Row>
      <p className="text-sm/5 text-muted-foreground">
        With automerge, work is pushed and merges once its checks pass. You are still asked about{' '}
        {LIST.format([...saved.asks, 'a message the agent has not read'])}. {saved.own && 'Your own rules can change that. '}
        Edit this, or add rules in your own words, in{' '}
        <code className="font-mono text-xs">~/.cabana/automerge.md</code>. For one task, type /automerge or /ask.
      </p>
      {saved.problem && (
        <p role="status" className="text-sm/5 text-pretty wrap-anywhere text-bad">{saved.problem}</p>
      )}
      {names.length > 0 && (
        <div className="grid gap-3.5 border-t pt-4">
          {names.length > 1 && (
            <Input
              type="search"
              aria-label="Search projects"
              placeholder="Search projects"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="text-sm"
            />
          )}
          {!found.length && <p role="status" className="text-sm text-muted-foreground">No matching projects</p>}
          {found.map((name) => (
            <Row key={name} label={name}>
              <div className="grid gap-1.5">
                <Segments
                  label={`Routine pushes in ${name}`}
                  value={`${saved.projects[name]}`}
                  of={[['null', 'Same as all'], ...ASKS]}
                  onPick={(v) => void pick(name, v)}
                />
                {earned(name).map((w) => (
                  <div key={w} className="flex items-center justify-between gap-3 px-1">
                    <span className="wrap-anywhere">{server ? labelOf(server, w) : w} merges by itself</span>
                    <Button variant="quiet" aria-label={`Remove ${w} in ${name}`} onClick={() => void turn(name, w, false)}>
                      Remove
                    </Button>
                  </div>
                ))}
                {Object.entries(saved.available[name] ?? {}).map(([w, count]) => (
                  <div key={w} className="flex items-center justify-between gap-3 px-1">
                    <span className="text-muted-foreground wrap-anywhere">
                      {server ? labelOf(server, w) : w}: {count} approved in a row
                    </span>
                    <Button variant="quiet" aria-label={`Automerge ${w} in ${name}`} onClick={() => void turn(name, w, true)}>
                      Automerge
                    </Button>
                  </div>
                ))}
              </div>
            </Row>
          ))}
        </div>
      )}
    </>
  );
}

const SECTIONS: [string, IconName][] = [
  ['Models', 'cube'],
  ['Workflows', 'models'],
  ['Pushes', 'pr'],
  ['Appearance', 'palette'],
  ['Guide', 'guide'],
];

export function Settings({ agent, at: first = 'Models', workflow, closed }: { agent?: string; at?: string; workflow?: string; closed?: () => void }) {
  const [at, setAt] = useState(first);
  const close = () => {
    set({ dialog: null });
    closed?.();
  };
  return (
    <Dialog open onOpenChange={close}>
      {/* One height for every section, so switching does not move the dialog. */}
      <DialogContent className="settings-dialog grid h-[min(696px,100dvh-2rem)] w-[min(760px,92vw)] grid-cols-[200px_1fr] grid-rows-[auto_1fr] overflow-hidden rounded-5xl p-0 shadow-popover max-[768px]:grid-cols-1 max-[768px]:grid-rows-[auto_auto_1fr]">
        <header className="col-span-full flex items-center justify-between border-b py-3.5 pr-4 pl-6 max-sm:pl-4">
          <DialogTitle className="mb-0 text-xl/7.5">Settings</DialogTitle>
          <button
            type="button"
            aria-label="Close"
            onClick={close}
            className="grid size-8 place-items-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <Icon name="clear" />
          </button>
        </header>
        <nav
          aria-label="Settings sections"
          className="flex flex-col gap-0.5 border-r bg-[color-mix(in_srgb,var(--card)_80%,black)] px-3 py-3.5 max-[768px]:flex-row max-[768px]:border-r-0 max-[768px]:border-b max-[768px]:py-2 max-sm:px-1.5"
        >
          {SECTIONS.map(([name, icon]) => (
            <button
              key={name}
              type="button"
              autoFocus={name === first}
              aria-current={name === at || undefined}
              onClick={() => setAt(name)}
              className="flex min-h-10 w-full items-center gap-3 rounded-lg px-2.5 text-left font-book max-[768px]:justify-center max-sm:text-sm max-sm:w-auto max-sm:flex-auto max-sm:px-1.5 max-sm:[&>svg]:hidden hover:bg-sidebar-accent/65 aria-[current]:bg-sidebar-accent aria-[current]:font-medium aria-[current]:text-sidebar-accent-foreground"
            >
              <Icon name={icon} />
              {name}
            </button>
          ))}
        </nav>
        <div className="min-h-0">
          <Models hidden={at !== 'Models'} agent={agent} />
          <Section title="Workflows" hidden={at !== 'Workflows'}>
            <WorkflowProjects shown={workflow} />
          </Section>
          <Section title="Pushes" hidden={at !== 'Pushes'}>
            <Pushes />
          </Section>
          <Section title="Appearance" hidden={at !== 'Appearance'}>
            <Row label="Theme">
              <Choice look="theme" label="Theme" of={THEMES} />
            </Row>
            <Row label="Sidebar counts" hint="When collapsed">
              <Choice look="counts" label="Sidebar counts" of={COUNTS} />
            </Row>
          </Section>
          <Section title="Guide" hidden={at !== 'Guide'}>
            <Guide toModels={() => setAt('Models')} />
          </Section>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** The agents and models of all projects, or of one. Each keeps its unsaved changes until the dialog
    closes, also while another section shows. */
function Models({ hidden, agent }: { hidden: boolean; agent?: string }) {
  const [saved, setSaved] = useState<Saved | null>(null);
  const [error, setError] = useState('');
  const [project, setProject] = useState(ALL);
  const [shared, setShared] = useState<Shared>({});
  const [tab, setTab] = useState(agent); // none yet: the default agent
  const [footer, setFooter] = useState<HTMLElement | null>(null);
  const [own, setOwn] = useState<Record<string, Own | undefined>>({});
  const [runners, setRunners] = useState<Record<string, Runner | undefined>>({});
  useEffect(() => {
    get<Saved>('/api/settings').then(setSaved, (e: Error) => setError(e.message));
  }, []);

  if (!saved) {
    return (
      <Section title="Models" hidden={hidden}>
        {error && <p role="alert" className="text-sm text-bad wrap-anywhere">{error}</p>}
      </Section>
    );
  }
  const scopeLabel = (s: string) => (s === ALL ? 'All projects' : s);
  const nameOf = (id: string) => agentName(saved, id);
  const scopeNote = (s: string) => {
    if (s === ALL) return nameOf(saved.all.agent);
    return saved.projects[s].own ? `Own settings, ${nameOf(saved.projects[s].agent)}` : 'Same as all projects';
  };
  return (
    <Section title="Models" hidden={hidden} footer={<div ref={setFooter} />}>
      <Row label="Settings for">
        <Combobox
          items={[ALL, ...Object.keys(saved.projects)]}
          value={project}
          onValueChange={(s) => s && setProject(s)}
          itemToStringLabel={scopeLabel}
          filter={(s, query) => matches(query, scopeLabel(s))}
          autoHighlight
        >
          <ComboboxTrigger aria-label="Settings for">{scopeLabel(project)}</ComboboxTrigger>
          <ComboboxContent className="settings-menu" label="Search projects" empty="No matching projects">
            {(s: string) => (
              <ComboboxItem key={s} value={s} className="py-1.5">
                {scopeLabel(s)}
                <ItemNote>{scopeNote(s)}</ItemNote>
              </ComboboxItem>
            )}
          </ComboboxContent>
        </Combobox>
      </Row>
      {project === ALL ? (
        <SharedModels {...{ hidden, footer, saved, setSaved, tab, setTab }} draft={shared} setDraft={setShared} />
      ) : (
        <ProjectModels
          key={project}
          {...{ hidden, footer, saved, setSaved, project }}
          draft={own[project]}
          setDraft={(next) => setOwn((all) => ({ ...all, [project]: typeof next === 'function' ? next(all[project]) : next }))}
          runner={runners[project] ?? saved.projects[project].runner}
          setRunner={(next) => setRunners((all) => ({ ...all, [project]: next }))}
        />
      )}
    </Section>
  );
}

const agentName = (saved: Saved, id: string) =>
  id === CLOUD ? 'Cloud' : saved.agents.find((a) => a.id === id)?.label ?? id;
const isWhole = (models: Setup['models']) => ROLES.every(([role]) => models[role]);
/** What an agent runs on, whether or not it is the default one. */
const modelsOf = (saved: Saved, id: string) => (id === saved.all.agent ? saved.all.models : saved.others[id]) ?? NONE;

/** Below the part that scrolls, which the section draws. */
const Save = ({ footer, disabled, onClick }: { footer: HTMLElement | null; disabled: boolean; onClick: () => void }) =>
  footer &&
  createPortal(
    <Button disabled={disabled} onClick={onClick} className="min-w-20 text-center transition-colors ease-out hover:brightness-100 enabled:hover:bg-foreground">
      Save
    </Button>,
    footer,
  );

function AgentSelect({ label, value, saved, onChange }: { label: string; value: string; saved: Saved; onChange: (id: string) => void }) {
  return (
    <Select value={value} onValueChange={(a) => a && a !== value && onChange(a)}>
      <SelectTrigger aria-label={label}>
        <AgentLogo agent={value} />
        <SelectValue className="flex-1 truncate text-left">{(id: string) => agentName(saved, id)}</SelectValue>
      </SelectTrigger>
      <SelectContent className="settings-menu">
        {saved.agents.map((a) => (
          <SelectItem key={a.id} value={a.id}>
            <span className="flex items-center gap-2">
              <span aria-hidden="true" className="flex"><AgentLogo agent={a.id} /></span>
              {a.label}
            </span>
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

const ListError = ({ of, error, retry }: { of: string; error?: string; retry: () => void }) =>
  error && (
    <p className="text-sm text-bad wrap-anywhere">
      Could not list {of}: {error}{' '}
      <button type="button" className="underline" onClick={retry}>
        Try again
      </button>
    </p>
  );

interface Part {
  hidden: boolean;
  footer: HTMLElement | null;
  saved: Saved;
  setSaved: (saved: Saved) => void;
}

/** The default agent, and one tab with the models of each agent and of the cloud. */
function SharedModels({ hidden, footer, saved, setSaved, tab: picked, setTab, draft, setDraft }: Part & {
  tab?: string;
  setTab: (id: string) => void;
  draft: Shared;
  setDraft: Dispatch<SetStateAction<Shared>>;
}) {
  const { busy, server } = useUi();
  const [first] = useState(saved.all.agent); // saving another default does not move you
  const tab = picked ?? first;
  const [changedKey, setChangedKey] = useState<boolean>(); // until the server's next state says so too
  useEffect(() => setChangedKey(undefined), [server?.cloud]);
  const connected = changedKey ?? !!server?.cloud;
  const inCloud = tab === CLOUD;
  const { list, retry } = useModels(hidden || (inCloud && !connected) ? undefined : tab);

  const standard = draft.agent ?? saved.all.agent;
  const models = (id: string) => draft.models?.[id] ?? modelsOf(saved, id);
  const cloud = { ...saved.cloud, ...draft.cloud };
  const changedModels = Object.keys(draft.models ?? {}).filter((id) => ROLES.some(([r]) => models(id)[r] !== modelsOf(saved, id)[r]));
  const changedQuick = Object.keys(draft.quick ?? {}).filter((id) => draft.quick![id] !== saved.quick[id]);
  const changedCloud = CLOUD_ROLES.some(([r]) => cloud[r] !== saved.cloud[r]);
  const changed = standard !== saved.all.agent || !!changedModels.length || !!changedQuick.length || changedCloud;
  const missing = [standard, ...changedModels].find((id) => !isWhole(models(id)));
  const disabled = !changed || !!missing || busy.has('settings');
  const save = async () => {
    if (disabled) return;
    const out = await saveModels({
      agent: standard,
      models: Object.fromEntries(changedModels.map((id) => [id, models(id)])),
      quick: Object.fromEntries(changedQuick.map((id) => [id, draft.quick![id]])),
      cloud: changedCloud ? cloud : undefined,
    });
    if (!out?.settings) return;
    setSaved(out.settings);
    setDraft((now) => (now === draft ? {} : now));
  };

  const roles: [keyof Saved['cloud'], string, string][] = inCloud || tab in saved.quick ? CLOUD_ROLES : ROLES;
  const values: Partial<Saved['cloud']> = inCloud ? cloud : { ...models(tab), quick: draft.quick?.[tab] ?? saved.quick[tab] };
  const pick = (role: keyof Saved['cloud'], value: string) => {
    if (inCloud) setDraft({ ...draft, cloud: { ...draft.cloud, [role]: value } });
    else if (role === 'quick') setDraft({ ...draft, quick: { ...draft.quick, [tab]: value } });
    else setDraft({ ...draft, models: { ...draft.models, [tab]: { ...models(tab), [role]: value } } });
  };
  const note = inCloud
    ? connected
      ? 'Used for new /cloud tasks in every project. A task that has started keeps its models.'
      : 'Add a key to change the models.'
    : tab === standard
      ? 'Used for new chats and sub-agents. A task that has started keeps its agent.'
      : `Used when you switch a task to it, for example with /${commandOf(tab)}.`;

  return (
    <>
      <Save footer={footer} disabled={disabled} onClick={() => void save()} />
      <Row label="Default agent" hint="Runs new tasks">
        <AgentSelect
          label="Default agent"
          value={standard}
          saved={saved}
          onChange={(id) => {
            setDraft({ ...draft, agent: id });
            if (!isWhole(models(id))) setTab(id); // it needs some first
          }}
        />
      </Row>
      <Tabs value={tab} onValueChange={(id) => setTab(id as string)}>
        <TabsList aria-label="Models of" className="flex-wrap gap-x-5 max-sm:gap-x-3">
          {[...saved.agents.map((a) => a.id), CLOUD].map((id) => (
            <TabsTrigger key={id} value={id} className="flex items-center gap-1.5 py-2.5 transition-colors ease-out">
              <span aria-hidden="true" className="flex max-sm:hidden"><AgentLogo agent={id === CLOUD ? 'cursor' : id} /></span>
              {agentName(saved, id)}
              {id === standard && <Badge className="px-1.75 text-2xs/4 text-foreground max-[390px]:sr-only">Default</Badge>}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value={tab} tabIndex={-1} className="grid gap-3.5 pt-4 outline-none">
          {inCloud && (
            <div className="rounded-2xl border">
              <CloudItem
                connected={connected}
                onChange={(now) => {
                  setChangedKey(now);
                  if (now) loadModels(CLOUD); // another key can offer others
                }}
              />
            </div>
          )}
          {roles.map(([role, label, hint]) => (
            <Row key={role} label={label} hint={hint}>
              {inCloud && !connected ? (
                <span className="text-muted-foreground wrap-anywhere">{values[role]}</span>
              ) : (
                <ModelPicker
                  key={tab}
                  menuClassName="settings-menu"
                  role={label}
                  value={values[role] ?? ''}
                  list={list}
                  onChange={(value) => pick(role, value)}
                />
              )}
            </Row>
          ))}
          {(!inCloud || connected) && (
            <ListError of={inCloud ? 'the cloud models' : `${agentName(saved, tab)}’s models`} error={list?.error} retry={retry} />
          )}
          <p className="text-sm/5 text-muted-foreground wrap-anywhere">{note}</p>
          {changed && missing && (
            <p role="status" className="text-sm/5 text-need">
              Pick all four models of {agentName(saved, missing)} to save.
            </p>
          )}
        </TabsContent>
      </Tabs>
    </>
  );
}

/** One project: the same as all projects, or its own agent and models. */
function ProjectModels({ hidden, footer, saved, setSaved, project, draft: changes, setDraft, runner, setRunner }: Part & {
  project: string;
  draft?: Own;
  setDraft: Dispatch<SetStateAction<Own | undefined>>;
  runner: Runner;
  setRunner: (runner: Runner) => void;
}) {
  const { busy } = useUi();
  const before = saved.projects[project];
  const draft = changes ?? before;
  const shown = draft.own ? draft : saved.all;
  const { list, retry } = useModels(hidden ? undefined : shown.agent);
  const change = (next: Partial<Own>) => setDraft({ ...draft, ...next });
  const changed =
    runner !== before.runner ||
    draft.own !== before.own ||
    (draft.own && (draft.agent !== before.agent || ROLES.some(([role]) => draft.models[role] !== before.models[role])));
  const disabled = !changed || (draft.own && !isWhole(draft.models)) || busy.has('settings');
  const save = async () => {
    if (disabled) return;
    const out = await saveProject(project, draft.own ? { agent: draft.agent, models: draft.models } : null, runner);
    if (!out?.settings) return;
    setSaved(out.settings);
    setDraft((now) => (now === changes ? undefined : now));
  };
  const inWords = (value: string) => {
    const [id, effort] = split(value);
    const label = list?.models.find((m) => m.id === id)?.label ?? id;
    return effort ? `${label} ${effortName(effort)}` : label;
  };
  return (
    <>
      <Save footer={footer} disabled={disabled} onClick={() => void save()} />
      <RadioGroup
        data-row
        aria-label="Agent and models"
        value={draft.own ? 'own' : 'same'}
        onValueChange={(v) => {
          // Without its own saved settings, the next start is from the global ones of that moment.
          if (v === 'same' && !before.own) setDraft(undefined);
          else change({ own: v === 'own' });
        }}
        className="flex flex-wrap gap-x-5 gap-y-2 text-sm"
      >
        {[
          ['same', 'Same as all projects'],
          ['own', 'Own agent and models'],
        ].map(([value, label]) => (
          <label key={value} className="flex w-fit items-center gap-2.25">
            <RadioGroupItem value={value} aria-label={label} /> {label}
          </label>
        ))}
      </RadioGroup>
      <Row label="Agent">
        {draft.own ? (
          <AgentSelect
            label="Agent"
            value={draft.agent}
            saved={saved}
            // Model names differ between agents, so each brings its own.
            onChange={(id) => change({ agent: id, models: before.agent === id ? before.models : modelsOf(saved, id) })}
          />
        ) : (
          <span className="flex items-center gap-2"><AgentLogo agent={shown.agent} />{agentName(saved, shown.agent)}</span>
        )}
      </Row>
      <Row label="Runs in" hint="New tasks">
        <Segments label="Runs in" value={runner} of={RUNNERS} onPick={(v) => setRunner(v as Runner)} />
      </Row>
      {runner === 'acp' && (
        <p className="text-sm/5 text-muted-foreground">Cabana runs the agents itself, which is new.</p>
      )}
      <div className="grid gap-3.5 border-t pt-4">
        {ROLES.map(([role, label, hint]) => (
          <Row key={role} label={label} hint={hint}>
            {draft.own ? (
              <ModelPicker
                menuClassName="settings-menu"
                role={label}
                value={draft.models[role]}
                list={list}
                onChange={(value) => change({ models: { ...draft.models, [role]: value } })}
              />
            ) : (
              <span className="text-muted-foreground wrap-anywhere">{inWords(shown.models[role])}</span>
            )}
          </Row>
        ))}
      </div>
      <ListError of={`${agentName(saved, shown.agent)}’s models`} error={list?.error} retry={retry} />
      <p className="text-sm/5 text-muted-foreground wrap-anywhere">
        Used for new chats and sub-agents. A task that has started keeps its agent.
      </p>
    </>
  );
}
