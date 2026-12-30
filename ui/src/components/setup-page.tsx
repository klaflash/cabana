import { type FormEvent, type ReactNode, useCallback, useEffect, useRef, useState } from 'react';
import { get, post, type ServerState, type SetupJob, type SetupState } from '@/api';
import { Icon, type IconName } from '@/components/icons';
import { AgentLogo } from '@/components/model-name';
import { Column, External, Title } from '@/components/text';
import { Button, buttonVariants } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { byId, goTo, set } from '@/state';

const POLL = 1000;
type Jobs = SetupState['jobs'];

const Group = ({ title, hint, children }: { title: string; hint: string; children: ReactNode }) => (
  <section aria-label={title} className="mt-9">
    <h2 className="text-lead font-semibold">{title}</h2>
    <p className="mb-3 text-sm text-muted-foreground">{hint}</p>
    <div className="divide-y divide-card-border rounded-4xl border border-card-border bg-card">{children}</div>
  </section>
);

const Done = ({ children }: { children: string }) => (
  <span className="flex items-center gap-1.5 text-sm whitespace-nowrap text-muted-foreground">
    <Icon name="check" tone="ok" className="size-4" />
    {children}
  </span>
);

/** One thing to set up. Below it, what its install or login needs from you. */
function Item({
  logo,
  name,
  job,
  onCancel,
  action,
  children,
}: {
  logo: ReactNode;
  name: string;
  job?: SetupJob;
  onCancel?: () => void;
  action: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div role="group" aria-label={name} className="px-4 py-3">
      <div className="flex min-h-9.5 flex-wrap items-center gap-x-3 gap-y-2">
        <span className="grid w-5 shrink-0 place-items-center">{logo}</span>
        <span className="flex-1 font-label whitespace-nowrap">{name}</span>
        {job?.running ? <Button variant="ghost" onClick={onCancel}>Cancel</Button> : action}
      </div>
      {job?.running && (
        <div role="status" className="mt-1 ml-8 flex flex-wrap items-center gap-x-3 gap-y-2 text-sm">
          <Icon name="work" tone="work" />
          <span>{job.doing}</span>
          {job.code && <code className="rounded-sm border px-2 font-mono text-base select-all">{job.code}</code>}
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
  <label className="block min-w-50 flex-1 text-sm">
    <span className="mb-1 block text-muted-foreground">{label}</span>
    {children}
  </label>
);

/** gitlab.com logs in through the browser. Any other server needs a token. */
function GitLabForm({ onSend }: { onSend: (data: { host: string; token: string }) => void }) {
  const [host, setHost] = useState('gitlab.com');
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

/** The key goes to the macOS Keychain and never comes back to this page. */
export function CloudItem({ connected, onChange }: { connected: boolean; onChange: (connected: boolean) => void }) {
  const [open, setOpen] = useState(false);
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
  return (
    <Item
      logo={<Icon name="cursor" />}
      name="Cloud agents"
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
            <Done>Key added</Done>
            <Button variant="outline" aria-label="Replace: Cloud agents" onClick={() => setOpen(true)}>
              Replace
            </Button>
            <Button variant="outline" aria-label="Remove: Cloud agents" disabled={busy} onClick={() => void send('cloud/remove')}>
              Remove
            </Button>
          </span>
        ) : (
          <Button variant="outline" aria-label="Connect: Cloud agents" onClick={() => setOpen(true)}>
            Connect
          </Button>
        )
      }
    >
      <>
        {open && (
          <form
            className="mb-3 flex flex-wrap items-end gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              void send('cloud', { key });
            }}
          >
            <Field label="API key">
              <Input type="password" value={key} onChange={(e) => setKey(e.currentTarget.value)} autoFocus autoComplete="off" />
            </Field>
            <Button type="submit" variant="outline" disabled={busy || !key.trim()}>
              {busy ? 'Checking' : 'Connect'}
            </Button>
            <p className="w-full text-sm text-muted-foreground">
              <External className="underline underline-offset-3" href="https://grok.com/dashboard/api-keys">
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
        <p className="text-sm text-muted-foreground">
          Cursor also needs access to your code. In its dashboard, under{' '}
          <External className="underline underline-offset-3" href="https://grok.com/dashboard/integrations">
            Integrations
          </External>
          , log in to GitHub or GitLab and allow your repositories. After adding one on GitLab, choose Manage &gt; Sync Repos
          there. GitLab projects must be on gitlab.com.
        </p>
      </>
    </Item>
  );
}

/** What a new computer still needs. It is the first page until there is a project, and /setup opens it again. */
export function SetupPage({ state }: { state: ServerState }) {
  const [now, setNow] = useState<SetupState | null>(null);
  const [error, setError] = useState('');
  const [gitlab, setGitlab] = useState(false);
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
  const ready = !!now?.agent && signed;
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
    <Column className="max-w-reading">
      <Title>Set up Cabana</Title>
      <p className="mt-1 text-muted-foreground">
        {first ? 'Connect an agent, then choose a repository to work on.' : 'What Cabana uses on this computer.'}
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
          <Group title="Agent" hint="You need one, with your own subscription.">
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

          <Group title="Repositories" hint="Where your projects are. Connect one or both.">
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
                now.gitlab.length ? (
                  <Done>{now.gitlab.join(', ')}</Done>
                ) : (
                  !gitlab && button('Connect', 'GitLab', () => setGitlab(true))
                )
              }
            >
              {gitlab && !now.gitlab.length && !now.jobs.gitlab?.running && (
                <GitLabForm onSend={(data) => void send('gitlab', data)} />
              )}
            </Item>
          </Group>

          {!signed && (
            <Group title="Commits" hint="The name and email that Git puts on your work.">
              <IdentityForm from={now} onSaved={load} />
            </Group>
          )}

          <Group title="Cloud" hint="Optional. With /cloud, a task keeps going while this computer is off. For projects on github.com and gitlab.com.">
            <CloudItem connected={now.cloud} onChange={(cloud) => setNow((all) => all && { ...all, cloud })} />
          </Group>

          <Group title="Notifications" hint="Optional. They tell you when an agent needs an answer.">
            <Item
              logo={<Icon name={'bell' satisfies IconName} />}
              name="From Cabana"
              action={
                now.notifications === 'on' ? (
                  <Done>Allowed</Done>
                ) : (
                  button(now.notifications === 'ask' ? 'Allow' : 'Open System Settings', 'Notifications', () => void send('notifications'))
                )
              }
            />
          </Group>

          <Group title="Orchestrator" hint="The app that runs your agents. It sends usage data until you turn that off.">
            <Item
              logo={<Icon name="models" />}
              name="Updates and data sharing"
              action={button('Open app', 'Orchestrator', () => void send('orchestrator'))}
            >
              <p className="text-sm text-muted-foreground">In its settings, turn off:</p>
              <ul className="mt-1 list-disc pl-5 text-sm text-muted-foreground">
                <li>
                  <b className="font-medium text-foreground">Share usage analytics</b>, under General
                </li>
                <li>
                  <b className="font-medium text-foreground">Automatic updates</b>, under Updates. A new version can break Cabana.
                </li>
              </ul>
            </Item>
          </Group>

          <div className="mt-9 flex flex-wrap items-center gap-4">
            <Button disabled={!ready} onClick={choose}>
              {first ? 'Choose a repository' : 'Add another repository'}
            </Button>
            {!ready && (
              <span className="text-sm text-muted-foreground">
                {now.agent ? 'Save your name and email first.' : 'Connect an agent first.'}
              </span>
            )}
          </div>
        </>
      )}
    </Column>
  );
}
