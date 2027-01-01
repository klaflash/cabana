import { type RefObject, useEffect } from 'react';
import type { Lead, Model } from '@/api';
import { AgentLogo } from '@/components/model-name';
import { Combobox, ComboboxContent, ComboboxItem, ComboboxTrigger } from '@/components/ui/combobox';
import { ItemNote, Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { cn } from '@/lib/utils';
import { effortName, effortOn, effortsOf, joined, split } from '@/models';
import { type Listed, loadModels, set, useUi } from '@/state';

/** Every word has to be in the name or the ID. */
function matches(m: Model, query: string): boolean {
  const text = `${m.label} ${m.id}`.toLowerCase();
  return query
    .toLowerCase()
    .split(/\s+/)
    .every((word) => text.includes(word));
}

/** The models an agent offers. No list yet: still loading. */
export function useModels(agent: string | undefined) {
  const { catalogs } = useUi();
  useEffect(() => {
    if (agent) loadModels(agent);
  }, [agent]);
  return { list: agent ? catalogs[agent] : undefined, retry: () => agent && loadModels(agent) };
}

export function ModelPicker({
  role,
  value,
  list,
  onChange,
  disabled,
  className,
  menuClassName,
  finalFocus,
}: {
  role: string;
  value: string;
  list?: Listed;
  onChange: (value: string) => void;
  disabled?: boolean;
  className?: string;
  menuClassName?: string;
  finalFocus?: RefObject<HTMLElement | null>; // where the cursor goes after a choice
}) {
  const [id, picked] = split(value);
  // A saved model that is no longer listed stays until you pick another.
  const model = list?.models.find((m) => m.id === id) ?? (id ? { id, label: id, efforts: [], standard: '' } : null);
  const effort = picked || (model?.standard ?? '');
  const efforts = effortsOf(model, effort);
  return (
    <div data-row className={cn('grid grid-cols-[1fr_112px] gap-2 max-[380px]:grid-cols-1', className)}>
      <Combobox
        items={list?.models ?? []}
        value={model}
        onValueChange={(m) => m && onChange(joined(m.id, effortOn(m, effort)))}
        itemToStringLabel={(m) => m.label}
        isItemEqualToValue={(a, b) => a.id === b.id}
        filter={matches}
        autoHighlight
        disabled={disabled}
      >
        <ComboboxTrigger aria-label={`${role} model`} className={efforts.length ? '' : 'col-span-full'}>
          {model?.label ?? 'Pick a model'}
        </ComboboxTrigger>
        <ComboboxContent
          className={menuClassName}
          finalFocus={finalFocus}
          label="Search models"
          empty={list ? (list.models.length ? 'No model matches' : `Could not list the models: ${list.error}`) : 'Loading models'}
        >
          {(m: Model) => (
            <ComboboxItem key={m.id} value={m} className="py-1.5">
              {m.label}
              <ItemNote>{m.id}</ItemNote>
            </ComboboxItem>
          )}
        </ComboboxContent>
      </Combobox>
      {efforts.length > 0 && (
        <Select modal={false} disabled={disabled} value={effort} onValueChange={(e) => onChange(joined(id, e ?? ''))}>
          <SelectTrigger data-effort aria-label={`${role} effort`}>
            <SelectValue className="flex-1 truncate text-left">{effortName}</SelectValue>
          </SelectTrigger>
          <SelectContent className={menuClassName} finalFocus={finalFocus}>
            {efforts.map((e) => (
              <SelectItem key={e} value={e}>
                {effortName(e)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
    </div>
  );
}

/** The agent and lead model of one task that has not started. Its sub-agents use the same agent.
    In the cloud there is only one agent, with its own models. */
export function LeadPicker({
  lead,
  cloud,
  standards,
  onChange,
  ...props
}: {
  lead: Lead;
  cloud: boolean;
  standards: Record<string, string>; // each agent's standard lead
  onChange: (lead: Lead) => void;
  disabled?: boolean;
  finalFocus?: RefObject<HTMLElement | null>;
}) {
  const { list } = useModels(cloud ? 'cloud' : lead.agent);
  const { server } = useUi();
  return (
    <div data-row className="flex max-w-full flex-wrap gap-2">
      {!cloud && (
        <Select
          modal={false}
          disabled={props.disabled}
          value={lead.agent}
          onValueChange={(a) => {
            if (!a || a === lead.agent) return;
            if (standards[a]) onChange({ agent: a, model: standards[a] });
            else set({ dialog: { kind: 'settings', agent: a } });
          }}
        >
          <SelectTrigger aria-label="Agent for this task" className="pl-2.5">
            <AgentLogo agent={lead.agent} />
          </SelectTrigger>
          <SelectContent finalFocus={props.finalFocus}>
            {Object.keys(standards).map((a) => (
              <SelectItem key={a} value={a} className="py-1.5">
                <span className="flex items-center gap-2.5">
                  <AgentLogo agent={a} />
                  {server?.agents[a] ?? a}
                </span>
                {!standards[a] && <ItemNote>Set up its models</ItemNote>}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
      <ModelPicker
        role="Lead"
        value={lead.model}
        list={list}
        onChange={(model) => onChange({ agent: lead.agent, model })}
        className="flex flex-wrap"
        {...props}
      />
    </div>
  );
}
