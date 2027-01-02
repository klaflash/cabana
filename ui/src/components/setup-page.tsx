import { Menu } from '@base-ui/react/menu';
import { type FormEvent, type ReactNode, useCallback, useEffect, useId, useRef, useState } from 'react';
import { get, post, type ServerState, type SetupJob, type SetupState } from '@/api';
import { CopyButton } from '@/components/copy-code';
import { Icon } from '@/components/icons';
import { AgentLogo } from '@/components/model-name';
import { Column, External, Title } from '@/components/text';
import { Button, buttonVariants } from '@/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { ITEM, POPUP } from '@/components/ui/select';
import { install, useInstall } from '@/install';
import { cn } from '@/lib/utils';
import { byId, goTo, set } from '@/state';

const POLL = 1000;
type Jobs = SetupState['jobs'];

const CARD = 'divide-y divide-card-border rounded-4xl border border-card-border bg-card';

/** What you must set up, what you should and what you may. */
const Part = ({ title, hint, children }: { title: string; hint: string; children: ReactNode }) => (
  <section aria-label={title} className="mt-12">
    <h2 className="text-question font-semibold">{title}</h2>
    <p className="mb-3 text-muted-foreground">{hint}</p>
    {children}
  </section>
);

const Group = ({ id, title, hint, warn, children }: { id: string; title: string; hint: string; warn?: boolean; children: ReactNode }) => (
  <section id={id} aria-label={title} className="mt-7 scroll-mt-24">
    <h3 className="text-base font-semibold">{title}</h3>
    <p className="mb-3 text-sm text-muted-foreground">{hint}</p>
    <div className={cn(CARD, warn && 'border-need/50')}>{children}</div>
  </section>
);

export const Done = ({ children, className }: { children: string; className?: string }) => (
  <span className={cn('flex items-center gap-1.5 text-sm font-medium whitespace-nowrap', className)}>
    <Icon name="ok" tone="ok" />
    {children}
  </span>
);

/** One thing to set up. Below it, what its install or login needs from you. */
export function Item({
  logo,
  name,
  hint,
  job,
  onCancel,
  action,
  children,
}: {
  logo: ReactNode;
  name: string;
  hint?: string;
  job?: SetupJob;
  onCancel?: () => void;
  action: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div role="group" aria-label={name} className="px-4 py-3">
      <div className="flex min-h-9.5 flex-wrap items-center gap-x-3 gap-y-2">
        <span className="grid w-5 shrink-0 place-items-center">{logo}</span>
        <span className="flex-auto font-label whitespace-nowrap">{name}</span>
        {job?.running ? <Button variant="ghost" onClick={onCancel}>Cancel</Button> : action}
      </div>
      {hint && <p className="ml-8 text-sm text-muted-foreground">{hint}</p>}
      {job?.running && (
        <div role="status" className="mt-1 ml-8 flex flex-wrap items-center gap-x-3 gap-y-2 text-sm">
          <Icon name="work" tone="work" />
          <span>{job.doing}</span>
          {job.code && (
            <span className="flex items-center gap-1">
              <code className="rounded-sm border px-2 font-mono text-base select-all">{job.code}</code>
              <CopyButton text={job.code} label="Copy code" />
            </span>
          )}
          {job.url && (
            <External href={job.url} className={buttonVariants({ variant: job.code ? 'outline' : 'quiet' })}>
              {job.code ? 'Open GitHub' : 'Open the page again'}
            </External>
          )}
        </div>
      )}
      {job?.error && (
        <p role="alert" className="mt-1 ml-8 text-sm text-bad wrap-anywhere">
          {job.error}
        </p>
      )}
      {children && <div className="mt-2 ml-8">{children}</div>}
    </div>
  );
}

const Field = ({ label, children }: { label: string; children: ReactNode }) => (
  <label className="block min-w-50 flex-1 text-sm [&_input]:border-muted-foreground/75">
    <span className="mb-1 block text-muted-foreground">{label}</span>
    {children}
  </label>
);

