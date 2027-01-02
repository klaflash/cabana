import { type ReactNode, useEffect, useRef, useState } from 'react';
import type { Detail, Item, MessageState, Task, Unsent } from '@/api';
import { Attach, FileTags, NOT_IN_CLOUD, useFiles, Written } from '@/components/files';
import { SplitButton } from '@/components/split-button';
import { Button } from '@/components/ui/button';
import { isOver } from '@/format';
import { controlKey } from '@/lib/control-key';
import { useGrow } from '@/lib/use-grow';
import { cn } from '@/lib/utils';
import { byId, keyOf, sendNow, setDraft, shownOf, task, unsend, useUi, wrote } from '@/state';

/** A text box whose draft is kept. Enter sends, Shift+Enter starts a new line, Esc leaves the box. */
export function DraftBox({
  id,
  label,
  placeholder,
  onEnter,
  small = false,
  cloud,
  className,
  children,
}: {
  id: number | string;
  label: string;
  placeholder: string;
  onEnter: (meta: boolean) => void;
  small?: boolean; // one line, and grows as you type
  cloud: boolean; // its agent cannot read files on this computer
  className?: string;
  children?: ReactNode;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  const give = useFiles(id, box, cloud ? NOT_IN_CLOUD : undefined);
  const text = useUi().drafts[id] ?? '';
  useGrow(box, small, [text]);
  const attach = !cloud && <Attach of={id} onClick={() => void give.pick()} />;
  return (
    <div
      {...give.drop}
      className={cn(
        'border border-input bg-field focus-within:border-muted-foreground',
        small ? 'rounded-field' : 'rounded-2xl py-2.5 pr-2.5 pl-3.5',
        give.over && 'border-work',
        className,
      )}
    >
      <FileTags of={id} box={box} className={cn('flex flex-wrap gap-1.5', small ? 'px-3.5 pt-2.5' : 'pb-2')} />
      <div className={cn(small && 'flex items-end')}>
        <textarea
          ref={box}
          id={`text${id}`}
          aria-label={label}
          placeholder={placeholder}
          value={text}
          onChange={(e) => setDraft(id, e.target.value)}
          onPaste={give.onPaste}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing || controlKey(e, () => setDraft(id, ''))) return;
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
        {small && attach && <div className="shrink-0 p-1.5">{attach}</div>}
      </div>
      {!small && (
        <div className="mt-1.5 -ml-1.5 flex items-center justify-between">
          {attach || <span />}
          {children}
        </div>
      )}
    </div>
  );
}

export const Yours = ({ text, className }: { text: string; className?: string }) => (
  <div className={cn('my-2.5 ml-auto w-fit max-w-reading rounded-2xl bg-accent px-3.25 py-2 wrap-anywhere whitespace-pre-wrap', className)}>
    <Written text={text} />
  </div>
);

const STATES: Record<MessageState, string> = {
  queued: 'Sends when the agent is free',
  held: 'Waits for your next message',
  sending: 'Sending',
  failed: 'Not delivered, retrying',
};

/** A message of yours that the agent does not have yet. Unsend puts it in the box `box`. */
export function Queued({ m, task: of, box, atOnce }: { m: Unsent; task: number; box: number | string; atOnce: boolean }) {
  const off = useUi().busy.has(box);
  const does = (label: string, run: () => void) => (
    <Button variant="quiet" className="overflow-visible text-foreground underline" disabled={off} onClick={run}>
      {label}
    </Button>
  );
  return (
    <div className="my-2.5">
      <Yours className="mb-1" text={m.text} />
      <div className="flex flex-wrap items-center justify-end gap-x-3.5 gap-y-0.5 text-sm/5 text-muted-foreground">
        <span>{STATES[m.state]}</span>
        {m.state !== 'sending' && (
          <>
            {does('Unsend', () => void unsend(box, m, of))}
            {atOnce && does('Send immediately', () => void sendNow(box, m))}
          </>
        )}
      </div>
    </div>
  );
}

/** While the agent works: queue the message, or stop the agent and send it at once. */
function Queue({ id, off }: { id: number; off: boolean }) {
  const [at, setAt] = useState<'below'>();
  const box = () => byId(`textT${id}`);
  // At the end of the page, the menu below the button is out of sight.
  useEffect(() => {
    if (at) byId('message-actions')?.scrollIntoView({ block: 'nearest' });
  }, [at]);
  return (
    // Buttons leave the cursor in the text.
    <div onMouseDown={(e) => e.preventDefault()}>
      <SplitButton
        label="Queue"
        icon="enter"
        disabled={off}
        onClick={() => task.message(id)}
        menu={{
          id: 'message-actions',
          label: 'Message actions',
          text: 'Send immediately',
          off,
          onClick: () => {
            setAt(undefined);
            box()?.focus();
            void task.message(id, true);
          },
        }}
        at={at}
        onAt={(to) => setAt(to && 'below')} // never above, where it would cover the text
        onEscape={() => {
          setAt(undefined);
          box()?.focus();
        }}
      />
    </div>
  );
}

/** The card that waits for you and has its own box, which takes the place of the message box. */
export const boxCard = (items: Item[]) => items.find((i) => ['decision', 'push', 'finished'].includes(i.kind) || i.reply);
/** The key of that card's own box. */
export const boxOf = (items: Item[]) => {
  const card = boxCard(items);
  return card && keyOf(shownOf(card));
};

/** Send the agent something new. Cards that wait for you have their own box, so then this hides. */
export function MessageBox({ t, d, items }: { t: Task; d: Detail; items: Item[] }) {
  const { busy } = useUi();
  const key = `T${t.id}`;
  const card = boxCard(items);
  const off = !wrote(key) || busy.has(key);
  return (
    <>
      {d.unsent.length > 0 && (
        <div className="mb-3.5">
          {d.unsent.map((m) => (
            <Queued key={m.id} m={m} task={t.id} box={boxOf(items) ?? key} atOnce={!card} />
          ))}
        </div>
      )}
      {d.chat && !isOver(t) && !card && (
        <DraftBox
          id={key}
          label="Message the agent"
          placeholder="Message the agent"
          onEnter={() => task.message(t.id)}
          cloud={t.cloud}
          className="mb-5.5"
        >
          {d.busy ? (
            <Queue id={t.id} off={off} />
          ) : (
            <Button disabled={off} onClick={() => task.message(t.id)}>
              Send
            </Button>
          )}
        </DraftBox>
      )}
    </>
  );
}
