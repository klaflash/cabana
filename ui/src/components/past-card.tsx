import type { Answered } from '@/api';
import { Chevron } from '@/components/icons';
import { Yours } from '@/components/message-box';
import { ModelName } from '@/components/model-name';
import { Options } from '@/components/options';
import { CardPoints } from '@/components/points';
import { PushFacts } from '@/components/push-facts';
import { External, Md, Sub, Tag } from '@/components/text';
import { buttonVariants } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Larger, Visual } from '@/components/visual';
import { age } from '@/format';

/** A card you answered. It opens to show the card as it was, with nothing to press. */
export function PastCard({ card: i, open = false }: { card: Answered; open?: boolean }) {
  const picked = i.options.find((o) => o.key === i.picked);
  const pr = i.push && /^Approved\. (https:\S+)$/.exec(i.answer)?.[1];
  const approved = i.push?.automatic ? 'Approved automatically' : 'Approved';
  const merged = !!i.push?.local && /^Merged into \S+ as [0-9a-f]+\.$/.test(i.answer);
  return (
    <Collapsible defaultOpen={open} className="my-1.5 rounded-4xl border border-card-border bg-card">
      <CollapsibleTrigger className="group flex w-full items-start gap-2 rounded-4xl px-3 py-2.5 text-left hover:bg-accent">
        <span className="mt-0.75">
          <Chevron />
        </span>
        <span className="flex-1">
          <span className="block font-medium wrap-anywhere">{i.title}</span>
          <Sub className="truncate">{pr ? approved : (picked?.label ?? i.answer)}</Sub>
        </span>
        <Sub className="tabular-nums">{age(i.answered_at)}</Sub>
      </CollapsibleTrigger>
      <CollapsibleContent className="px-6 pt-1.5 pb-6 max-md:px-4">
        {i.model && (
          <Sub className="mb-2 flex items-center gap-1.5">
            Q{i.id} <ModelName agent={i.agent} model={i.model} title="Model that wrote this" />
          </Sub>
        )}
        <Md html={i.brief} />
        {i.push && <PushFacts push={i.push} />}
        <CardPoints item={i} />
        {i.visual && (
          <div className="mt-8">
            <Visual url={i.visual} title={i.title} />
            <Larger url={i.visual} className="mt-1 inline-block" />
          </div>
        )}
        <Options item={i} chosen={i.picked} />
        {i.thread.map((m, n) =>
          m.by === 'you' ? <Yours key={n}>{m.text}</Yours> : <Md key={n} html={m.html} className="my-4" />,
        )}
        {pr ? (
          <div className="mt-3 flex items-center gap-3">
            <Tag tone="ok">{approved}</Tag>
            <External href={pr} className={buttonVariants({ variant: 'outline' })}>
              View PR
            </External>
          </div>
        ) : merged ? (
          <div className="mt-3 flex items-center gap-3">
            <Tag tone="ok">Approved</Tag>
            <span className="text-sm">{i.answer}</span>
          </div>
        ) : (
          !picked && <Yours>{i.answer}</Yours>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}
