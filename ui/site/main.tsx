import { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Icon } from '@/components/icons';
import { Robot } from '@/components/robot';
import { Column } from '@/components/text';
import { Button } from '@/components/ui/button';
import { FullLogo } from '@/components/wordmark';
import './site.css';
import text from './prompt.md?raw';

const PROMPT = text.trim();

/** What you paste into an agent. If the browser blocks copying, the text is selected instead. */
function Prompt() {
  const box = useRef<HTMLPreElement>(null);
  const [said, setSaid] = useState('');
  useEffect(() => box.current?.focus(), []);
  useEffect(() => {
    if (said !== 'Copied') return;
    const timer = setTimeout(() => setSaid(''), 1500);
    return () => clearTimeout(timer);
  }, [said]);
  async function copy() {
    try {
      await navigator.clipboard.writeText(PROMPT);
      setSaid('Copied');
    } catch {
      getSelection()?.selectAllChildren(box.current!);
      setSaid('Press ⌘C to copy');
    }
  }
  return (
    <section aria-label="Install" className="mt-8 animate-appear">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <p>Paste this into Claude Code, Codex or Cursor on your Mac.</p>
        <Button onClick={() => void copy()}>
          <span className="flex items-center gap-2">
            <Icon name={said === 'Copied' ? 'check' : 'copy'} className="size-4" />
            {said || 'Copy prompt'}
          </span>
        </Button>
        <span role="status" className="sr-only">
          {said}
        </span>
      </div>
      <pre
        ref={box}
        tabIndex={0}
        aria-label="Prompt"
        className="max-h-96 overflow-y-auto rounded-4xl border border-card-border bg-card p-4 font-mono text-xs whitespace-pre-wrap wrap-anywhere"
      >
        {PROMPT}
      </pre>
    </section>
  );
}

function Page() {
  const [open, setOpen] = useState(false);
  return (
    <main>
      <Column className="pt-20 max-sm:pt-12">
        <div className="flex items-end gap-6">
          <h1>
            <FullLogo className="h-44 max-w-full max-sm:h-36" />
          </h1>
          <Robot className="h-15 shrink-0 max-sm:h-12" />
        </div>
        <p className="mt-6 max-w-reading text-lead text-muted-foreground">
          Hand it a todo. Agents research, plan and build it, and it asks you before anything is pushed.
        </p>
        {open ? (
          <Prompt />
        ) : (
          <Button className="mt-8" onClick={() => setOpen(true)}>
            Install
          </Button>
        )}
        <p className="mt-6 text-sm text-muted-foreground">
          You need a Mac and a subscription to Cursor, Claude Code or Codex.
        </p>
      </Column>
    </main>
  );
}

createRoot(document.getElementById('root')!).render(<Page />);
