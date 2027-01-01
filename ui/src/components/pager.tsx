import { Icon } from '@/components/icons';

/** Moves between the questions of a card. The arrow keys press these buttons (arrows.ts). */
export function Pager({ at, count, onTurn }: { at: number; count: number; onTurn: (to: number) => void }) {
  const turn = (way: -1 | 1, label: string) => {
    const off = at + way < 0 || at + way >= count;
    return (
      <button
        type="button"
        data-turn={way}
        aria-label={label}
        title={label}
        // Not `disabled`, because a browser drops the keys of a disabled button that has focus.
        aria-disabled={off}
        onClick={() => !off && onTurn(at + way)}
        className="rounded-lg border border-button-border p-2.25 hover:bg-accent aria-disabled:cursor-default aria-disabled:opacity-35 aria-disabled:hover:bg-transparent"
      >
        <Icon name="chevron" className={way < 0 ? 'rotate-180' : undefined} />
      </button>
    );
  };
  return (
    <div role="group" aria-label="Questions" data-pager className="flex items-center gap-2.5">
      {turn(-1, 'Previous question')}
      <span aria-live="polite" className="min-w-12 text-center text-sm/5 tabular-nums">
        {at + 1} of {count}
      </span>
      {turn(1, 'Next question')}
    </div>
  );
}