/** gitlab.com logs in through the browser. Any other server needs a token. */
function GitLabForm({ another, onSend }: { another: boolean; onSend: (data: { host: string; token: string }) => void }) {
  const [host, setHost] = useState(another ? '' : 'gitlab.com');
  const [token, setToken] = useState('');
  const server = host.trim().toLowerCase();
  const own = server !== 'gitlab.com';
  return (
    <form
      className="flex flex-wrap items-end gap-3 pb-1"
      onSubmit={(e) => {
        e.preventDefault();
        onSend({ host: server, token: own ? token : '' });
      }}
    >
      <Field label="GitLab server">
        <Input value={host} onChange={(e) => setHost(e.currentTarget.value)} autoFocus autoCapitalize="off" autoComplete="off" spellCheck={false} />
      </Field>
      {own && (
        <Field label="Access token">
          <Input type="password" value={token} onChange={(e) => setToken(e.currentTarget.value)} autoComplete="off" />
        </Field>
      )}
      <Button type="submit" variant="outline" disabled={!server || (own && !token.trim())}>
        {own ? 'Connect' : 'Log in'}
      </Button>
      {own && /^[a-z0-9][a-z0-9.-]*(:\d+)?$/.test(server) && (
        <p className="w-full text-sm text-muted-foreground">
          <External
            className="underline underline-offset-3"
            href={`https://${server}/-/user_settings/personal_access_tokens?name=cabana&scopes=api,write_repository`}
          >
            Create a token on {server}
          </External>{' '}
          with the scopes api and write_repository.
        </p>
      )}
    </form>
  );
}

function IdentityForm({ from, onSaved }: { from: SetupState; onSaved: () => void }) {
  const [name, setName] = useState<string>();
  const [email, setEmail] = useState<string>();
  const [error, setError] = useState('');
  // GitHub's suggestion can arrive after the form does.
  const its = name ?? (from.git.name || from.suggested?.name || '');
  const address = email ?? (from.git.email || from.suggested?.email || '');
  const save = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await post('/api/setup/git', { name: its, email: address });
      onSaved();
    } catch (x) {
      setError((x as Error).message);
    }
  };
  return (
    <form onSubmit={save} className="flex flex-wrap items-end gap-3 px-4 py-4">
      <Field label="Name">
        <Input value={its} onChange={(e) => setName(e.currentTarget.value)} autoComplete="name" />
      </Field>
      <Field label="Email">
        <Input value={address} onChange={(e) => setEmail(e.currentTarget.value)} autoComplete="email" />
      </Field>
      <Button type="submit" variant="outline" disabled={!its.trim() || !address.trim()}>
        Save
      </Button>
      {error && (
        <p role="alert" className="w-full text-sm text-bad">
          {error}
        </p>
      )}
    </form>
  );
}

/** What you do yourself, in order. */
const Steps = ({ steps, tone }: { steps: { what: ReactNode; why?: string }[]; tone?: 'need' }) => (
  <ol className="grid gap-4">
    {steps.map(({ what, why }, n) => (
      <li key={n} className="flex gap-3">
        <span
          aria-hidden="true"
          className={cn('grid size-6 shrink-0 place-items-center rounded-full border text-sm font-semibold', tone === 'need' && 'border-need text-need')}
        >
          {n + 1}
        </span>
        <div>
          <p>{what}</p>
          {why && <p className="text-sm text-muted-foreground">{why}</p>}
        </div>
      </li>
    ))}
  </ol>
);

const B = ({ children }: { children: string }) => <b className="font-semibold">{children}</b>;
const INSTALL = {
  safari: [
    { what: <>In the menu bar, choose <B>File</B>, then <B>Add to Dock</B>.</>, why: 'Needs macOS Sonoma 14 or later.' },
    { what: <>Click <B>Add</B>, then open Cabana from the Dock.</> },
  ],
  chrome: [
    { what: <>Open Chrome’s menu <B>⋮</B> and choose <B>Cast, save, and share</B>, then <B>Install page as app</B>.</> },
    { what: <>Click <B>Install</B>. Cabana opens in its own window.</> },
  ],
};

/** Chrome lets the page open its install window. Safari does not, so there you get the steps. */
function AppItem({ inDock }: { inDock: boolean }) {
  const how = useInstall();
  const done = inDock || how === 'done';
  return (
    <Item
      logo={<Icon name="layout" />}
      name="Cabana in its own window"
      action={
        done ? (
          <Done>Installed</Done>
        ) : (
          how === 'button' && (
            <Button variant="outline" aria-label="Install: Cabana" onClick={() => void install()}>
              Install
            </Button>
          )
        )
      }
    >
      {!done && (how === 'safari' || how === 'chrome') && <Steps steps={INSTALL[how]} />}
      {!done && how === 'other' && <p className="text-sm text-muted-foreground">Open this page in Chrome or Safari to install it.</p>}
    </Item>
  );
}

