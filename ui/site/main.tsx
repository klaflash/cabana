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
import { Agents } from './agents';
import { Coast } from './coast';
import { More, Questions } from './more';
import workflow from './ui-change.md?raw';
import card from './art/shots/card.png';
import cardPhone from './art/shots/card-phone.png';
import design from './art/shots/design.png';
import designPhone from './art/shots/design-phone.png';
import proof from './art/shots/proof.png';
import counts from './art/shots/settings-counts.png';
import countsPhone from './art/shots/settings-phone-counts.png';
import diagram from './art/shots/settings-steps.png';
import './site.css';

const prompt =
  'Install Cabana on this Mac by running this and following the steps it prints: curl -fsSL https://cabana.work/install.md';
const agents = 'Claude Code, Codex or Grok Build';
const steps = [
  ['Copy the install prompt.', 'You’ll need a Mac with Homebrew and an existing subscription to ' + agents + '.'],
  [
    'Paste it into your agent.',
    'Start a new chat on your Mac and send the prompt. Your agent checks your Mac and installs Cabana.',
  ],
  [
    'Connect your project.',
    'When setup opens in your browser, connect your agent, sign in to GitHub or GitLab and choose a repository.',
  ],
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
    return line.split('`').map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part));
  }
  return (
    <div className="md">
      {install
        .trim()
        .split(/\n\n+/)
        .map((block, i) =>
          /^1\. /.test(block) ? (
            <ol key={i}>
              {block.split('\n').map((line, j) => (
                <li key={j}>{inline(line.replace(/^\d+\. /, ''))}</li>
              ))}
            </ol>
          ) : (
            <p key={i} className={i === 0 ? 'font-sans text-lead text-muted-foreground' : undefined}>
              {inline(block)}
            </p>
          ),
        )}
    </div>
  );
}

