import type { ReactNode } from 'react';
import type { Detail, Item, Task } from '@/api';
import { Sub } from '@/components/text';
import { Button } from '@/components/ui/button';
import { isOver } from '@/format';
import { cn } from '@/lib/utils';
import { draftOf, setDraft, task, useUi } from '@/state';

/** A text box whose draft is kept. Enter sends, Shift+Enter starts a new line, Esc leaves the box. */
export function DraftBox({
  id,
  label,
  placeholder,
  onEnter,
  small = false,
  className,
  children,
}: {
  id: number | string;
  label: string;
  placeholder: string;
  onEnter: (meta: boolean) => void;
  small?: boolean; // one line, and grows as you type
  className?: string;
  children?: ReactNode;
}) {
  return (
    <div
      className={cn(
        'border border-input bg-field focus-within:border-muted-foreground',
        small ? 'rounded-field' : 'rounded-2xl py-2.5 pr-2.5 pl-3.5',
        className,
      )}
    >
      <textarea
        id={`text${id}`}
        aria-label={label}
        placeholder={placeholder}
        value={useUi().drafts[id] ?? ''}
        onChange={(e) => setDraft(id, e.target.value)}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === 'Escape') e.currentTarget.blur();
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            onEnter(e.metaKey);
          }
        }}
        className={cn(
          'block w-full resize-none outline-none placeholder:text-muted-foreground',
          small ? 'field-sizing-content max-h-60 px-5.25 py-2.5 text-[16px]/6' : 'h-17.25',
        )}
      />
      {children}
    </div>
  );
}

export const Yours = ({ children }: { children: ReactNode }) => (
  <div className="my-2.5 ml-auto w-fit max-w-reading rounded-2xl bg-accent px-3.25 py-2 wrap-anywhere whitespace-pre-wrap">
    {children}
  </div>
);

/** Send the agent something new. Cards that wait for you have their own box, so then this hides. */
export function MessageBox({ t, d, items }: { t: Task; d: Detail; items: Item[] }) {
  const { busy } = useUi();
  const key = `T${t.id}`;
  const answering = items.some((i) => ['decision', 'push', 'finished'].includes(i.kind) || i.reply);
  return (
    <>
      {d.unsent.map((x, n) => (
        <Yours key={n}>{x}</Yours>
      ))}
      {d.unsent.length > 0 && t.status !== 'undelivered' && (
        <Sub className="-mt-1 mb-3 text-right">Sends when the agent is free</Sub>
      )}
      {d.chat && !isOver(t) && !answering && (
        <DraftBox
          id={key}
          label="Message the agent"
          placeholder="Message the agent"
          onEnter={() => task.message(t.id)}
          className="mb-5.5"
        >
          <div className="mt-1.5 flex justify-end">
            <Button disabled={!draftOf(key) || busy.has(key)} onClick={() => task.message(t.id)}>
              Send
            </Button>
          </div>
        </DraftBox>
      )}
    </>
  );
}
