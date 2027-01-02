import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { Step } from '@/api';
import { CopyButton } from '@/components/copy-code';
import { Icon, type IconName } from '@/components/icons';
import { Badge } from '@/components/ui/badge';
import { TONE, type Tone } from '@/format';
import { cn } from '@/lib/utils';
import { set } from '@/state';

/** Above a table that is wider than the text. */
function LargerTable({ box }: { box: Element }) {
  const [wide, setWide] = useState(false);
  useEffect(() => {
    const watch = new ResizeObserver(() => setWide(box.scrollWidth > box.clientWidth));
    watch.observe(box);
    return () => watch.disconnect();
  }, [box]);
  return (
    wide && (
      <button
        type="button"
        onClick={() => set({ dialog: { kind: 'table', html: box.innerHTML } })}
        className="mb-1 py-1 text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
      >
        Open larger
      </button>
    )
  );
}

/** What an agent wrote. The server made this HTML from Markdown and escaped any HTML in it. */
export function Md({ html, className }: { html: string; className?: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [places, setPlaces] = useState<Element[]>([]); // the server leaves one beside each code block
  useLayoutEffect(() => setPlaces([...box.current!.querySelectorAll('[data-copy], [data-larger]')]), [html]);
  return (
    <>
      <div
        ref={box}
        className={cn('md', className)}
        onClick={(e) => {
          const a = (e.target as Element).closest('a');
          if (a) {
            a.target = '_blank';
            a.rel = 'noreferrer';
          }
        }}
        dangerouslySetInnerHTML={{ __html: html }}
      />
      {places.map((place, n) => {
        if (place.matches('[data-larger]')) return createPortal(<LargerTable box={place.nextElementSibling!} />, place, String(n));
        // Without the last line break, which would run the last command when you paste it in a terminal.
        const code = place.previousElementSibling?.textContent?.replace(/\n$/, '') ?? '';
        return createPortal(<CopyButton text={code} label="Copy code" />, place, String(n));
      })}
    </>
  );
}

export function Tag({ tone, icon = tone, children }: { tone: Tone; icon?: IconName; children: ReactNode }) {
  return (
    <Badge className={TONE[tone]}>
      <Icon name={icon} />
      {children}
    </Badge>
  );
}

export function Sub({ className, ...props }: React.ComponentProps<'span'>) {
  return <span className={cn('block text-xs text-muted-foreground', className)} {...props} />;
}

export function Kbd({ className, ...props }: React.ComponentProps<'kbd'>) {
  return (
    <kbd
      className={cn(
        'shrink-0 rounded-sm border px-1.25 text-center font-mono text-xs/5 font-medium text-muted-foreground',
        className,
      )}
      {...props}
    />
  );
}

export const Title = ({ serif, children }: { serif?: boolean; children: ReactNode }) => (
  <h1 className={cn('text-balance wrap-anywhere', serif ? 'font-display text-display font-normal' : 'text-title font-bold')}>{children}</h1>
);

/** The page's column. */
export const Column = ({ className, children }: { className?: string; children?: ReactNode }) => (
  <div className={cn('mx-auto w-full max-w-page px-6 pt-4 pb-20 max-sm:px-3 max-sm:pb-12', className)}>{children}</div>
);

/** One line in the middle of an otherwise empty page. */
export const Empty = ({ children }: { children: ReactNode }) => (
  <div className="m-auto px-6 py-20 text-center">{children}</div>
);

export const External = (props: React.ComponentProps<'a'>) => <a target="_blank" rel="noreferrer" {...props} />;

/** A step's name: the one at hand stands out, and those to come are quiet. */
export const StepName = ({ step, says }: { step: Step; says: string }) => (
  <>
    <span className={cn(step.state === 'now' && 'font-semibold', step.state === 'next' && 'text-muted-foreground')}>
      {step.name}
    </span>
    <span className="sr-only"> ({says})</span>
  </>
);
