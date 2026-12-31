import type { Push } from '@/api';
import { Icon } from '@/components/icons';
import { Md, Sub } from '@/components/text';

/** What you approve: the checks and the size of the change. */
export function PushFacts({ push }: { push: Push }) {
  const { checks, files, added, removed, commit, error, before_merge, local, repo, more, ruling } = push;
  return (
    <>
      <div className="mt-3.5 flex flex-wrap gap-x-5 gap-y-1 text-sm">
        {repo && <span className="font-label">Repository: {repo}</span>}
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
        <span>{commit}</span>
        {local && <span>Merges into local {local}</span>}
        {more && <span>More follows after this</span>}
      </div>
      {ruling && (
        <p className="mt-3.5 text-sm wrap-anywhere">
          <span className="font-label">Your automerge rule says {ruling.says}:</span> {ruling.why}
        </p>
      )}
      {before_merge && (
        <div className="mt-8">
          <Sub className="mb-1.5 text-sm/5 font-label">{local ? 'Do this before you approve' : 'Do this before merging'}</Sub>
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
