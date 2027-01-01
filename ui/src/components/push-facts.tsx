import type { Push } from '@/api';
import { labelOf } from '@/format';
import { useUi } from '@/state';
import { CodeBlock } from '@/components/copy-code';
import { Chevron, Icon } from '@/components/icons';
import { Proof } from '@/components/proof';
import { Md, Sub } from '@/components/text';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';

export function Checks({ push: { checks, testing, failed_before, steps_checked, skipped, files, added, removed, partial } }: { push: Push }) {
  const passed = [...checks, ...steps_checked];
  return (
    <>
      {testing && (
        <span className="flex items-center gap-1.5">
          <Icon name="work" tone="work" />
          {testing === 'running' ? 'Tests running' : 'Tests waiting for their turn'}
        </span>
      )}
      {failed_before.length > 0 && (
        <span className="flex items-center gap-1.5 text-need">
          <Icon name="bad" tone="need" />
          {failed_before.length === 1 ? '1 test fails' : `${failed_before.length} tests fail`}, also without this change
        </span>
      )}
      {passed.map((c, n) => (
        <span key={n} className="flex items-center gap-1.5">
          <Icon name="ok" tone="ok" />
          {c} passed
        </span>
      ))}
      {skipped.map((c) => (
        <span key={c} className="flex items-center gap-1.5 text-need">
          <Icon name="bad" tone="need" />
          {c} skipped
        </span>
      ))}
      {!passed.length && !testing && !failed_before.length && (
        <span className="flex items-center gap-1.5">
          <Icon name="bad" tone="bad" />
          No tests configured
        </span>
      )}
      <span>{`${partial ? 'At least ' : ''}${files} ${files === 1 ? 'file' : 'files'}, +${added} −${removed}`}</span>
    </>
  );
}

const FEW = 5; // changed tests shown

function Tests({ says, paths }: { says: string; paths: string[] }) {
  if (!paths.length) return null;
  return (
    <div className="mt-8">
      <Sub className="mb-1.5 text-sm/5 font-label">{says}</Sub>
      <div className="font-mono text-xs">
        {paths.slice(0, FEW).map((path) => (
          <div key={path} className="wrap-anywhere">{path}</div>
        ))}
        {paths.length > FEW && <div>and {paths.length - FEW} more</div>}
      </div>
    </div>
  );
}

/** On the task page the checks sit next to Merge and the commit is in the task menu. */
export function PushFacts({ push, review = false }: { push: Push; review?: boolean }) {
  const { commit, error, before_merge, description_extra, local, repo, more, ruling, review_reason, approved_as, proof, tests_changed: tests, pipeline_changed: pipeline = [], lost } = push;
  const { server } = useUi();
  return (
    <>
      {approved_as && (
        <p className="mt-3.5 text-sm">You approved Q{approved_as}. This adds a conflict fix.</p>
      )}
      {lost && (
        <p className="mt-3.5 text-sm">
          Sending this back turned automerge off for {server ? labelOf(server, lost.workflow) : lost.workflow} in {lost.project}.
        </p>
      )}
      {review && review_reason && (
        <div className="mt-8">
          <Sub className="mb-1.5 text-sm/5 font-label">Reason for review</Sub>
          <p className="max-w-reading font-serif text-read wrap-anywhere">{review_reason}</p>
        </div>
      )}
      {(!review || repo || more) && (
        <div className="mt-3.5 flex flex-wrap gap-x-5 gap-y-1 text-sm">
          {repo && <span className="font-label">Repository: {repo}</span>}
          {!review && <Checks push={push} />}
          {!review && <span>{commit}</span>}
          {!review && local && <span>Merges into local {local}</span>}
          {more && <span>More follows after this</span>}
        </div>
      )}
      {!review && ruling && (
        <p className="mt-3.5 text-sm wrap-anywhere">
          <span className="font-label">Your automerge rule says {ruling.says}:</span> {ruling.why}
        </p>
      )}
      {proof && <Proof proof={proof} />}
      <Tests says="Fails also without this change" paths={push.failed_before} />
      <Tests says="Passed only on a second try" paths={push.flaky} />
      <Tests says="Tests changed" paths={tests} />
      <Tests says="Changes the pipeline that checks it" paths={pipeline} />
      {before_merge && (
        <div className="mt-8">
          <Sub className="mb-1.5 text-sm/5 font-label">{local && !review ? 'Do this before you approve' : 'Do this before merging'}</Sub>
          <Md html={before_merge} />
        </div>
      )}
      {description_extra && (
        <Collapsible className="mt-8">
          <CollapsibleTrigger className="group flex items-center gap-2 rounded-lg text-left text-sm/5 font-label text-muted-foreground">
            <Chevron />
            {local ? 'Also in the commit message' : 'Also in the description'}
          </CollapsibleTrigger>
          <CollapsibleContent className="max-w-reading pt-1.5 pl-6 text-sm wrap-anywhere whitespace-pre-wrap">
            {description_extra}
          </CollapsibleContent>
        </Collapsible>
      )}
      {error && (
        <CodeBlock text={error} label="Copy error" className="mt-3.5 rounded-lg border bg-background py-2.5 pr-1 pl-3" />
      )}
    </>
  );
}