const TURN_OFF = [
  { name: 'Share usage analytics', where: 'General', why: 'It sends usage data until you do.' },
  { name: 'Automatic updates', where: 'Updates', why: 'A new version can break Cabana.' },
];
const TURNED_OFF = 'cabana.orchestrator-off';
const wasTurnedOff = () => {
  try {
    return localStorage.getItem(TURNED_OFF) === 'yes';
  } catch {
    return false;
  }
};

/** Cabana cannot read these two switches, so it takes your word for them and never waits for it. */
function OrchestratorItem({ off, onOpen, onChange }: { off: boolean; onOpen: () => void; onChange: (off: boolean) => void }) {
  return (
    <Item
      logo={off ? <Icon name="models" /> : <Icon name="bad" tone="need" />}
      name="Turn off two settings"
      action={
        <span className="flex items-center gap-2">
          {off && <Done>Turned off</Done>}
          {off && (
            <Button variant="ghost" aria-label="Show steps: Orchestrator" onClick={() => onChange(false)}>
              Show steps
            </Button>
          )}
          <Button variant="outline" aria-label="Open app: Orchestrator" onClick={onOpen}>
            Open app
          </Button>
        </span>
      }
    >
      {!off && (
        <>
          <Steps
            tone="need"
            steps={TURN_OFF.map(({ name, where, why }) => ({
              what: (
                <>
                  In its settings, open <B>{where}</B> and turn off <B>{name}</B>.
                </>
              ),
              why,
            }))}
          />
          <Button variant="outline" className="mt-4 mb-1" onClick={() => onChange(true)}>
            I turned both off
          </Button>
        </>
      )}
    </Item>
  );
}

export function CloudSetting({ logo, name, status, action, children }: {
  logo: ReactNode;
  name: string;
  status?: ReactNode;
  action: ReactNode;
  children: ReactNode;
}) {
  return (
    <div role="group" aria-label={name} className="px-4 py-3 text-sm">
      <div className="ml-8 flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <div className="-ml-8 flex items-center gap-3">
          <span className="grid w-5 shrink-0 place-items-center">{logo}</span>
          <span className="font-semibold">{name}</span>
          {status}
        </div>
        {action}
      </div>
      <div className="mt-1 ml-8 text-xs text-pretty text-muted-foreground">{children}</div>
    </div>
  );
}

