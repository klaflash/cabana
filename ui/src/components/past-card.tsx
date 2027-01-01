import { useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import type { Answered } from '@/api';
import { Chevron } from '@/components/icons';
import { boxOf, Queued, Yours } from '@/components/message-box';
import { ModelName } from '@/components/model-name';
import { Options } from '@/components/options';
import { Pager } from '@/components/pager';
import { CardPoints } from '@/components/points';
import { PushFacts } from '@/components/push-facts';
import { External, Md, Sub, Tag } from '@/components/text';
import { Button, buttonVariants } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Larger, Visual } from '@/components/visual';
import { age, filesIn } from '@/format';
import { act, type Asked, partOf, useUi } from '@/state';

const pickedOf = (i: Asked<Answered>) => i.options.find((o) => o.key === i.picked);
const prOf = (i: Answered) => i.push && /^Approved\. (https:\S+)$/.exec(i.answer)?.[1];
const approvedOf = (i: Answered) => (i.push?.automatic ? 'Approved automatically' : 'Approved');
/** What you typed: below the option you picked, or your whole answer. */
const typedOf = (i: Asked<Answered>) =>
  i.n ? (i.typed ?? '') : (pickedOf(i) ? i.answer.split('\n\n').slice(1).join('\n\n') : i.answer);
/** The same in one line, with the files by name. */
function lineIn(typed: string): string {
  const { text, files } = filesIn(typed);
  return [text, ...files.map((f) => f.name)].filter(Boolean).join(', ');
}
/** Your answer, in one line. */
const saidOf = (i: Asked<Answered>): string =>
  i.questions.length ? i.questions.map((_, at) => saidOf(partOf(i, at))).join(' · ')
  : prOf(i) ? approvedOf(i) : [pickedOf(i)?.label, lineIn(typedOf(i))].filter(Boolean).join(': ');

/** Changing the answer of a card: the options can be picked again, with keys as on an open card. `q` is
    the question you see, and the card itself if it asks only one. */
function useChange(i: Answered, q: Asked<Answered>) {
  const asked = i.questions.length ? i.questions : [i];
  const at = (q.n ?? 1) - 1;
  const [keys, setKeys] = useState<(string | null)[]>();
  const key = keys?.[at];
  const setKey = (to: string) => setKeys(keys?.map((k, n) => (n === at ? to : k)));
  const body = useRef<HTMLDivElement>(null);
  const find = (selector: string) => body.current?.querySelector<HTMLElement>(selector);
  const on = keys !== undefined && i.can_change;
  const changed = asked.map((x, n) => (keys?.[n] && keys[n] !== x.picked ? keys[n] : null));
  const other = changed.some(Boolean);
  const label = q.n ? 'Change answers' : `Change to ${i.options.find((o) => o.key === key)?.label}`;

  async function confirm() {
    if (other && (await act.change(i.id, q.n ? { options: changed } : { option: changed[0]! }))) setKeys(undefined);
  }
  return {
    body,
    on,
    label: keys?.some(Boolean) ? label : 'Change',
    other,
    confirm,
    pick: on ? { key: key ?? null, on: setKey } : undefined,
    start() {
      flushSync(() => setKeys(asked.map((x) => x.picked)));
      find('[role=radio][aria-checked=true], [role=radio]')?.focus();
    },
    keep() {
      flushSync(() => setKeys(undefined));
      find('[data-change]')?.focus();
    },
    onKeyDown(e: React.KeyboardEvent) {
      const el = e.target as HTMLElement;
      if (!on || e.nativeEvent.isComposing || e.ctrlKey || e.altKey || el.tagName === 'TEXTAREA') return;
      const focused = el.dataset.option;
      const letter = !e.metaKey && q.options.some((o) => o.key === e.key) ? e.key : e.key === ' ' ? focused : undefined;
      if (letter) {
        setKey(letter);
        find(`[data-option="${letter}"]`)?.focus();
      } else if (e.key === 'Enter' && focused && focused !== key) {
        flushSync(() => setKey(focused));
        find('[data-main]:not(:disabled)')?.focus();
      } else if (e.key === 'Enter' && (focused || e.metaKey)) {
        void confirm();
      } else return;
      // Or the card that is open above takes the key too.
      e.preventDefault();
      e.stopPropagation();
    },
  };
}

