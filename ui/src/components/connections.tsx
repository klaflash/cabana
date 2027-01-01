import { type ReactNode, useEffect, useState } from 'react';
import { get, type SetupState } from '@/api';
import { Icon } from '@/components/icons';
import { AgentLogo } from '@/components/model-name';
import { Done, Item } from '@/components/setup-page';
import { goTo, set, useUi } from '@/state';

const AGENT = { ready: 'Logged in', login: 'Not logged in', missing: 'Not installed' };

const Status = ({ logo, name, on, children }: { logo: ReactNode; name: string; on: boolean; children: string }) => (
  <Item logo={logo} name={name} action={on ? <Done>{children}</Done> : <span className="text-sm text-muted-foreground">{children}</span>} />
);

/** The logins of the tools on this computer. Cabana only reads them, so there is nothing to disconnect here. */
export function Connections() {
  const { server } = useUi();
  const [now, setNow] = useState<SetupState | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let gone = false;
    const load = () =>
      get<SetupState>('/api/setup').then(
        (next) => {
          if (gone) return;
          setNow(next);
          setError('');
        },
        (e: Error) => !gone && setError(e.message),
      );
    void load();
    addEventListener('focus', load); // you may have logged in or out meanwhile
    return () => {
      gone = true;
      removeEventListener('focus', load);
    };
  }, []);
  return (
    <>
      <p className="text-sm text-muted-foreground">
        The logins on this computer that Cabana uses. To add one, open the{' '}
        <button
          type="button"
          className="underline underline-offset-3"
          onClick={() => {
            set({ dialog: null });
            goTo('setup');
          }}
        >
          setup page
        </button>
        .
      </p>
      {error && <p role="alert" className="text-sm text-bad wrap-anywhere">{error}</p>}
      {!now && !error && <p role="status" className="text-sm text-muted-foreground">Checking this computer</p>}
      {now && (
        <div className="divide-y rounded-2xl border">
          {Object.entries(now.agents).map(([id, status]) => (
            <Status key={id} logo={<AgentLogo agent={id} />} name={server?.agents[id] ?? id} on={status === 'ready'}>
              {AGENT[status]}
            </Status>
          ))}
          <Status logo={<Icon name="github" />} name="GitHub" on={now.github}>
            {now.github ? 'Logged in' : 'Not logged in'}
          </Status>
          <Status logo={<Icon name="gitlab" />} name="GitLab" on={now.gitlab.length > 0}>
            {now.gitlab.join(', ') || 'Not logged in'}
          </Status>
        </div>
      )}
    </>
  );
}
