import { useEffect, useState } from 'react';
import { Icon } from '@/components/icons';
import { cn } from '@/lib/utils';
import { say } from '@/state';

/** Copies a text, and names the one just copied for a moment. */
export function useCopy() {
  const [copied, setCopied] = useState<{ text: string }>(); // a new object, so that another click starts the time again
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(undefined), 1500);
    return () => clearTimeout(timer);
  }, [copied]);
  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopied({ text });
    } catch {
      say('Could not copy it');
    }
  }
  return { copied: copied?.text, copy };
}

export function CopyButton({ text, label, className }: { text: string; label: string; className?: string }) {
  const { copied, copy } = useCopy();
  const says = copied === text ? 'Copied' : label;
  return (
    <button
      type="button"
      aria-label={says}
      title={says}
      onClick={() => void copy(text)}
      className={cn(
        'flex size-8 shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors ease-out hover:bg-accent hover:text-foreground focus-visible:text-foreground',
        className,
      )}
    >
      <Icon name={copied === text ? 'check' : 'copy'} className="size-4" />
    </button>
  );
}

/** Code or output as it is, with a button that copies all of it. The button stays in place while the code scrolls. */
export function CodeBlock({ text, label, className, codeClassName }: { text: string; label: string; className?: string; codeClassName?: string }) {
  return (
    <div className={cn('flex items-start gap-2', className)}>
      <pre className={cn('min-w-0 flex-1 font-mono text-xs wrap-anywhere whitespace-pre-wrap', codeClassName)}>{text}</pre>
      <CopyButton text={text} label={label} className="-my-2" />
    </div>
  );
}