function CloudKeyMenu({ busy, replace, remove }: { busy: boolean; replace: () => void; remove: () => void }) {
  const [confirm, setConfirm] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const warning = useId();
  const item = cn(ITEM, 'focus-visible:outline-solid focus-visible:-outline-offset-2');
  return (
    <>
      <Menu.Root>
        <Menu.Trigger
          ref={trigger}
          disabled={busy}
          aria-label="Cloud key actions"
          title="Cloud key actions"
          className={cn(buttonVariants({ variant: 'ghost' }), 'grid size-10 place-items-center aria-expanded:bg-accent')}
        >
          <Icon name="more" />
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Positioner align="end" sideOffset={6} className="z-50">
            <Menu.Popup className={POPUP} finalFocus={!confirm}>
              <Menu.Item className={item} onClick={replace}>Replace key</Menu.Item>
              <Menu.Item className={cn(item, 'text-destructive')} onClick={() => setConfirm(true)}>Remove key</Menu.Item>
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
      {confirm && (
        <Dialog open onOpenChange={setConfirm}>
          <DialogContent aria-describedby={warning} finalFocus={trigger}>
            <DialogTitle>Remove API key?</DialogTitle>
            <p id={warning} className="text-sm text-muted-foreground">
              This removes the key from this Mac’s Keychain. If you don’t have a copy, you’ll need to generate a new key to reconnect.
            </p>
            <DialogFooter>
              <Button autoFocus variant="outline" onClick={() => setConfirm(false)}>Cancel</Button>
              <Button disabled={busy} onClick={() => {
                setConfirm(false);
                remove();
              }}>Remove key</Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}

/** The key goes to the macOS Keychain and never comes back to this page. */
export function CloudItem({ connected, hint, onChange }: { connected: boolean; hint?: string; onChange: (connected: boolean) => void }) {
  const [open, setOpen] = useState(false);
  const guide = open || connected || !hint; // the setup page says what it is for first
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const send = async (path: 'cloud' | 'cloud/remove', data: object = {}) => {
    setBusy(true);
    try {
      await post(`/api/setup/${path}`, data);
      setOpen(false);
      setKey('');
      setError('');
      onChange(path === 'cloud');
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  };
  const Row = hint ? Item : CloudSetting;
  const status = connected && !open && <Done className={hint ? undefined : 'text-xs font-normal text-muted-foreground'}>Key added</Done>;
  const link = cn('underline underline-offset-3', !hint && 'text-foreground');
  const integrations = <External className={link} href="https://grok.com/dashboard/integrations">Integrations</External>;
  const connect = hint ? 'outline' : 'default';
  return (
    <Row
      logo={<Icon name="cursor" />}
      name="Cloud agents"
      hint={hint}
      status={status}
      action={
        open ? (
          <Button
            variant="ghost"
            onClick={() => {
              setOpen(false);
              setError('');
            }}
          >
            Cancel
          </Button>
        ) : connected ? (
          <span className="flex items-center gap-2">
            {hint && status}
            <CloudKeyMenu busy={busy} replace={() => setOpen(true)} remove={() => void send('cloud/remove')} />
          </span>
        ) : (
          <Button variant={connect} aria-label="Connect: Cloud agents" onClick={() => setOpen(true)}>
            Connect
          </Button>
        )
      }
    >
      {(guide || error) && (
        <>
          {open && (
            <form
              className="mb-3 flex flex-wrap items-end gap-3 text-foreground"
              onSubmit={(e) => {
                e.preventDefault();
                void send('cloud', { key });
              }}
            >
              <Field label="API key">
                <Input type="password" value={key} onChange={(e) => setKey(e.currentTarget.value)} autoFocus autoComplete="off" />
              </Field>
              <Button type="submit" variant={connect} disabled={busy || !key.trim()}>
                {busy ? 'Checking' : 'Connect'}
              </Button>
              <p className={cn('w-full text-muted-foreground', hint && 'text-sm')}>
                <External className={link} href="https://grok.com/dashboard/api-keys">
                  Create a key
                </External>{' '}
                and set a spend limit there. Cabana keeps the key in the macOS Keychain.
              </p>
            </form>
          )}
          {error && (
            <p role="alert" className="mb-3 text-sm text-bad wrap-anywhere">
              {error}
            </p>
          )}
          {guide && (hint ? (
            <p className="text-sm text-muted-foreground">
              Cursor also needs access to your code. In its dashboard, under {integrations}, log in to GitHub or GitLab and
              allow your repositories. After adding one on GitLab, choose Manage &gt; Sync Repos there. GitLab projects must be on gitlab.com.
            </p>
          ) : (
            <>
              <p>Sign in and grant access in Cursor’s {integrations}.</p>
              <ul className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 max-sm:grid-cols-1">
                <li className="col-span-full grid grid-cols-subgrid gap-y-0.5">
                  <span className="flex items-start gap-2 font-medium text-foreground">
                    <Icon name="github" className="mt-0.5" /> GitHub
                  </span>
                  <span className="max-sm:ml-6">Choose which repositories to share.</span>
                </li>
                <li className="col-span-full grid grid-cols-subgrid gap-y-0.5">
                  <span className="flex items-start gap-2 font-medium text-foreground">
                    <Icon name="gitlab" className="mt-0.5" /> GitLab.com only
                  </span>
                  <span className="max-sm:ml-6">
                    Add a project, then use <span className="whitespace-nowrap text-foreground">Manage → Sync Repos</span>.
                  </span>
                </li>
              </ul>
            </>
          ))}
        </>
      )}
    </Row>
  );
}

/** What a new computer still needs. It is the first page until there is a project, and /setup opens it again. */
export function SetupPage({ state }: { state: ServerState }) {
  const [now, setNow] = useState<SetupState | null>(null);
  const [error, setError] = useState('');
  const [gitlab, setGitlab] = useState(false);
  const [off, setOff] = useState(wasTurnedOff);
  const latest = useRef(0);

  const load = useCallback(async () => {
    latest.current += 1;
    const mine = latest.current;
    try {
      const next = await get<SetupState>('/api/setup');
      if (mine !== latest.current) return;
      setNow(next);
      setError('');
    } catch (e) {
      if (mine === latest.current) setError((e as Error).message);
    }
  }, []);

  // You may have changed something in System Settings meanwhile.
  useEffect(() => {
    void load();
    addEventListener('focus', load);
    return () => {
      latest.current += 1;
      removeEventListener('focus', load);
    };
  }, [load]);

  const running = !!now && Object.values(now.jobs).some((j) => j?.running);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(async () => {
      const jobs = await get<Jobs>('/api/setup/jobs').catch(() => null);
      if (!jobs) return;
      setNow((all) => {
        // Whatever ended has changed what is left.
        if (all?.jobs.gitlab?.running && !jobs.gitlab?.running && !jobs.gitlab?.error) setGitlab(false);
        if (all && Object.entries(all.jobs).some(([step, j]) => j?.running && !jobs[step]?.running)) void load();
        return all && { ...all, jobs };
      });
    }, POLL);
    return () => clearInterval(timer);
  }, [running, load]);

  const send = async (path: string, data: object = {}) => {
    try {
      const jobs = await post<Jobs>(`/api/setup/${path}`, data);
      setNow((all) => all && { ...all, jobs });
      setError('');
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const row = (step: string) => ({ job: now?.jobs[step], onCancel: () => void send(`cancel/${step}`) });
  const button = (label: string, name: string, run: () => void) => (
    <Button variant="outline" aria-label={`${label}: ${name}`} onClick={run}>
      {label}
    </Button>
  );

  const first = !state.projects.length;
  const signed = !!now?.git.name && !!now.git.email;
  const turnOff = (value: boolean) => {
    setOff(value);
    try {
      localStorage.setItem(TURNED_OFF, value ? 'yes' : '');
    } catch {
      // Storage may be blocked. It still holds for this page.
    }
  };
  const missing = now
    ? [
        !now.agent && { at: 'setup-agent', what: 'Connect an agent' },
        !signed && { at: 'setup-commits', what: 'Save your name and email' },
      ].filter((m) => !!m)
    : [];
  const goToStep = (id: string) => {
    const step = byId(id);
    step?.scrollIntoView({ block: 'start' });
    step?.querySelector<HTMLElement>('input, button:not(:disabled)')?.focus({ preventScroll: true });
  };
  const choose = () =>
    set({
      dialog: {
        kind: 'project',
        added: (project) => {
          goTo('queue');
          set({ fresh: { project } });
          // Once the dialog is gone, which gives the focus back when it closes.
          const toBar = () => setTimeout(() => byId('bar')?.focus({ preventScroll: true }), 250);
          if (first) set({ dialog: { kind: 'settings', at: 'Guide', closed: toBar } });
          else toBar();
        },
      },
    });

  return (
    <>
      {/* What gets the focus must not end up behind the bar at the bottom. */}
      <Column className="max-w-reading [&_:is(a,button,input)]:scroll-mb-32">
        <Title>Set up Cabana</Title>
        <p className="mt-1 text-muted-foreground">
          {first ? 'Connect an agent and save your name and email to choose a repository.' : 'What Cabana uses on this computer.'}
        </p>
        {error && (
          <p role="alert" className="mt-4 text-sm text-bad wrap-anywhere">
            {error}{' '}
            <button type="button" className="underline" onClick={load}>
              Try again
            </button>
          </p>
        )}
        {!now && !error && (
          <p role="status" className="mt-9 text-muted-foreground">
            Checking this computer
          </p>
        )}
        {now && (
          <>
            <Part title="Required" hint="Do these first.">
              <Group id="setup-agent" title="Agent" hint="You need one, with your own subscription.">
                {Object.entries(now.agents).map(([id, status]) => {
                  const name = state.agents[id] ?? id;
                  const start = () => void send(`agent/${id}`);
                  return (
                    <Item
                      key={id}
                      logo={<AgentLogo agent={id} />}
                      name={name}
                      {...row(id)}
                      action={
                        status !== 'ready' ? (
                          button(status === 'missing' ? 'Install' : 'Log in', name, start)
                        ) : now.agent === id ? (
                          <Done>In use</Done>
                        ) : first ? (
                          button('Use', name, start)
                        ) : (
                          <Done>Logged in</Done>
                        )
                      }
                    >
                      {now.agent === id && now.unknown_models.length > 0 && (
                        <p className="text-sm text-need wrap-anywhere">
                          Not in your plan: {now.unknown_models.join(', ')}.{' '}
                          <button type="button" className="underline" onClick={() => set({ dialog: { kind: 'settings' } })}>
                            Choose other models
                          </button>
                        </p>
                      )}
                    </Item>
                  );
                })}
              </Group>

              <Group
                id="setup-commits"
                title="Your name and email"
                hint={signed || now.github ? 'Git puts them on your commits.' : 'Git puts them on your commits. Connect GitHub below and Cabana suggests them.'}
              >
                {signed ? (
                  <Item logo={<Icon name="edit" />} name={now.git.name} hint={now.git.email} action={<Done>Saved</Done>} />
                ) : (
                  <IdentityForm from={now} onSaved={load} />
                )}
              </Group>
            </Part>

            <Part title="Recommended" hint="Cabana works without these, but better with them.">
              <Group id="setup-orchestrator" title="Orchestrator" hint="The app that runs your agents." warn={!off}>
                <OrchestratorItem off={off} onOpen={() => void send('orchestrator')} onChange={turnOff} />
              </Group>

              <Group id="setup-repositories" title="Repositories" hint="Where your projects are. Connect one or both.">
                <Item
                  logo={<Icon name="github" />}
                  name="GitHub"
                  {...row('github')}
                  action={now.github ? <Done>Connected</Done> : button('Connect', 'GitHub', () => void send('github'))}
                />
                <Item
                  logo={<Icon name="gitlab" />}
                  name="GitLab"
                  {...row('gitlab')}
                  action={
                    gitlab ? (
                      <Button variant="ghost" aria-label="Cancel: GitLab" onClick={() => setGitlab(false)}>
                        Cancel
                      </Button>
                    ) : now.gitlab.length ? (
                      <span className="flex flex-wrap items-center gap-2">
                        <Done>{now.gitlab.join(', ')}</Done>
                        {button('Add server', 'GitLab', () => setGitlab(true))}
                      </span>
                    ) : (
                      button('Connect', 'GitLab', () => setGitlab(true))
                    )
                  }
                >
                  {gitlab && !now.jobs.gitlab?.running && (
                    <GitLabForm another={now.gitlab.length > 0} onSend={(data) => void send('gitlab', data)} />
                  )}
                </Item>
              </Group>

              <Group id="setup-notifications" title="Notifications" hint="They tell you when an agent needs an answer.">
                <Item
                  logo={<Icon name="bell" />}
                  name="Notifications from Cabana"
                  action={
                    now.notifications === 'on' ? (
                      <Done>Allowed</Done>
                    ) : (
                      button(now.notifications === 'ask' ? 'Allow' : 'Open System Settings', 'Notifications', () => void send('notifications'))
                    )
                  }
                />
              </Group>

              <Group id="setup-app" title="App" hint="Install Cabana to open it from the Dock, without browser tabs around it.">
                <AppItem inDock={now.dock_app} />
              </Group>
            </Part>

            <Part title="Optional" hint="You can add this at any time with /setup.">
              <div className={CARD}>
                <CloudItem
                  connected={now.cloud}
                  hint="With /cloud, a task keeps going while this computer is off. For projects on github.com and gitlab.com."
                  onChange={(cloud) => setNow((all) => all && { ...all, cloud })}
                />
              </div>
            </Part>
          </>
        )}
      </Column>
      {now && (
        <div className="sticky bottom-0 z-5 mt-auto border-t bg-background">
          <div className="mx-auto flex w-full max-w-reading flex-wrap items-center gap-x-5 gap-y-2 px-6 py-3 max-sm:px-3">
            <Button disabled={missing.length > 0} onClick={choose}>
              {first ? 'Choose a repository' : 'Add another repository'}
            </Button>
            {missing.length > 0 && (
              <ul aria-label="Still to do" className="flex flex-1 flex-col gap-1 max-sm:order-first max-sm:basis-full">
                {missing.map(({ at, what }) => (
                  <li key={at} className="flex items-center gap-2">
                    <Icon name="idle" tone="mute" />
                    <Button variant="quiet" className="text-foreground" onClick={() => goToStep(at)}>
                      {what}
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </>
  );
}
