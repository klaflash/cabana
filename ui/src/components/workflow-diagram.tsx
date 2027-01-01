import type { PlannedStep } from '@/api';
import { Icon, Mark } from '@/components/icons';
import { Badge } from '@/components/ui/badge';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { cn } from '@/lib/utils';

const MARK = 'rounded-md border px-1.5 text-xs/4.5 text-muted-foreground';

/** A mark that shows more under the pointer or on focus. */
const Detail = ({ name, says }: { name: string; says: string }) => (
  <Tooltip>
    <TooltipTrigger delay={150} aria-label={`${name}: ${says}`} className={cn(MARK, 'hover:bg-accent hover:text-foreground')}>
      {name}
    </TooltipTrigger>
    <TooltipContent className="font-mono">{says}</TooltipContent>
  </Tooltip>
);

/** From the side of one step back up to that of an earlier one, or of the same one. */
const Back = ({ from, to }: { from: number; to: number }) => (
  <li
    role="presentation"
    aria-hidden="true"
    style={{ gridRow: `${to + 1} / ${from + 2}` }}
    // Below the last box is room for the arrow to the next one.
    className="relative col-start-3 mt-3.5 mb-8.5 ml-2 w-3.5 rounded-r-lg border border-l-0 border-muted-foreground"
  >
    <svg viewBox="0 0 6 8" className="absolute -top-1 -left-0.5 h-2 w-1.5 fill-none stroke-muted-foreground">
      <path d="M5 .5 1.5 4 5 7.5" />
    </svg>
  </li>
);

/** What happens in a workflow, from top to bottom. What cabana adds itself is muted, and
    where you get a card is orange. An arrow on the right leads back to what can repeat. */
export const WorkflowDiagram = ({ label, steps }: { label: string; steps: PlannedStep[] }) => (
  <ol
    aria-label={`Steps of ${label}`}
    className="grid grid-cols-[1.5rem_minmax(0,18rem)_1.5rem] justify-center rounded-xl border bg-background px-4 py-5 max-sm:px-1"
  >
    {steps.map((s, n) => (
      <li key={`${s.added} ${s.name}`} style={{ gridRow: n + 1 }} className="col-start-2 grid justify-items-center">
        <div
          className={cn(
            'w-full rounded-lg border px-3 py-2',
            s.added && !s.ask ? 'text-muted-foreground' : 'border-input bg-card',
            s.optional && 'border-dashed',
            s.ask && 'border-need',
            s.parts && 'shadow-[4px_4px_0_-1px_var(--card),4px_4px_0_0_var(--input)]',
          )}
        >
          <span className="block text-sm/5 font-medium wrap-anywhere">{s.name}</span>
          <span className="block text-xs text-pretty wrap-anywhere text-muted-foreground">
            {s.who}
            {s.note && ` · ${s.note}`}
          </span>
          {s.loop && (
            <span className="block text-xs text-pretty wrap-anywhere text-muted-foreground">
              {s.loop.to === n ? 'Repeats' : `Back to ${steps[s.loop.to].name}`} {s.loop.says}
            </span>
          )}
          {(s.ask || s.optional || s.parts || s.check || s.skill) && (
            <span className="mt-1.5 flex flex-wrap items-center gap-1">
              {s.ask && <Badge className="text-need"><Mark name="eye" />Needs you</Badge>}
              {s.optional && <span className={MARK}>Can be skipped</span>}
              {s.parts && <span className={MARK}>In parts</span>}
              {s.skill && <Detail name="Skill" says={s.skill} />}
              {s.check && <Detail name="Check" says={s.check} />}
            </span>
          )}
        </div>
        {n < steps.length - 1 && <Icon name="down" tone="mute" className="my-0.5 size-4" />}
      </li>
    ))}
    {steps.map((s, n) => s.loop && <Back key={n} from={n} to={s.loop.to} />)}
  </ol>
);
