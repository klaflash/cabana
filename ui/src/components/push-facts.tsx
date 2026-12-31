import type { Push } from '@/api';
import { Icon } from '@/components/icons';
import { Proof } from '@/components/proof';
import { Md, Sub } from '@/components/text';

export function Checks({ push: { checks, files, added, removed } }: { push: Push }) {
  return (
    <>
      {checks.map((c) => (
        <span key={c} className="flex items-center gap-1.5">
          <Icon name="ok" tone="ok" />
          {c} passed
        </span>
      ))}
      {!checks.length && (
        <span className="flex items-center gap-1.5">
          <Icon name="bad" tone="bad" />
          No tests configured
        </span>
      )}
      <span>{`${files} ${files === 1 ? 'file' : 'files'}, +${added} −${removed}`}</span>
    </>
  );
}

/** On the task page the checks sit next to Merge and the commit is in the task menu. */
export function PushFacts({ push, review = false }: { push: Push; review?: boolean }) {
  const { commit, error, before_merge, local, repo, more, ruling, review_reason, proof } = push;
  return (
    <>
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
      {before_merge && (
        <div className="mt-8">
          <Sub className="mb-1.5 text-sm/5 font-label">{local && !review ? 'Do this before you approve' : 'Do this before merging'}</Sub>
          <Md html={before_merge} />
        </div>
      )}
      {error && (
        <pre className="mt-3.5 rounded-lg border bg-background px-3 py-2.5 font-mono text-xs wrap-anywhere whitespace-pre-wrap">
          {error}
        </pre>
      )}
    </>
  );
}