function Install() {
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
      navigator.sendBeacon('/copied'); // counted in worker.ts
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
      <Button className="copy" onClick={copy}>
        {icon}
        {label}
      </Button>
      <button className="preview" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        View prompt
      </button>
      <span className="sr-only" role="status">
        {result === 'copied' && 'Prompt copied'}
      </span>
      {open && (
        <Dialog open onOpenChange={close}>
          <DialogContent
            initialFocus={result === 'manual' ? source : undefined}
            className="settings-dialog flex max-h-[min(820px,100dvh-2rem)] w-[min(710px,94vw)] flex-col overflow-hidden rounded-4xl border-card-border p-0 shadow-popover"
          >
            <header className="flex shrink-0 items-center justify-between pt-5 pr-4 pb-2 pl-6 max-sm:pl-4">
              <DialogTitle className="mb-0 text-question">Install prompt</DialogTitle>
              <button
                aria-label="Close prompt"
                onClick={close}
                className="grid size-8 place-items-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                <Icon name="clear" />
              </button>
            </header>
            {result === 'manual' ? (
              <textarea
                ref={source}
                autoFocus
                onFocus={(e) => e.currentTarget.select()}
                readOnly
                aria-label="Install prompt source"
                value={prompt}
                className="min-h-0 w-full resize-none px-6 pb-5 font-serif text-read max-sm:px-4"
                rows={4}
              />
            ) : (
              <div
                tabIndex={0}
                aria-label="Prompt instructions"
                className="overflow-y-auto overscroll-contain px-6 pb-5 max-sm:px-4"
              >
                <p className="rounded-lg border px-4 py-3 font-mono text-sm break-words">{prompt}</p>
                <p className="mt-5 mb-3 text-sm text-muted-foreground">Your agent downloads these steps and follows them:</p>
                <Steps />
              </div>
            )}
            <DialogFooter className="mt-0 shrink-0 items-center border-t px-6 py-3.5 max-sm:px-4">
              {result === 'manual' ? (
                <p role="status" className="text-sm">
                  Copy the selected text with ⌘C or your device’s Copy command.
                </p>
              ) : (
                <Button onClick={copy}>
                  <span className="flex items-center gap-2" aria-live="polite">
                    {icon}
                    {label}
                  </span>
                </Button>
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
          <span className="number" aria-hidden="true">
            0{i + 1}
          </span>
          <h3>{title}</h3>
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
        <span>
          Created by <a href="https://github.com/klaflash">Kyle Laflash</a>
        </span>
        <a href="https://cabana.work">
          cabana.work
          <Icon name="open" />
        </a>
      </div>
      <button
        className="cabana"
        aria-pressed={night}
        aria-label="Night view of the Cabana studio"
        onPointerEnter={(e) => {
          if (e.pointerType === 'mouse') setNight(false);
        }}
        onPointerLeave={(e) => {
          if (e.pointerType === 'mouse') setNight(true);
        }}
        onClick={() => setNight((value) => !value)}
      >
        <span className="scene">
          <img alt="" src={day} />
          <img alt="" className="dusk" src={dusk} />
          <span className="wall-light dusk" />
          <span className="picture-light" />
          <Wordmark className="sign" plain />
        </span>
        <span className="switch" aria-hidden="true">
          <svg viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.6" fill="none" strokeLinecap="round">
            <path className="moon" d="M20.8 14.6A9.1 9.1 0 0 1 9.4 3.2a9 9 0 1 0 11.4 11.4Z" />
            <g className="daylight">
              <circle cx="12" cy="12" r="5" />
              <path d="M12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4" />
            </g>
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

/** A real screenshot, made by tests/browser/site_shots.py. `small` is for phones. */
function Shot({ src, small = src, alt, first = false }: { src: string; small?: string; alt: string; first?: boolean }) {
  return (
    <picture className="shot">
      <source media="(max-width: 680px)" srcSet={small} />
      <img src={src} alt={alt} loading={first ? 'eager' : 'lazy'} />
    </picture>
  );
}

function Page() {
  return (
    <main>
      <div className="opening">
        <header className="mast">
          <a href="#install">
            <Apple />
            Install on Mac
          </a>
          <nav aria-label="Main">
            <a href="#features">Features</a>
            <a href="#cloud">Cabana Cloud</a>
            <a href="https://github.com/klaflash/cabana" aria-label="GitHub">
              <Icon name="github" />
              <span>GitHub</span>
            </a>
          </nav>
        </header>
        <section className="poster">
          <Heading />
          <p className="lead">
            Hand off a todo. Make the calls that matter.
            <br />
            <a href="#subscriptions" className="sub-link">
              Your agents do the rest, on your own subscription.
              <Icon name="chevron" />
            </a>
          </p>
          <Install />
          <p className="hint">
            Paste into{' '}
            <span>
              <Icon name="claude" />
              Claude Code,
            </span>{' '}
            <span>
              <Icon name="codex" />
              Codex
            </span>{' '}
            or{' '}
            <span>
              <Icon name="cursor" />
              Grok Build
            </span>
          </p>
          <p className="facts">
            <span>Free on your Mac</span>
            <span>Open source (MIT)</span>
          </p>
        </section>
        <section className="example" aria-labelledby="decisions" id="features">
          <Coast />
          <div className="window">
            <Shot
              first
              src={card}
              small={cardPhone}
              alt="A question in the Cabana queue: how fresh should the activity numbers be? It has two options, a recommendation, what it costs if the choice is wrong, a risk, and two things the agent decided by itself."
            />
          </div>
          <div className="caption">
            <h2 id="decisions">
              Decisions, <em>not chats.</em>
            </h2>
            <div>
              <p>Agents answer the simple questions themselves. What needs you comes as a card you can settle in a minute.</p>
              <dl>
                <div>
                  <dt>If wrong</dt>
                  <dd>What it costs to change your mind later.</dd>
                </div>
                <div>
                  <dt>Risks</dt>
                  <dd>What could go wrong, before you choose.</dd>
                </div>
                <div>
                  <dt>Decided without you</dt>
                  <dd>What the agent chose, so you can overrule it.</dd>
                </div>
              </dl>
            </div>
          </div>
        </section>
      </div>
      <section className="designs">
        <div className="caption">
          <h2>
            Pick a design <em>before it’s built.</em>
          </h2>
          <p>Compare mockups on a card. Pick one, or ask for another before any code is written.</p>
        </div>
        <Shot
          src={design}
          small={designPhone}
          alt="Two mockups of a weekly activity chart side by side, bars and a line. The agent recommends bars."
        />
      </section>
      <section className="proof band">
        <div>
          <h2>
            Proof, <em>not promises.</em>
          </h2>
          <p>
            With <code>/verified</code>, a second agent turns your request and your answers into a checklist and tests each item.
            What fails is fixed.
          </p>
          <p>You see the evidence before you merge.</p>
        </div>
        <Shot
          src={proof}
          alt="Push request for the weekly activity chart. Three of three requests are confirmed, with the output that shows the numbers update every hour."
        />
      </section>
      <section className="earned band">
        <div>
          <h2>
            Automerge, <em>earned.</em>
          </h2>
          <p>
            Approve ten pushes of a workflow in a row, and its routine work merges by itself in that project. Send one back and
            the count starts again.
          </p>
          <p className="aside">Enable it in Settings. Major risks, failed tests and mockups still come to you.</p>
        </div>
        <Shot
          src={counts}
          small={countsPhone}
          alt="Approved in a row: website has reached ten and automerges, app is at 7 of 10."
        />
      </section>
      <section className="flow">
        <div className="caption">
          <h2>
            Your workflow, <em>enforced.</em>
          </h2>
          <p>
            Write the steps in a Markdown file, or ask an agent to. Cabana refuses the push until the review is done and your
            check passes.
          </p>
        </div>
        <div className="flow-demo">
          <figure>
            <figcaption>ui-change.md</figcaption>
            <pre>{workflow.trim()}</pre>
          </figure>
          <Shot
            src={diagram}
            alt="The same workflow in Cabana: Mockup needs you, then Build, Review, Try it with a check that repeats, Run tests, and Approve the push."
          />
        </div>
      </section>
      <Agents />
      <More />
      <section className="guide band" id="install">
        <div>
          <h2>Install on Mac</h2>
          <Install />
        </div>
        <Instructions />
      </section>
      <Questions />
      <section className="cloud band" id="cloud">
        <div>
          <h2>
            Cabana Cloud <em>coming soon.</em>
          </h2>
          <p>
            Your agents will keep working when your computer is off. Answer questions and approve changes in your browser. The
            beta will be free.
          </p>
          <a href="https://cloud.cabana.work/?from=site" rel="noreferrer">
            Get early access
            <Icon name="open" />
          </a>
        </div>
        <Sketch scene="idle" />
      </section>
      <a className="back" href="#top">
        Back to the install prompt
        <Icon name="up" />
      </a>
    </main>
  );
}

createRoot(document.getElementById('root')!).render(
  <div id="top">
    <Page />
    <Footer />
  </div>,
);