/** A card you answered. It opens to show the card as it was. You can still undo the answer, or change it. */
export function PastCard({ card: i, open = false }: { card: Answered; open?: boolean }) {
  const ui = useUi();
  const [at, setAt] = useState(0);
  const count = i.questions.length;
  const q = count ? partOf(i, at) : i;
  const change = useChange(i, q);
  const busy = ui.busy.has(i.id);
  const typed = typedOf(q);
  const pr = prOf(i);
  const approved = approvedOf(i);
  const merged = !!i.push?.local && /^Merged into \S+ as [0-9a-f]+\.$/.test(i.answer);
  // A card that waits for you takes the place of the message box, so an unsent question goes there.
  const box = boxOf(ui.server?.items.filter((x) => x.task === i.task) ?? []) ?? `T${i.task}`;
  return (
    <Collapsible defaultOpen={open} className="my-1.5 rounded-4xl border border-card-border bg-card">
      <CollapsibleTrigger className="group flex w-full items-start gap-2 rounded-4xl px-3 py-2.5 text-left hover:bg-accent">
        <span className="mt-0.75">
          <Chevron />
        </span>
        <span className="flex-1">
          <span className="block font-medium wrap-anywhere">{i.title}</span>
          <Sub className="truncate">{saidOf(i)}</Sub>
          {i.changed_in && <Sub>Changed in Q{i.changed_in}</Sub>}
          {i.changes && <Sub>Changes Q{i.changes}</Sub>}
        </span>
        <Sub className="tabular-nums">{age(i.answered_at)}</Sub>
      </CollapsibleTrigger>
      <CollapsibleContent data-past ref={change.body} onKeyDown={change.onKeyDown} className="px-6 pt-1.5 pb-6 max-md:px-4">
        {i.model && (
          <Sub className="mb-2 flex items-center gap-1.5">
            Q{i.id} <ModelName agent={i.agent} model={i.model} title="Model that wrote this" />
          </Sub>
        )}
        {count > 0 && <h3 className="pb-1 font-semibold text-balance wrap-anywhere">{q.title}</h3>}
        <Md html={q.brief} />
        {i.push && <PushFacts push={i.push} />}
        <CardPoints item={q} />
        {q.visual && (
          <div className="mt-8">
            <Visual key={q.visual} url={q.visual} title={q.title} />
            <Larger url={q.visual} className="mt-1 inline-block" />
          </div>
        )}
        <Options item={q} chosen={q.picked} pick={change.pick} />
        {q.thread.map((m, n) => {
          if (m.by === 'agent') return <Md key={n} html={m.html} className="my-4" />;
          if (!m.state) return <Yours key={n} text={m.text} />;
          return <Queued key={n} m={{ id: m.id, text: m.text, state: m.state }} task={i.task} box={box} atOnce />;
        })}
        {pr ? (
          <div className="mt-3 flex items-center gap-3">
            <Tag tone="ok">{approved}</Tag>
            {pr !== ui.server?.detail?.pr_url && (
              <External href={pr} className={buttonVariants({ variant: 'outline' })}>
                View PR
              </External>
            )}
          </div>
        ) : merged ? (
          <div className="mt-3 flex items-center gap-3">
            <Tag tone="ok">{approved}</Tag>
            <span className="text-sm">{i.answer}</span>
          </div>
        ) : (
          typed && <Yours text={typed} />
        )}
        {count > 0 && (
          <div className="mt-5">
            <Pager at={at} count={count} onTurn={setAt} />
          </div>
        )}
        {(i.can_undo || i.can_change) && (
          <div data-row className="mt-5 flex flex-wrap items-center gap-x-3.5 gap-y-2">
            {i.can_undo && (
              <Button variant="outline" disabled={busy} onClick={() => act.undo(i.id)}>
                Undo
              </Button>
            )}
            {change.on ? (
              <>
                <Button variant="quiet" className="ml-auto" disabled={busy} onClick={change.keep}>
                  Keep it
                </Button>
                <Button
                  data-main
                  className="max-sm:w-full max-sm:max-w-none max-sm:text-center"
                  disabled={busy || !change.other}
                  onClick={change.confirm}
                >
                  {change.label}
                </Button>
              </>
            ) : (
              i.can_change && (
                <Button data-change variant="outline" disabled={busy} onClick={change.start}>
                  Change decision
                </Button>
              )
            )}
          </div>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}

/** The newest answer you can still undo, where you see it without opening the decisions. */
export function LastAnswer({ card: i }: { card: Answered }) {
  const busy = useUi().busy.has(i.id);
  return (
    <div data-row className="mb-4 flex items-center gap-3 rounded-2xl border py-2.75 pr-3 pl-4">
      <div className="min-w-0 flex-1">
        <span className="block font-medium wrap-anywhere">{i.title}</span>
        <Sub className="line-clamp-2 wrap-anywhere">{saidOf(i)}</Sub>
      </div>
      <Button variant="outline" disabled={busy} onClick={() => act.undo(i.id)}>
        Undo
      </Button>
    </div>
  );
}
