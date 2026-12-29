import type { ServerState } from '@/api';
import { Card } from '@/components/card';
import { Sketch } from '@/components/sketch';
import { Column, Empty, Title } from '@/components/text';
import { isOver } from '@/format';
import { cn } from '@/lib/utils';
import { tabOf, tonesOf } from '@/sidebar';

export function Queue({ state }: { state: ServerState }) {
  if (!state.tasks.length) {
    return (
      <Empty>
        <Sketch scene="new" />
        <Title serif>No tasks yet…</Title>
        <p className="mx-auto mt-2 max-w-90 text-muted-foreground">
          Type @ in the bar at the top to pick a project, then describe the task. An agent starts on it. Its questions and finished work show up here.
        </p>
      </Empty>
    );
  }
  if (!state.items.length) {
    const working = state.tasks.filter((t) => !isOver(t) && tonesOf(t).has('work')).length;
    const backlog = state.tasks.filter((t) => tabOf(t) === 'backlog').length;
    return (
      <Empty>
        <Sketch scene={working > 1 ? 'team' : working ? 'working' : 'idle'} />
        <Title serif>Nothing needs you!</Title>
        {(working > 0 || backlog > 0) && (
          <p className={cn('my-3.75', working ? 'text-work' : 'text-muted-foreground')}>
            {working ? `${working} working` : `${backlog} in backlog`}
          </p>
        )}
      </Empty>
    );
  }
  return (
    <Column className={cn(state.tasks.some((t) => t.status === 'done') && 'pb-6 max-sm:pb-6')}>
      <div className="mb-5">
        <Title>Queue</Title>
      </div>
      {state.items.map((i) => (
        <Card key={i.id} item={i} />
      ))}
    </Column>
  );
}
