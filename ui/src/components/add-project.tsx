import { type FormEvent, useEffect, useRef, useState } from 'react';
import { type Checked, type Forge, get, post, type RemoteRepositories, type RemoteRepository, type Repository } from '@/api';
import { Chevron, Icon } from '@/components/icons';
import { Row, SettingsDialog } from '@/components/settings-dialog';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Combobox, ComboboxContent, ComboboxItem, ComboboxTrigger } from '@/components/ui/combobox';
import { Input } from '@/components/ui/input';
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group';
import { ItemNote } from '@/components/ui/select';
import { FORGE } from '@/format';
import { addProject, set, useUi } from '@/state';

const COMMANDS = [
  ['setup', 'Setup', 'In each new copy', 'npm ci'],
  ['test', 'Tests', 'Before a push', 'npm test'],
  ['lint', 'Lint', 'Before a push', 'npm run lint'],
] as const;
const TYPED = 'Use this path'; // the item for a path you typed
const CLONE = 'Clone this repository'; // for a name you typed

/** On this computer, or with `remote` still to clone. */
type Choice = Repository & { remote?: RemoteRepository };
const remoteChoice = (remote: RemoteRepository, name = remote.name.split('/').at(-1)!): Choice => ({
  name,
  path: `${remote.host}/${remote.name}`,
  remote,
});

type Text = 'name' | 'base' | 'host' | 'setup' | 'test' | 'lint';
type Values = Record<Text, string> & { forge: Forge | '' };

const close = () => set({ dialog: null });
const isPath = (text: string) => /^[/~]/.test(text);

/** Truncate the parent directories first, so the folder name stays visible. */
const RepositoryPath = ({ path }: { path: string }) => (
  <bdi dir="rtl" title={path} className="block truncate text-left">
    <bdi dir="ltr">{path}</bdi>
  </bdi>
);

/** Every word has to be in the path, which ends in the name. */
function matches(r: Choice, query: string): boolean {
  const words = query.toLowerCase().split(/\s+/);
  return r.name === TYPED || r.name === CLONE || words.every((word) => r.path.toLowerCase().includes(word));
}

function PickRepository({ path, onPick }: { path: string; onPick: (choice: Choice) => void }) {
  const [found, setFound] = useState<Repository[] | null>(null);
  const [away, setAway] = useState<RemoteRepositories | null>(null);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  useEffect(() => {
    get<Repository[]>('/api/repositories').then(setFound, (e: Error) => setError(e.message));
    get<RemoteRepositories>('/api/repositories/remote').then(setAway, () => {}); // it stays with those here
  }, []);
  const typed = query.trim();
  // Enter takes the first item, so a typed path comes before repositories that only contain it.
  const exact = found?.find((r) => r.path === typed);
  const first = exact ?? (isPath(typed) && { name: TYPED, path: typed });
  const remote = (away?.repositories ?? []).map((r) => remoteChoice(r));
  // Only the latest are listed, so any other can be typed as owner/name.
  const named = /^\w[\w.-]*(\/\w[\w.-]*)+$/.test(typed) && !remote.some((r) => r.remote?.name.toLowerCase() === typed.toLowerCase());
  const items: Choice[] = [
    ...(first ? [first] : []),
    ...(found ?? []).filter((r) => r !== exact),
    ...remote,
    ...(named ? (away?.accounts ?? []).map((a) => remoteChoice({ ...a, name: typed }, CLONE)) : []),
  ];
  const how = away?.accounts.length ? 'Type owner/name or a full path.' : 'Type its full path.';
  const none = [items.length ? 'No repository matches.' : 'None found.', how, ...(away?.problems ?? [])].join(' ');
  return (
    <Combobox
      items={items}
      value={path ? { name: '', path } : null}
      onValueChange={(r) => r && onPick(r)}
      onInputValueChange={setQuery}
      itemToStringLabel={(r) => r.path}
      isItemEqualToValue={(a, b) => a.path === b.path}
      filter={matches}
      autoHighlight
    >
      <ComboboxTrigger autoFocus aria-label="Repository" title={path || undefined}>
        <span className="flex items-center gap-2.5">
          <Icon name="folder" tone="mute" />
          {path ? (
            <RepositoryPath path={path} />
          ) : (
            <span className="font-normal text-muted-foreground">Search repositories or type a path</span>
          )}
        </span>
      </ComboboxTrigger>
      <ComboboxContent
        className="settings-menu"
        label="Search repositories"
        placeholder="Search or type a path"
        empty={error || (found ? none : 'Looking for repositories')}
      >
        {(r: Choice) => (
          <ComboboxItem key={`${r.name} ${r.path}`} value={r} className="py-1.5">
            <span className="flex items-center gap-2">
              {r.name}
              {r.remote && <Icon name={r.remote.forge} tone="mute" className="size-3.5" />}
            </span>
            <ItemNote><RepositoryPath path={r.path} /></ItemNote>
          </ComboboxItem>
        )}
      </ComboboxContent>
    </Combobox>
  );
}

const ForgeChoice = ({ value, onChange }: { value: Forge | ''; onChange: (value: Forge) => void }) => (
  <RadioGroup
    data-row
    aria-label="GitHub or GitLab"
    value={value}
    onValueChange={(v) => onChange(v as Forge)}
    className="flex flex-wrap gap-4"
  >
    {(['github', 'gitlab'] as const).map((f) => (
      <label key={f} className="flex items-center gap-2.25">
        <RadioGroupItem value={f} aria-label={FORGE[f]} /> {FORGE[f]}
      </label>
    ))}
  </RadioGroup>
);

