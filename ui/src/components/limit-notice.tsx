import type { Lead, ServerState } from '@/api';
import { Icon } from '@/components/icons';
import { Button } from '@/components/ui/button';
import { age } from '@/format';
import { cn } from '@/lib/utils';
import { planModel } from '@/models';
import { dismissLimit, useUi } from '@/state';

/** What is known about the plan of the agent that a task would start on. */
const limitOn = (state: ServerState, lead: Lead) =>
  state.limits.find((x) => x.agent === lead.agent && x.model === planModel(lead.model));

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
        {state.agents[limit.agent] ?? limit.agent}’s plan had no usage left for {limit.model}{' '}
        {ago === 'now' ? 'just now' : `${ago} ago`}. You can still start the task, or pick another model.
      </p>
      <Button variant="quiet" disabled={busy.has('limit')} onClick={() => void dismissLimit(limit)}>
        Dismiss
      </Button>
    </div>
  );
}
