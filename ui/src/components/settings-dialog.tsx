import type { FormEvent, ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogTitle } from '@/components/ui/dialog';
import { set } from '@/state';

const close = () => set({ dialog: null });

export function SettingsDialog({
  title,
  children,
  action,
  dismiss = 'Close',
  disabled,
  onSubmit,
}: {
  title: string;
  children: ReactNode;
  action?: string;
  dismiss?: string;
  disabled?: boolean;
  onSubmit?: (event: FormEvent) => void;
}) {
  return (
    <Dialog open onOpenChange={close}>
      <DialogContent className="settings-dialog flex max-h-[calc(100dvh-2rem)] w-[min(580px,92vw)] flex-col overflow-hidden rounded-4xl p-0 shadow-popover">
        <form onSubmit={onSubmit} className="flex min-h-0 flex-col">
          <DialogTitle className="mb-0 shrink-0 px-6 pt-5 pb-4 text-question max-sm:px-4">{title}</DialogTitle>
          <div className="grid gap-3.5 overflow-y-auto px-6 pt-1 pb-5 max-sm:px-4">{children}</div>
          <DialogFooter className="mt-0 shrink-0 border-t px-6 py-3.5 max-sm:px-4">
            <Button variant="ghost" onClick={close}>{dismiss}</Button>
            {action && (
              <Button
                type="submit"
                disabled={disabled}
                className="min-w-20 text-center transition-colors ease-out hover:brightness-100 enabled:hover:bg-foreground"
              >
                {action}
              </Button>
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export const Row = ({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) => (
  <div className="grid grid-cols-[8rem_1fr] items-center gap-4 text-sm max-sm:grid-cols-1 max-sm:gap-1.5">
    <span className="font-semibold max-sm:flex max-sm:items-baseline max-sm:gap-2">
      {label}
      {hint && <span className="block text-xs font-normal text-muted-foreground">{hint}</span>}
    </span>
    {children}
  </div>
);

export type Values = readonly (readonly [string, string])[];
/** One of a few values, applied at once. */
export function Segments({ label, value, of, onPick }: { label: string; value: string; of: Values; onPick: (value: string) => void }) {
  return (
    <div role="group" data-row aria-label={label} className="flex gap-1 rounded-2xl border bg-background p-1">
      {of.map(([v, name]) => (
        <button
          key={v}
          type="button"
          aria-pressed={v === value}
          onClick={() => v !== value && onPick(v)}
          className="flex-1 rounded-lg py-1.75 text-sm text-muted-foreground hover:text-foreground aria-pressed:bg-sidebar-accent aria-pressed:font-medium aria-pressed:text-foreground"
        >
          {name}
        </button>
      ))}
    </div>
  );
}
