import type { Proof as Checked, ProofItem } from '@/api';
import { CodeBlock } from '@/components/copy-code';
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

function Item({ item: i }: { item: ProofItem }) {
  const [tone, says] = SAYS[i.result];
  return (
    <li>
      <Collapsible defaultOpen={i.result !== 'pass'}>
        <CollapsibleTrigger className="group flex w-full items-start gap-2 rounded-lg py-1.5 text-left text-sm/5">
          <Icon name={tone} tone={tone} className="mt-0.5" />
          <span className="min-w-0 flex-1 wrap-anywhere">
            {i.asked} <span className="text-muted-foreground">{source(i.from)}, {says}</span>
          </span>
          <Chevron />
        </CollapsibleTrigger>
        <CollapsibleContent className="pb-2 pl-6">
          {i.evidence && <CodeBlock text={i.evidence} label="Copy output" className="text-muted-foreground" />}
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
}

/** What a second agent found when it tested each thing you asked for. What passed is folded into the count. */
export function Proof({ proof: { problem, items, checked } }: { proof: Checked }) {
  const passed = items.filter((i) => i.result === 'pass');
  const rest = items.filter((i) => i.result !== 'pass');
  const all = !problem && !rest.length;
  const count = (
    <>
      <Icon name={all ? 'ok' : 'bad'} tone={all ? 'ok' : 'bad'} className="mt-0.5" />
      <span className="min-w-0 wrap-anywhere">{problem ?? `${passed.length} of ${items.length} confirmed`}</span>
    </>
  );
  return (
    <div className="mt-8">
      <Sub className="mb-1.5 text-sm/5 font-label">Tested against your request</Sub>
      {checked && <p className="mb-1.5 max-w-reading text-sm/5">Checked at {checked}, before the last changes</p>}
      {passed.length ? (
        <Collapsible className="max-w-reading">
          <CollapsibleTrigger className="group flex items-start gap-2 rounded-lg text-left text-sm/5">
            {count}
            <Chevron />
          </CollapsibleTrigger>
          <CollapsibleContent className="pt-1.5 pl-6">
            <ul>{passed.map((i) => <Item key={i.n} item={i} />)}</ul>
          </CollapsibleContent>
        </Collapsible>
      ) : (
        <p className="flex items-start gap-2 text-sm/5">{count}</p>
      )}
      {rest.length > 0 && (
        <ul className="mt-1.5 max-w-reading">{rest.map((i) => <Item key={i.n} item={i} />)}</ul>
      )}
    </div>
  );
}
