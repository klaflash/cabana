import { type ReactNode, useState } from 'react';
import { AddProject } from '@/components/add-project';
import { Settings } from '@/components/settings';
import { Md } from '@/components/text';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group';
import { getUi, set, task, useUi } from '@/state';
import { type Repeat, whenOf } from '@/when';

const close = () => set({ dialog: null });

/** Stays open with what you typed if the server refuses. */
function Form({
  title,
  label,
  dismiss = 'Cancel',
  onSend,
  children,
}: {
  title: string;
  label: string;
  dismiss?: string;
  onSend: (data: Record<string, FormDataEntryValue>) => Promise<unknown>;
  children: ReactNode;
}) {
  return (
    <Dialog open disablePointerDismissal onOpenChange={close}>
      <DialogContent>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (await onSend(Object.fromEntries(new FormData(e.currentTarget)))) close();
          }}
        >
          <DialogTitle>{title}</DialogTitle>
          {children}
          <DialogFooter>
            <Button variant="outline" onClick={close}>
              {dismiss}
            </Button>
            <Button type="submit">{label}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

const Field = ({ label, children }: { label: string; children: ReactNode }) => (
  <label className="mb-3 block text-sm">
    <span className="mb-1 block">{label}</span>
    {children}
  </label>
);

const Interrupts = ({ children }: { children: ReactNode }) => <p className="mb-3.5 text-bad">{children}</p>;

function CloseChat({ id, working }: { id: number; working: boolean }) {
  const [state, setState] = useState('');
  const send = ({ reason, wake }: Record<string, FormDataEntryValue>) =>
    task.close(id, { ...(state && { state, reason, wake }), force: working });
  return (
    <Form title="Close chat" label="Close chat" onSend={send}>
      {working && <Interrupts>The agent is working. Closing interrupts it.</Interrupts>}
      <RadioGroup value={state} onValueChange={(v) => setState(v as string)}>
        {[
          ['', 'Keep task as is'],
          ['waiting', 'Waiting'],
          ['blocked', 'Blocked'],
        ].map(([value, label]) => (
          <label key={label} className="flex w-fit items-center gap-2.25">
            <RadioGroupItem value={value} aria-label={label} /> {label}
          </label>
        ))}
      </RadioGroup>
      <div className="mt-3.5" hidden={!state}>
        <Field label="On">
          <Input name="reason" placeholder="Vendor reply" />
        </Field>
        <Field label="Remind me">
          <Input name="wake" type="date" />
        </Field>
      </div>
    </Form>
  );
}

/** What a date and time field holds, in your time zone. */
const fieldOf = (stamp: string) => {
  const at = new Date(stamp);
  return new Date(at.getTime() - at.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
};

function StartAt({ id, at, repeats }: { id: number; at: string | null; repeats: Repeat | null }) {
  const [how, setHow] = useState<string>(repeats ?? 'once');
  const [first] = useState(() => fieldOf(at ?? whenOf('tomorrow 9am')!.at));
  const send = (data: Record<string, FormDataEntryValue>) =>
    task.at(id, how === 'never' ? null : { at: new Date(data.at as string).toISOString(), repeats: how === 'once' ? null : (how as Repeat) });
  return (
    <Form title="Start at a set time" label="Save" onSend={send}>
      <div hidden={how === 'never'}>
        <Field label="Start">
          <Input name="at" type="datetime-local" required={how !== 'never'} defaultValue={first} />
        </Field>
      </div>
      <RadioGroup aria-label="Repeat" value={how} onValueChange={(v) => setHow(v as string)}>
        {[
          ['once', 'Once'],
          ['daily', 'Every day'],
          ['weekdays', 'Every weekday'],
          ['weekly', 'Every week'],
          ...(at ? [['never', 'Do not start by itself']] : []),
        ].map(([value, label]) => (
          <label key={label} className="flex w-fit items-center gap-2.25">
            <RadioGroupItem value={value} aria-label={label} /> {label}
          </label>
        ))}
      </RadioGroup>
      {/* A server never sleeps. */}
      {!getUi().server?.hosted && (
        <p className="mt-3.5 mb-3.5 text-sm text-muted-foreground">If this computer is asleep at that time, you are asked before it starts.</p>
      )}
    </Form>
  );
}

/** A table with the whole window to itself. Its head and Close stay in view while it scrolls. */
const WideTable = ({ html }: { html: string }) => (
  <Dialog open onOpenChange={close}>
    <DialogContent className="w-[calc(100%-2rem)] overflow-auto p-0">
      <div className="w-fit min-w-full">
        <div className="sticky top-0 z-10 flex h-14 items-center bg-popover px-5">
          <DialogTitle className="sticky left-5 mb-0">Table</DialogTitle>
          <Button variant="outline" className="sticky right-5 ml-auto" onClick={close}>
            Close
          </Button>
        </div>
        <Md html={html} className="wide-table max-w-none px-5 pb-5" />
      </div>
    </DialogContent>
  </Dialog>
);

export function Dialogs() {
  const { dialog } = useUi();
  switch (dialog?.kind) {
    case 'close':
      return <CloseChat id={dialog.task} working={dialog.working} />;
    case 'done':
      return (
        <Form title="Mark done" label="Mark done" onSend={() => task.finish(dialog.task, dialog.working)}>
          <Interrupts>The agent is working. This interrupts it.</Interrupts>
        </Form>
      );
    case 'cancel':
      return (
        <Form
          title="Cancel this task?"
          label="Cancel task"
          dismiss="Keep task"
          onSend={() => task.cancel(dialog.task)}
        >
          {dialog.working && <Interrupts>The agent is working. This interrupts it.</Interrupts>}
          <p className="mb-3.5">
            Its folder and branch are deleted, unless they hold work that is saved nowhere else.
            {dialog.pr && ' Its pull request stays open.'}
          </p>
        </Form>
      );
    case 'table':
      return <WideTable html={dialog.html} />;
    case 'at':
      return <StartAt id={dialog.task} at={dialog.at} repeats={dialog.repeats} />;
    case 'revert':
      return (
        <Form title="Revert this task?" label="Revert" onSend={() => task.revert(dialog.task)}>
          <p className="mb-3.5">The agent undoes everything this task merged and asks you before it pushes. Later changes stay.</p>
        </Form>
      );
    case 'delete':
      return (
        <Form title="Delete this task?" label="Delete" onSend={() => task.remove(dialog.task)}>
          <p className="mb-3.5">You cannot undo this.</p>
        </Form>
      );
    case 'settings':
      return <Settings agent={dialog.agent} at={dialog.at} workflow={dialog.workflow} closed={dialog.closed} />;
    case 'project':
      return <AddProject added={dialog.added} />;
    case 'link':
      return (
        <Form title="Add link" label="Add" onSend={(data) => task.link(dialog.task, data)}>
          <Field label="URL">
            <Input name="url" type="url" autoFocus required placeholder="https://" />
          </Field>
          <Field label="Note">
            <Input name="note" />
          </Field>
        </Form>
      );
    default:
      return null;
  }
}
