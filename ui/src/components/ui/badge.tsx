import type { ComponentProps } from 'react';
import { cn } from '@/lib/utils';

/** Colored by its text color, so give it one of the status colors. */
function Badge({ className, ...props }: ComponentProps<'span'>) {
  return (
    <span
      data-slot="badge"
      className={cn(
        'inline-flex w-fit items-center gap-1.5 rounded-full bg-current/10 py-0.5 pr-2.25 pl-1.75 text-xs font-semibold [&>svg]:size-3.25',
        className,
      )}
      {...props}
    />
  );
}

export { Badge };
