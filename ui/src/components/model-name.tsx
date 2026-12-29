import { Icon, type IconName } from '@/components/icons';
import { cn } from '@/lib/utils';
import { useUi } from '@/state';

const LOGOS: Record<string, IconName> = { cursor: 'cursor', 'claude-code': 'claude', codex: 'codex' };

/** Whose model it is, because agents offer some of the same ones. */
export function AgentLogo({ agent, className }: { agent: string; className?: string }) {
  const name = useUi().server?.agents[agent] ?? agent;
  const logo = LOGOS[agent];
  if (!logo) return <span className={className}>{name}</span>;
  return (
    <span role="img" aria-label={name} title={name} className={cn('inline-flex shrink-0', className)}>
      <Icon name={logo} className="size-3.5" />
    </span>
  );
}

/** No logo for chats from before cabana recorded the agent. */
export const ModelName = ({ agent, model, title }: { agent: string | null; model: string; title: string }) => (
  <span className="inline-flex items-center gap-1.5">
    {agent && <AgentLogo agent={agent} />}
    <span title={title}>{model}</span>
  </span>
);
