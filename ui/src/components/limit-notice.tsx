import type { Lead, ServerState } from '@/api';
import { Icon } from '@/components/icons';
import { age, timeOf } from '@/format';
import { cn } from '@/lib/utils';
import { planModel } from '@/models';
import { dismissLimit, useUi } from '@/state';

/** What is known about the plan of the agent that a task would start on. */
const limitOn = (state: ServerState, lead: Lead) =>
  state.limits.find((x) => x.agent === lead.agent && (!x.model || x.model === planModel(lead.model)));

/** Warns before a start that would probably stop at once. It never blocks the start. */
export function LimitNotice({ state, lead, className }: { state: ServerState; lead: Lead; className?: string }) {
  const { busy } = useUi();
  const limit = limitOn(state, lead);
  if (!limit) return null;
  const ago = age(limit.since);
  return (
    <div role="status" className={cn('flex items-start gap-2.5 text-sm/5', className)}>
      <Icon name="bad" tone="need" className="mt-0.5 size-4" />
      <p className="flex-1 wrap-anywhere">
        {state.agents[limit.agent] ?? limit.agent}’s plan had no usage left{limit.model && ` for ${limit.model}`}{' '}
        {ago === 'now' ? 'just now' : `${ago} ago`}.{' '}
        {limit.resets_at && `Its limit resets ${timeOf(limit.resets_at)}. `}You can still start the task.
      </p>
      <button
        type="button"
        aria-label="Dismiss"
        title="Dismiss"
        disabled={busy.has('limit')}
        onClick={() => void dismissLimit(limit)}
        className="-my-1 shrink-0 rounded-lg p-1.5 text-muted-foreground transition-colors ease-out hover:bg-field hover:text-foreground"
      >
        <Icon name="clear" className="size-4" />
      </button>
    </div>
  );
}
