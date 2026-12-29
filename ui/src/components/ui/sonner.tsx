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
          toast: 'flex w-full justify-center',
          content:
            'max-w-full rounded-lg bg-primary px-4 py-2 text-sm font-medium wrap-anywhere text-primary-foreground',
        },
      }}
    />
  );
}

export { Toaster };