/** Adds a Git repository on this computer, or clones one first. Its `origin` fills in most of it. */
export function AddProject({ added: onAdded }: { added?: (name: string) => void }) {
  const { busy } = useUi();
  const [path, setPath] = useState('');
  const [cloning, setCloning] = useState(false);
  const [checked, setChecked] = useState<Checked | null>(null);
  const [error, setError] = useState('');
  const [values, setValues] = useState<Values | null>(null);
  const latest = useRef(0);
  const shown = useRef(false);
  useEffect(() => {
    shown.current = true;
    return () => {
      shown.current = false;
    };
  }, []);

  const pick = async ({ path: next, remote }: Choice) => {
    latest.current += 1;
    const mine = latest.current;
    setPath(next);
    setCloning(!!remote);
    setChecked(null);
    setError('');
    try {
      const out = remote
        ? await post<Checked>('/api/repositories/clone', remote)
        : await post<Checked>('/api/projects/check', { path: next });
      if (mine !== latest.current) return; // you picked another one meanwhile
      setPath(out.path);
      setChecked(out);
      const { forge, host } = out.remote;
      setValues({ name: out.name, base: out.base, forge, host, setup: '', test: '', lint: '' });
    } catch (e) {
      if (mine === latest.current) setError((e as Error).message);
    }
  };

  const change = (next: Partial<Values>) => setValues((all) => all && { ...all, ...next });
  const field = (key: Text, label: string, placeholder?: string) => (
    <Input
      aria-label={label}
      value={values?.[key] ?? ''}
      onChange={(e) => change({ [key]: e.currentTarget.value })}
      placeholder={placeholder}
      autoComplete="off"
      autoCapitalize="off"
      spellCheck={false}
    />
  );
  const state = checked?.remote.state;
  const asks = state === 'found' || state === 'unclear';
  const ready =
    !!values?.name.trim() &&
    !!values.base.trim() &&
    state !== 'unusable' &&
    (!asks || (!!values.forge && !!values.host.trim()));

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!checked || !values || !ready) return;
    const { name, base, forge, host, setup, test, lint } = values;
    const data = { path: checked.path, name: name.trim(), base, setup: [setup], test: [test], lint: [lint] };
    const added = await addProject({ ...data, ...(asks && { forge, host }) });
    if (!added || !shown.current) return; // you may have opened another dialog meanwhile
    close();
    onAdded?.(data.name); // it can open the next dialog
  };

  return (
    <SettingsDialog
      title="Add project"
      action="Add project"
      dismiss="Cancel"
      disabled={!ready || !checked || busy.has('project')}
      onSubmit={save}
    >
      <PickRepository path={path} onPick={pick} />
      {error && (
        <p role="alert" className="text-sm text-bad wrap-anywhere">
          {error}
        </p>
      )}
      {path && !checked && !error && <p role="status" className="text-sm text-muted-foreground">{cloning ? 'Cloning to this computer' : 'Reading the repository'}</p>}
      {checked && values && (
        <>
          <Row label="Name">{field('name', 'Name')}</Row>
          <Row label="Base branch">{field('base', 'Base branch')}</Row>
          <Row label="Remote">
            {state === 'found' && (
              <span className="flex items-center gap-2 wrap-anywhere">
                {values.forge && <Icon name={values.forge} className="size-3.5" />}
                {values.forge && FORGE[values.forge]} on {values.host}
              </span>
            )}
            {state === 'unclear' && (
              <div className="grid gap-1.5">
                <p className="text-need wrap-anywhere">
                  {checked.remote.problem} Pick one{checked.remote.host ? '.' : ' and enter the host.'}
                </p>
                <ForgeChoice value={values.forge} onChange={(forge) => change({ forge })} />
              </div>
            )}
            {state === 'none' && (
              <span className="text-muted-foreground wrap-anywhere">
                None. Approving merges into {values.base} on this computer.
              </span>
            )}
            {state === 'unusable' && <span className="text-bad wrap-anywhere">{checked.remote.problem}</span>}
          </Row>
          {state === 'unclear' && <Row label="Host">{field('host', 'Host', 'git.example.com')}</Row>}
          <Collapsible key={checked.path} className="border-t pt-3">
            <CollapsibleTrigger className="group flex w-full items-center gap-2 rounded-lg py-1 text-sm font-semibold hover:bg-accent">
              <Chevron />
              More options
            </CollapsibleTrigger>
            <CollapsibleContent className="grid gap-3.5 pt-3">
              {state === 'found' && (
                <>
                  <Row label="Hosted on">
                    <ForgeChoice value={values.forge} onChange={(forge) => change({ forge })} />
                  </Row>
                  <Row label="Host">{field('host', 'Host')}</Row>
                </>
              )}
              {COMMANDS.map(([key, label, hint, example]) => (
                <Row key={key} label={label} hint={hint}>
                  {field(key, label, example)}
                </Row>
              ))}
            </CollapsibleContent>
          </Collapsible>
        </>
      )}
    </SettingsDialog>
  );
}
