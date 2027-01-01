import type { Workflow } from '@/api';
import { Combobox, ComboboxContent, ComboboxItem, ComboboxTrigger } from '@/components/ui/combobox';
import { ItemNote } from '@/components/ui/select';
import { matches } from '@/format';
import { openWorkflows, saveWorkflowProjects, useUi } from '@/state';

const ALL = '*'; // never the name of a project
const LIST = new Intl.ListFormat('en-US');
const nameOf = (project: string) => (project === ALL ? 'All projects' : project);

/** Which projects each workflow is for, applied at once. */
export function WorkflowProjects() {
  const { workflows = [], workflow_problems: problems = [], projects = [] } = useUi().server ?? {};
  return (
    <>
      <p className="text-sm/5 text-muted-foreground">
        Choose which projects can use each workflow. Changes count from the next task you start. Edit the rest, or add your own, in{' '}
        <button type="button" className="font-mono text-xs text-foreground underline underline-offset-3" onClick={() => void openWorkflows()}>
          ~/.cabana/workflows
        </button>
        .
      </p>
      {problems.map((says) => (
        <p key={says} role="status" className="text-sm/5 text-pretty wrap-anywhere text-bad">{says}</p>
      ))}
      <ul className="grid gap-4 border-t pt-4">
        {workflows.map((w) => (
          <li key={w.name} className="grid grid-cols-[1fr_13rem] items-center gap-4 text-sm max-sm:grid-cols-1 max-sm:gap-1.5">
            <div className="min-w-0">
              <span className="font-semibold wrap-anywhere">{w.label}</span>
              <span className="block text-xs text-pretty wrap-anywhere text-muted-foreground">{w.description}</span>
            </div>
            <Projects of={w} known={projects} />
          </li>
        ))}
      </ul>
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
