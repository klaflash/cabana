import { Combobox as Picker } from '@base-ui/react/combobox';
import { useState } from 'react';
import type { Asking, Settings, Workflow } from '@/api';
import { Icon } from '@/components/icons';
import { Row, Segments, type Values } from '@/components/settings-dialog';
import { Button, buttonVariants } from '@/components/ui/button';
import { Combobox, ComboboxContent, ComboboxItem } from '@/components/ui/combobox';
import { cn } from '@/lib/utils';

type Saved = Settings['automerge'];
type Pick = (project: string | null, value: Asking | null) => void;
const VALUES: Record<string, Asking> = { ask: false, earned: 'earned', merge: true };
const ASKS: Values = [['ask', 'Ask me'], ['earned', 'When earned'], ['merge', 'Automerge']];
const LIST = new Intl.ListFormat('en-US');
const keyOf = (value: Asking) => (value === 'earned' ? 'earned' : value ? 'merge' : 'ask');
const FEW = 5; // projects with their counts
const MARKS = 20; // parts of the bar that can still be told apart
const NAMED = 2; // projects by name under a workflow

/** Whether routine pushes merge without asking, in all projects and in those that differ. */
export function RoutinePushes({ saved, pick }: { saved: Saved; pick: Pick }) {
  const own = Object.entries(saved.projects).filter((p): p is [string, Asking] => p[1] !== null);
  const rest = Object.keys(saved.projects).filter((name) => saved.projects[name] === null);
  const how = keyOf(saved.all);
  return (
    <>
      <Row label="Routine pushes" hint="In all projects">
        <Segments label="Routine pushes" value={how} of={ASKS} onPick={(v) => pick(null, VALUES[v])} />
      </Row>
      <p className="text-sm/5 text-muted-foreground">
        {how === 'ask' && 'You approve every push.'}
        {how === 'merge' && 'Routine work merges once its checks pass, in every workflow.'}
        {how === 'earned' &&
          `A workflow asks you until you approve ${saved.after} of its pushes in a row in a project. Then routine work merges there once its checks pass. Sending one back or reverting one starts the count again.`}
        {how !== 'ask' && ` You are still asked about ${LIST.format([...saved.asks, 'a message the agent has not read'])}.`}
        {how !== 'ask' && saved.own && ' Your own rules can change that.'}
      </p>
      {saved.problem && <p role="status" className="text-sm/5 text-pretty wrap-anywhere text-bad">{saved.problem}</p>}
      {own.map(([name, value]) => (
        <Row key={name} label={name}>
          <div className="flex items-center gap-2">
            <div className="min-w-0 flex-1">
              <Segments label={`Routine pushes in ${name}`} value={keyOf(value)} of={ASKS} onPick={(v) => pick(name, VALUES[v])} />
            </div>
            <button
              type="button"
              aria-label={`Same as all projects: ${name}`}
              title="Same as all projects"
              onClick={() => pick(name, null)}
              className="grid size-8 shrink-0 place-items-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <Icon name="clear" className="size-4" />
            </button>
          </div>
        </Row>
      ))}
      {rest.length > 0 && (
        <Combobox items={rest} value={null} onValueChange={(name: string | null) => name && pick(name, saved.all === false ? 'earned' : false)} autoHighlight>
          <Picker.Trigger aria-label="Different in one project" className={cn(buttonVariants({ variant: 'quiet' }), 'justify-self-start')}>+ Different in one project</Picker.Trigger>
          <ComboboxContent className="settings-menu" label="Search projects" empty="No matching projects">
            {(name: string) => <ComboboxItem key={name} value={name}>{name}</ComboboxItem>}
          </ComboboxContent>
        </Combobox>
      )}
    </>
  );
}

/** The projects a workflow is for, the ones closest to automerge first. */
function standing(saved: Saved, w: Workflow) {
  return Object.keys(saved.projects)
    .filter((name) => !w.projects.length || w.projects.includes(name))
    .map((name) => {
      const how = saved.projects[name] ?? saved.all;
      const count = Math.min(saved.counts[w.name]?.[name] ?? 0, saved.after);
      return { name, how, count, earned: how === 'earned' && count >= saved.after };
    })
    .sort((a, b) => b.count - a.count);
}

/** Under a workflow's name: where it has earned automerge. Only how many, if that would be a long list. */
export function Earned({ saved, workflow }: { saved: Saved; workflow: Workflow }) {
  const names = standing(saved, workflow).filter((p) => p.earned).map((p) => p.name);
  if (!names.length) return null;
  return (
    <span className="mt-0.5 block text-xs wrap-anywhere text-ok">
      Automerges in {names.length > NAMED ? `${names.length} projects` : LIST.format(names)}
    </span>
  );
}

/** How close a workflow is to automerge in each project. */
export function Counts({ saved, workflow }: { saved: Saved; workflow: Workflow }) {
  const [whole, setWhole] = useState(false);
  const all = standing(saved, workflow);
  if (!all.length) return null;
  const { after } = saved;
  return (
    <section aria-label={`Approvals of ${workflow.label}`} className="mt-3 rounded-xl border bg-background px-4 py-3.5">
      <h4 className="mb-2.5 text-sm/5 font-medium">Approved in a row</h4>
      <ul className="grid gap-2.5">
        {(whole ? all : all.slice(0, FEW)).map(({ name, how, count, earned }) => {
          const merges = earned || how === true;
          return (
            <li key={name} className="grid grid-cols-[6rem_1fr_8.5rem] items-center gap-3.5 text-sm/5 max-sm:grid-cols-[1fr_auto]">
              <span className={cn('wrap-anywhere', how === false && 'text-muted-foreground')}>{name}</span>
              <span aria-hidden className={cn('flex max-sm:order-last max-sm:col-span-2', after <= MARKS && 'gap-0.75')}>
                {Array.from({ length: after <= MARKS ? after : MARKS }, (_, n) => (
                  <span
                    key={n}
                    className={cn('h-1.5 flex-1 rounded-xs', n * Math.max(1, after / MARKS) >= count ? 'bg-border' : merges ? 'bg-ok' : 'bg-muted-foreground')}
                  />
                ))}
              </span>
              <span className={cn('text-right tabular-nums', merges ? 'text-ok' : 'text-muted-foreground')}>
                {merges ? 'Automerges' : `${count} of ${after}`}
                {how === false && ' · asks you'}
              </span>
            </li>
          );
        })}
      </ul>
      {all.length > FEW && (
        <Button variant="quiet" className="mt-3" aria-expanded={whole} onClick={() => setWhole(!whole)}>
          {whole ? 'Show fewer' : `Show ${all.length - FEW} more`}
        </Button>
      )}
    </section>
  );
}
