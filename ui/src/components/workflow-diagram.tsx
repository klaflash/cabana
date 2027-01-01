import type { PlannedStep, Workflow } from '@/api';
import { Icon, type IconName, Mark } from '@/components/icons';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { cn } from '@/lib/utils';

const MARK = 'rounded-md border px-1.5 text-xs/4.5 text-muted-foreground';

const Detail = ({ name, says }: { name: string; says: string }) => (
  <Tooltip>
    <TooltipTrigger delay={150} aria-label={`${name}: ${says}`} className={cn(MARK, 'underline underline-offset-2 hover:text-foreground')}>
      {name}
    </TooltipTrigger>
    <TooltipContent className="font-mono">{says}</TooltipContent>
  </Tooltip>
);

function stepIcon(s: PlannedStep): IconName {
  if (s.added) return 'flask';
  if (s.parts) return 'layers';
  if (s.who === 'Planner') return 'plan';
  if (s.who === 'Builder') return 'code';
  if (s.who === 'Reviewer' || s.who === 'Verifier') return 'search';
  if (s.check) return 'flask';
  if (s.name.startsWith('Fix')) return 'wrench';
  return 'edit';
}

/** Keep the short labels in the preview separate from the step names used to track a task. */
function describe({ name, steps }: Workflow, n: number, push: boolean) {
  const s = steps[n];
  if (push) {
    return s.ask
      ? { title: 'Approve the push', detail: s.note }
      : { title: 'Auto push and merge', detail: 'Routine changes only' };
  }
  if (s.name === 'Build' && s.who === 'Builder' && !s.check && !s.skill && !s.optional && !s.ask) {
    if (s.parts && name === 'epic') return { title: 'Build in parallel', detail: 'One builder per part' };
    // These workflows have a Build step but the lead does the work itself.
    if (n === 0 && !s.parts && ['quick', 'simple', 'verified'].includes(name)) return { title: s.name, detail: 'Lead' };
  }
  if (name === 'verified' && s.name === 'Fix what failed' && s.loop && steps[s.loop.to].name === 'Verify') {
    return { title: 'Fix and recheck once', detail: 'Only if verification fails' };
  }
  const title = ['epic', 'complex'].includes(name) && s.name === 'Fix review findings' ? 'Fix any findings' : s.name;
  const details = [s.who, s.note];
  if (s.parts && (!s.loop || s.check)) details.push('In parts');
  if (s.loop) {
    const back = s.loop.to === n ? 'Repeats' : `Back to ${steps[s.loop.to].name}`;
    details.push(`${back} ${s.loop.says}`);
  }
  return { title, detail: details.filter(Boolean).join(' · ') };
}

export const WorkflowDiagram = ({ workflow }: { workflow: Workflow }) => (
  <ol aria-label={`Steps of ${workflow.label}`} className="grid justify-items-center rounded-xl border bg-background px-3 py-6 max-sm:py-3">
    {workflow.steps.map((s, n) => {
      // The last step is the push decision. Earlier questions still need you with automerge on.
      const push = s.added && n === workflow.steps.length - 1;
      const automatic = push && !s.ask;
      const repeat = s.parts || s.loop;
      const { title, detail } = describe(workflow, n, push);
      return (
        <li key={`${s.added} ${s.name}`} className="grid w-full max-w-80 min-w-0 justify-items-center">
          {n > 0 && <Icon name="upward" tone="mute" className="rotate-180 max-sm:size-4" />}
          <div
            className={cn(
              'flex min-h-13.5 w-full min-w-0 items-center gap-3 rounded-lg border bg-accent px-3.5 py-2.5 max-sm:min-h-12 max-sm:py-1.5',
              s.optional && 'border-dashed',
              s.ask && 'border-need/70 bg-need/7',
              automatic && 'border-ok/65 bg-ok/7',
            )}
          >
            {s.loop && !s.parts ? (
              <Mark name="retry" className={cn('size-5', s.ask ? 'text-need' : 'text-work')} />
            ) : (
              <Icon
                name={automatic ? 'merge' : push ? 'completed' : stepIcon(s)}
                className={cn('text-foreground/80', repeat && 'text-work', s.ask && 'text-need', automatic && 'text-ok')}
              />
            )}
            <div className="min-w-0 flex-1 wrap-anywhere">
              <div className="text-sm/5 font-medium">{title}</div>
              {detail && (
                <div className={cn('text-2xs/4.5 text-pretty text-muted-foreground', repeat && !s.ask && 'text-work', automatic && 'text-ok')}>
                  {detail}
                </div>
              )}
              {(s.optional || s.skill || s.check) && (
                <div className="mt-1.5 flex flex-wrap gap-1">
                  {s.optional && <span className={MARK}>Can be skipped</span>}
                  {s.skill && <Detail name="Skill" says={s.skill} />}
                  {s.check && <Detail name="Check" says={s.check} />}
                </div>
              )}
            </div>
            {s.ask && !push && (
              <span className="flex items-center gap-1 text-2xs font-medium text-need">
                <Mark name="eye" />Needs you
              </span>
            )}
          </div>
        </li>
      );
    })}
  </ol>
);
