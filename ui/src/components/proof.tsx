import type { Proof as Checked, ProofItem } from '@/api';
import { Chevron, Icon, type IconName } from '@/components/icons';
import { Sub } from '@/components/text';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Larger, Visual } from '@/components/visual';
import type { Tone } from '@/format';

const SAYS: Record<ProofItem['result'], [Tone & IconName, string]> = {
  fail: ['bad', 'Failed'],
  untested: ['bad', 'Not tested'],
  yours: ['need', 'For you to check'],
  pass: ['ok', 'Passed'],
};

const source = (from: string) =>
  from.toLowerCase() === 'task' ? 'Task' : /^M\d+$/i.test(from) ? 'Your message' : from;

/** What a second agent found when it tested each thing you asked for. Only what passed starts folded. */
export function Proof({ proof: { problem, items } }: { proof: Checked }) {
  const passed = items.filter((i) => i.result === 'pass').length;
  const all = !problem && passed === items.length;
  return (
    <div className="mt-8">
      <Sub className="mb-1.5 text-sm/5 font-label">Tested against your request</Sub>
      <p className="flex items-start gap-2 text-sm/5">
        <Icon name={all ? 'ok' : 'bad'} tone={all ? 'ok' : 'bad'} className="mt-0.5" />
        {problem ?? `${passed} of ${items.length} confirmed`}
      </p>
      <ul className="mt-1.5 max-w-reading">
        {items.map((i) => {
          const [tone, says] = SAYS[i.result];
          return (
            <li key={i.n}>
              <Collapsible defaultOpen={i.result !== 'pass'}>
                <CollapsibleTrigger className="group flex w-full items-start gap-2 rounded-lg py-1.5 text-left text-sm/5">
                  <Icon name={tone} tone={tone} className="mt-0.5" />
                  <span className="min-w-0 flex-1 wrap-anywhere">
                    {i.asked} <span className="text-muted-foreground">{source(i.from)}, {says}</span>
                  </span>
                  <Chevron />
                </CollapsibleTrigger>
                <CollapsibleContent className="pb-2 pl-6">
                  <pre className="font-mono text-xs text-muted-foreground wrap-anywhere whitespace-pre-wrap">{i.evidence}</pre>
                  {i.screenshot && (
                    <div className="mt-2">
                      <Visual url={i.screenshot} title={`Screenshot: ${i.asked}`} />
                      <Larger url={i.screenshot} className="mt-1 inline-block" />
                    </div>
                  )}
                </CollapsibleContent>
              </Collapsible>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
