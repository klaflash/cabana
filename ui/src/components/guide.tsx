import type { ReactNode } from 'react';
import { Icon, Mark, type MarkName } from '@/components/icons';
import { AgentLogo } from '@/components/model-name';
import { TONE, type Tone } from '@/format';
import { commandOf } from '@/spoken';
import { useUi } from '@/state';

const Part = ({ title, icon, children }: { title: string; icon?: ReactNode; children: ReactNode }) => (
  <section aria-label={title} className="mt-4.5 font-serif text-read first:mt-0">
    <h4 className="mb-1.5 flex items-center gap-2 font-sans text-sm/5 font-label text-muted-foreground">
      {title}
      {icon}
    </h4>
    {children}
  </section>
);

const Command = ({ name, children }: { name: ReactNode; children: ReactNode }) => (
  <div className="grid grid-cols-[auto_1fr] items-baseline gap-4 border-t py-1.5 first:border-t-0 @max-[400px]:gap-3">
    <dt className="font-mono text-xs">{name}</dt>
    <dd className="text-right text-pretty text-[color-mix(in_srgb,var(--foreground)_68%,var(--muted-foreground))]">
      {children}
    </dd>
  </div>
);

const Line = ({ mark, children }: { mark: ReactNode; children: ReactNode }) => (
  <li className="flex gap-3">
    <span className="flex h-7.5 w-5 shrink-0 items-center justify-center text-muted-foreground">{mark}</span>
    <span>{children}</span>
  </li>
);

/** The icons and colors of the sidebar. */
const STATUSES: [MarkName, Tone, string][] = [
  ['eye', 'need', 'Needs you'],
  ['minus', 'bad', 'Stopped or blocked'],
  ['arc', 'work', 'Working'],
  ['clock', 'mute', 'Waiting'],
  ['dashed', 'mute', 'Idle or not started'],
];

/** What you would not find by looking. It should fit in about two heights of the settings, which a test checks. */
export function Guide({ toModels }: { toModels: () => void }) {
  const { agents: named = {}, workflows = [], workflow_problems: problems = [], hosted, cloud_agent } = useUi().server ?? {};
  const agents = hosted ? [] : Object.keys(named);
  const auto = workflows.filter((w) => w.auto).map((w) => w.name);
  return (
    <div className="@container">
      <Part title="Search bar">
        <dl>
          <Command name={<kbd>⌘K</kbd>}>Find or create tasks</Command>
          <Command name="@project">
            Choose a project or&nbsp;filter&nbsp;by&nbsp;it
            <small className="block font-sans text-2xs text-[color-mix(in_srgb,var(--status-bad)_62.5%,var(--muted-foreground))]">
              <span aria-hidden="true">*</span> Required for new tasks
            </small>
          </Command>
          <Command name="/">Show all options</Command>
          <Command name="/save">
            Save a task for later
            <small className="block font-sans text-2xs text-muted-foreground">Without /save, the task starts immediately.</small>
          </Command>
          <Command name={<><span>/after T12</span> <span>/at 9am</span></>}>Start after a task, or at a time</Command>
          <Command name="/name">Name a task</Command>
          <Command name="/mockup">Preview a design first</Command>
          {!hosted && <Command name="/cloud">Run on {cloud_agent?.label}’s servers</Command>}
          <Command name={<><span>/automerge</span> <span>/ask</span></>}>Merge routine work, or always ask</Command>
          <Command name="/done">Search completed tasks</Command>
        </dl>
      </Part>
      <Part title="Keyboard">
        <dl>
          <Command name={<kbd>← ↑ ↓ →</kbd>}>Move around the page, then Enter</Command>
        </dl>
      </Part>
      <Part title="Workflows" icon={<Icon name="models" className="size-4" />}>
        <dl>
          <Command name="Auto">
            {auto.length >= 2 && auto.length <= 4
              ? `The lead picks ${auto.slice(0, -1).join(', ')} or ${auto.at(-1)}`
              : 'The lead picks'}
          </Command>
          {workflows.map((w) => (
            <Command key={w.name} name={`/${w.name}`}>
              {w.description}
            </Command>
          ))}
        </dl>
        {!hosted && (
          <p className="font-sans text-sm/5 text-muted-foreground">
            Add or edit them in <code className="font-mono text-xs">~/.cabana/workflows</code>
          </p>
        )}
        {problems.map((says) => (
          <p key={says} role="status" className="mt-2 font-sans text-sm/5 text-pretty wrap-anywhere text-bad">
            {says}
          </p>
        ))}
      </Part>
      <Part title="Agents and models">
        <dl>
          {agents.length > 0 && (
            <Command
              name={
                <span className="flex flex-wrap gap-x-3 gap-y-1 @max-[400px]:flex-col">
                  {agents.map((agent) => (
                    <span key={agent} className="flex items-center gap-2">
                      <AgentLogo agent={agent} className="text-muted-foreground" />/{commandOf(agent)}
                    </span>
                  ))}
                </span>
              }
            >
              Switch agent
            </Command>
          )}
          <Command
            name={
              <span className="flex items-center gap-2">
                <Icon name="cube" tone="mute" className="size-4" />
                /model
              </span>
            }
          >
            Change the lead for one task
          </Command>
        </dl>
        <p className="mt-2 font-sans text-base text-muted-foreground">
          Set them up under{' '}
          <button type="button" onClick={toModels} className="text-foreground underline underline-offset-3">
            Models
          </button>
          .
          <br />
          The lead agent picks the sub-agents.
        </p>
      </Part>
      <Part title="Statuses">
        <ul className="grid grid-cols-2 gap-x-4 @max-[400px]:grid-cols-1">
          {STATUSES.map(([icon, tone, says]) => (
            <Line key={icon} mark={<Mark name={icon} className={TONE[tone]} />}>
              {says}
            </Line>
          ))}
        </ul>
      </Part>
      <Part title="Queue">
        <ul>
          <Line mark={<Icon name="queue" className="size-4" />}>Everything that needs you. Answer, or ask first.</Line>
          <Line mark={<Mark name="retry" />}>Wrong answer? Undo it until the agent’s next card.</Line>
          <Line mark={<Icon name="pr" className="size-4" />}>You approve each push, unless automerge is on.</Line>
          <Line mark={<Icon name="check" className="size-4" />}>Approved work merges once its checks pass.</Line>
        </ul>
      </Part>
    </div>
  );
}
