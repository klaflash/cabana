import { labelOf } from '@/format';
import { set, useUi } from '@/state';

/** A task's workflow and who chose it. Opens its steps in the settings, unless its file is gone. */
export function WorkflowName({ name, by }: { name: string; by: 'user' | 'lead' | null }) {
  const state = useUi().server!;
  const label = labelOf(state, name);
  return (
    <span title="Task workflow">
      {state.workflows.some((w) => w.name === name) ? (
        <button
          type="button"
          aria-haspopup="dialog"
          className="text-left underline underline-offset-3 hover:text-foreground"
          onClick={() => set({ dialog: { kind: 'settings', at: 'Workflows', workflow: name } })}
        >
          {label}
        </button>
      ) : (
        label
      )}
      , {by === 'user' ? 'your choice' : 'lead’s choice'}
    </span>
  );
}
