import { Toaster as Sonner } from 'sonner';

/** Shows one message at a time, at the bottom. */
function Toaster() {
  return (
    <Sonner
      position="bottom-center"
      visibleToasts={1}
      toastOptions={{
        unstyled: true,
        classNames: {
          // With an action, the two parts look like one.
          toast: 'flex w-full justify-center [&:has([data-action])_[data-content]]:rounded-r-none',
          content:
            'max-w-full rounded-lg bg-primary px-4 py-2 text-sm font-medium wrap-anywhere text-primary-foreground',
          actionButton: 'shrink-0 rounded-r-lg bg-primary pr-4 text-sm font-medium text-primary-foreground underline underline-offset-3',
        },
      }}
    />
  );
}

export { Toaster };
