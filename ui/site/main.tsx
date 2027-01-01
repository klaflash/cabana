import { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Icon } from '@/components/icons';
import { Sketch } from '@/components/sketch';
import { Robot } from '@/components/robot';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogTitle } from '@/components/ui/dialog';
import { FullLogo, Wordmark, WordmarkGrain } from '@/components/wordmark';
import install from './install.md?raw';
import day from './art/day.jpg';
import dusk from './art/dusk.jpg';
import './site.css';

const prompt = 'Install Cabana on this Mac by running this and following the steps it prints: curl -fsSL https://cabana.work/install.md';
const agents = 'Claude Code, Codex or Cursor';
const steps = [
  ['Copy the install prompt.', 'You’ll need a Mac and a subscription to ' + agents + '.'],
  ['Paste it into your agent.', 'Start a new chat on your Mac and send the prompt. Your agent checks your Mac and installs Cabana.'],
  ['Connect your project.', 'When setup opens in your browser, connect your agent, sign in to GitHub or GitLab and choose a repository.'],
];

// From Simple Icons.
function Apple() {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor">
      <path d="M12.152 6.896c-.948 0-2.415-1.078-3.96-1.04-2.04.027-3.91 1.183-4.961 3.014-2.117 3.675-.546 9.103 1.519 12.09 1.013 1.454 2.208 3.09 3.792 3.039 1.52-.065 2.09-.987 3.935-.987 1.831 0 2.35.987 3.96.948 1.637-.026 2.676-1.48 3.676-2.948 1.156-1.688 1.636-3.325 1.662-3.415-.039-.013-3.182-1.221-3.22-4.857-.026-3.04 2.48-4.494 2.597-4.559-1.429-2.09-3.623-2.324-4.39-2.376-2-.156-3.675 1.09-4.61 1.09zM15.53 3.83c.843-1.012 1.4-2.427 1.245-3.83-1.207.052-2.662.805-3.532 1.818-.78.896-1.454 2.338-1.273 3.714 1.338.104 2.715-.688 3.559-1.701" />
    </svg>
  );
}

// The steps use paragraphs, a numbered list, and inline code.
function Steps() {
  function inline(line: string) {
    return line.split('`').map((part, i) => i % 2 ? <code key={i}>{part}</code> : part);
  }
  return (
    <div className="md">
      {install.trim().split(/\n\n+/).map((block, i) =>
        /^1\. /.test(block) ? (
          <ol key={i}>
            {block.split('\n').map((line, j) => <li key={j}>{inline(line.replace(/^\d+\. /, ''))}</li>)}
          </ol>
        ) : <p key={i} className={i === 0 ? 'font-sans text-lead text-muted-foreground' : undefined}>{inline(block)}</p>
      )}
    </div>
  );
}

