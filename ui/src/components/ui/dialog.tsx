import { Dialog as DialogPrimitive } from '@base-ui/react/dialog';
import { type ComponentProps, useState } from 'react';
import { cn } from '@/lib/utils';

function Dialog(props: DialogPrimitive.Root.Props) {
  return <DialogPrimitive.Root data-slot="dialog" {...props} />;
}

/** Render it only while the dialog is open. Give its first field autoFocus: Base UI alone focuses it
    a frame later, which loses the first letters of fast typing. */
function DialogContent({ className, ...props }: DialogPrimitive.Popup.Props) {
  // With autoFocus, Base UI no longer sees what had focus before.
  const [before] = useState(() => ({ el: document.activeElement as HTMLElement | null, page: location.hash }));
  return (
    <DialogPrimitive.Portal data-slot="dialog-portal">
      <DialogPrimitive.Backdrop data-slot="dialog-overlay" className="fixed inset-0 z-50 bg-overlay transition-opacity duration-150 data-starting-style:opacity-0" />
      <DialogPrimitive.Popup
        data-slot="dialog-content"
        finalFocus={() => location.hash === before.page && before.el}
        className={cn(
          'fixed top-1/2 left-1/2 z-50 max-h-[calc(100%-2rem)] w-[min(440px,92vw)] -translate-1/2 overflow-y-auto rounded-3xl border bg-popover p-5 text-popover-foreground transition-[opacity,scale] duration-150 ease-out outline-none data-starting-style:scale-98 data-starting-style:opacity-0',
          className,
        )}
        {...props}
      />
    </DialogPrimitive.Portal>
  );
}

function DialogFooter({ className, ...props }: ComponentProps<'div'>) {
  return <div data-slot="dialog-footer" data-row className={cn('mt-3.5 flex flex-wrap justify-end gap-2', className)} {...props} />;
}

function DialogTitle({ className, ...props }: DialogPrimitive.Title.Props) {
  return <DialogPrimitive.Title data-slot="dialog-title" className={cn('mb-3.5 text-lg font-bold', className)} {...props} />;
}

export { Dialog, DialogContent, DialogFooter, DialogTitle };
