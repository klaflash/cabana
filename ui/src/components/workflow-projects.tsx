import { useEffect, useState } from 'react';
import { type Asking, elsewhere, get, type Settings, type Workflow } from '@/api';
import { Chevron } from '@/components/icons';
import { Counts, Earned, RoutinePushes } from '@/components/routine-pushes';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Combobox, ComboboxContent, ComboboxItem, ComboboxTrigger } from '@/components/ui/combobox';
import { ItemNote } from '@/components/ui/select';
import { WorkflowDiagram } from '@/components/workflow-diagram';
import { matches } from '@/format';
import { openWorkflows, saveAutomerge, saveWorkflowProjects, useUi } from '@/state';

const ALL = '*'; // never the name of a project
const LIST = new Intl.ListFormat('en-US');
const nameOf = (project: string) => (project === ALL ? 'All projects' : project);

/** Reveal the heading and its diagram together, also when opening from a task. */
function reveal(panel: HTMLDivElement | null) {
  panel?.closest('li')?.scrollIntoView({ block: 'nearest' });
}

/** Which pushes ask you, what each workflow does and which projects it is for, all applied at once.
    `shown`: opens at its steps. */
export function WorkflowProjects({ shown }: { shown?: string }) {
  const { workflows = [], workflow_problems: problems = [], projects = [], hosted } = useUi().server ?? {};
  const [saved, setSaved] = useState<Settings['automerge']>();
  const [error, setError] = useState('');
  useEffect(() => {
    get<Settings>('/api/settings').then((s) => setSaved(s.automerge), (e: Error) => setError(e.message));
  }, []);
  // The rest waits for it, or it would push down the steps that the page opens at.
  if (!saved && !error) return null;
  const pick = async (project: string | null, value: Asking | null) => {
    const out = await saveAutomerge(project, value);
    if (out?.settings) setSaved(out.settings.automerge);
  };
  return (
    <>
      {saved ? (
        <RoutinePushes saved={saved} pick={(project, value) => void pick(project, value)} />
      ) : (
        <p role="alert" className="text-sm text-bad wrap-anywhere">{error}</p>
      )}
      {problems.map((says) => (
        <p key={says} role="status" className="text-sm/5 text-pretty wrap-anywhere text-bad">{says}</p>
      ))}
      <ul className="grid gap-4 border-t pt-4">
        {workflows.map((w) => (
          <li key={w.name} className="scroll-my-4 text-sm">
            <Collapsible defaultOpen={w.name === shown}>
              <div className="grid grid-cols-[1fr_13rem] items-center gap-4 max-sm:grid-cols-1 max-sm:gap-1.5">
                <CollapsibleTrigger aria-label={`Steps of ${w.label}`} className="group -ml-2 flex min-w-0 items-start gap-1.5 rounded-lg px-2 py-1 text-left hover:bg-accent">
                  <span className="grid h-5 shrink-0 place-items-center"><Chevron /></span>
                  <span className="min-w-0">
                    <span className="font-semibold wrap-anywhere">{w.label}</span>
                    <span className="block text-xs text-pretty wrap-anywhere text-muted-foreground">{w.description}</span>
                    {saved && <Earned saved={saved} workflow={w} />}
                  </span>
                </CollapsibleTrigger>
                <Projects of={w} known={projects} />
              </div>
              <CollapsibleContent ref={reveal} className="pt-3">
                <WorkflowDiagram workflow={w} />
                {saved && <Counts saved={saved} workflow={w} />}
              </CollapsibleContent>
            </Collapsible>
          </li>
        ))}
      </ul>
      <p className="border-t pt-4 text-sm/5 text-muted-foreground">
        A change to a workflow’s projects counts from the next task you start.{' '}
        {!hosted && (
          <>
            Edit workflows or add your own in{' '}
            {elsewhere ? (
              <code className="font-mono text-xs">~/.cabana/workflows</code>
            ) : (
              <button type="button" className="font-mono text-xs text-foreground underline underline-offset-3" onClick={() => void openWorkflows()}>
                ~/.cabana/workflows
              </button>
            )}
            . What automerge still asks about is in <code className="font-mono text-xs">~/.cabana/automerge.md</code>.{' '}
          </>
        )}
        For one task, type /automerge or /ask.
      </p>
    </>
  );
}

function Projects({ of: w, known }: { of: Workflow; known: string[] }) {
  const value = w.projects.length ? w.projects : [ALL];
  const pick = (next: string[]) => {
    const all = next.includes(ALL) && w.projects.length > 0;
    const projects = all ? [] : next.filter((p) => p !== ALL);
    if (all || projects.length || w.projects.length) void saveWorkflowProjects(w.name, projects);
  };
  const shown = LIST.format(value.map(nameOf));
  return (
    <Combobox
      multiple
      items={[ALL, ...known, ...w.projects.filter((p) => !known.includes(p))]}
      value={value}
      onValueChange={pick}
      itemToStringLabel={nameOf}
      filter={(p, query) => matches(query, nameOf(p))}
      autoHighlight
    >
      <ComboboxTrigger aria-label={`Projects for ${w.label}`} title={shown} className="min-w-0">{shown}</ComboboxTrigger>
      <ComboboxContent className="settings-menu" label="Search projects" empty="No matching projects">
        {(p: string) => (
          <ComboboxItem key={p} value={p}>
            {nameOf(p)}
            {p !== ALL && !known.includes(p) && <ItemNote>No longer in Cabana</ItemNote>}
          </ComboboxItem>
        )}
      </ComboboxContent>
    </Combobox>
  );
}