function Install({ copyOnly = false }: { copyOnly?: boolean }) {
  const [open, setOpen] = useState(false);
  const source = useRef<HTMLTextAreaElement>(null);
  const [result, setResult] = useState<'ready' | 'copied' | 'manual'>('ready');
  useEffect(() => {
    if (result !== 'copied') return;
    const id = window.setTimeout(() => setResult('ready'), 3200);
    return () => clearTimeout(id);
  }, [result]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(prompt);
      setResult('copied');
      navigator.sendBeacon('/copied');  // counted in worker.ts
    } catch {
      setOpen(true);
      setResult('manual');
    }
  }

  const label = result === 'copied' ? 'Prompt copied' : 'Copy install prompt';
  const icon = <Icon name={result === 'copied' ? 'check' : 'copy'} className="size-4" />;
  function close() {
    setOpen(false);
    setResult('ready');
  }
  return (
    <div className="actions">
      {copyOnly ? (
        <button className="step-copy" onClick={copy} aria-label={label} title={label}>{icon}</button>
      ) : (
        <>
          <button className="copy" onClick={copy}>{icon}{label}</button>
          <button className="preview" aria-haspopup="dialog" onClick={() => setOpen(true)}>View prompt</button>
        </>
      )}
      <span className="sr-only" role="status">{result === 'copied' && 'Prompt copied'}</span>
      {open && (
        <Dialog open onOpenChange={close}>
          <DialogContent
            initialFocus={result === 'manual' ? source : undefined}
            className="settings-dialog flex max-h-[min(820px,100dvh-2rem)] w-[min(710px,94vw)] flex-col overflow-hidden rounded-4xl border-card-border p-0 shadow-popover"
          >
            <header className="flex shrink-0 items-center justify-between pt-5 pr-4 pb-2 pl-6 max-sm:pl-4">
              <DialogTitle className="mb-0 text-question">Install prompt</DialogTitle>
              <button aria-label="Close prompt" onClick={close} className="grid size-8 place-items-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground">
                <Icon name="clear" />
              </button>
            </header>
            {result === 'manual' ? (
              <textarea ref={source} autoFocus onFocus={e => e.currentTarget.select()} readOnly aria-label="Install prompt source" value={prompt}
                className="min-h-0 w-full resize-none px-6 pb-5 font-serif text-read max-sm:px-4" rows={4} />
            ) : (
              <div tabIndex={0} aria-label="Prompt instructions" className="overflow-y-auto overscroll-contain px-6 pb-5 max-sm:px-4">
                <p className="rounded-lg border px-4 py-3 font-mono text-sm break-words">{prompt}</p>
                <p className="mt-5 mb-3 text-sm text-muted-foreground">Your agent downloads these steps and follows them:</p>
                <Steps />
              </div>
            )}
            <DialogFooter className="mt-0 shrink-0 items-center border-t px-6 py-3.5 max-sm:px-4">
              {result === 'manual' ? (
                <p role="status" className="text-sm">Copy the selected text with ⌘C or your device’s Copy command.</p>
              ) : (
                <Button onClick={copy}><span className="flex items-center gap-2" aria-live="polite">{icon}{label}</span></Button>
              )}
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}

function Instructions() {
  return (
    <ol>
      {steps.map(([title, body], i) => (
        <li key={title}>
          <span className="number" aria-hidden="true">0{i + 1}</span>
          <h3>{title}</h3>
          {i === 0 && <Install copyOnly />}
          <p>{body}</p>
        </li>
      ))}
    </ol>
  );
}

function Footer() {
  const [night, setNight] = useState(true);
  return (
    <footer>
      <div className="credits">
        <span>Created by <a href="https://github.com/klaflash">Kyle Laflash</a></span>
        <a href="https://cabana.work">cabana.work<Icon name="open" /></a>
      </div>
      <button className="cabana" aria-pressed={night} aria-label="Night view of the Cabana studio"
        onPointerEnter={e => { if (e.pointerType === 'mouse') setNight(false); }}
        onPointerLeave={e => { if (e.pointerType === 'mouse') setNight(true); }}
        onClick={() => setNight(value => !value)}>
        <span className="scene">
          <img alt="" src={day} />
          <img alt="" className="dusk" src={dusk} />
          <span className="wall-light dusk" />
          <span className="picture-light" />
          <Wordmark className="sign" plain />
        </span>
        <span className="switch" aria-hidden="true">
          <svg viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.6" fill="none" strokeLinecap="round">
            <path className="moon" d="M20.8 14.6A9.1 9.1 0 0 1 9.4 3.2a9 9 0 1 0 11.4 11.4Z"/>
            <g className="daylight"><circle cx="12" cy="12" r="5"/><path d="M12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4"/></g>
          </svg>
        </span>
      </button>
    </footer>
  );
}

function Heading() {
  return (
    <h1 className="slogan" aria-label="Let Cabana work.">
      <em>Let</em>
      <Robot className="mascot" />
      <span className="lettering">
        <svg viewBox="0 0 174 99" aria-hidden="true">
          <WordmarkGrain hold={6} />
          <FullLogo filter="url(#wordmark-pencil)" />
        </svg>
      </span>
    </h1>
  );
}

function Page() {
  return (
    <main>
      <section className="poster">
        <Heading />
        <p>It’ll wave when it needs you, with cards you can read at a glance, not a wall of text.</p>
        <Install />
        <p className="hint">
          <span className="sr-only">Paste into {agents} on your Mac.</span>
          <span className="logos" aria-hidden="true">
            Paste into
            <span title="Claude Code"><Icon name="claude" />,</span>
            <span title="Codex"><Icon name="codex" /></span>
            or
            <span title="Cursor"><Icon name="cursor" /></span>
            on your
            <span title="Mac"><Apple />.</span>
          </span>
        </p>
      </section>
      <section className="guide" id="install">
        <h2>Install on Mac</h2>
        <Instructions />
      </section>
      <section className="cloud">
        <h2>Cabana Cloud</h2>
        <p>Your agents keep working while your computer is off. Answer and approve in your browser. The beta is free.</p>
        <a href="https://cloud.cabana.work/?from=site" rel="noreferrer">Get early access<Icon name="open" /></a>
      </section>
      <section className="note">
        <Sketch scene="idle" />
        <h2>Room to step away.</h2>
        <p>Cabana keeps the work moving between decisions. Give your agents a task, then come back to the questions, test results and code changes in one place. Agents choose how to approach each task, or you can set up your own workflow.</p>
        <a href="#top">Back to the install prompt<Icon name="up" /></a>
      </section>
    </main>
  );
}

createRoot(document.getElementById('root')!).render(
  <div id="top">
    <Page />
    <Footer />
  </div>,
);
