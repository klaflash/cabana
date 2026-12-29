import { useEffect, useState } from 'react';
import type { Link, ServerState } from '@/api';
import { Icon } from '@/components/icons';
import { Sketch } from '@/components/sketch';
import { Column, Empty, External, Title } from '@/components/text';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { age, projectOf } from '@/format';
import { cn } from '@/lib/utils';
import { pickLinksTab, say, useUi } from '@/state';

/** The note cabana gives the pull request it opens for a task. */
export const isPr = (l: { note: string }) => l.note === 'PR';

/** The site's own icon, asked of the site itself. A plain link icon stands in when it has none. */
function Favicon({ url }: { url: string }) {
  const [failed, setFailed] = useState(false);
  // GitHub's own icon is black, so it disappears on the dark theme.
  if (/^https?:\/\/(www\.)?github\.com(\/|$)/i.test(url)) return <Icon name="github" className="size-4 self-center" />;
  if (failed || !URL.canParse(url)) return <Icon name="link" tone="mute" className="size-4 self-center" />;
  return (
    <img
      src={new URL('/favicon.ico', url).href}
      alt=""
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
      className="size-4 shrink-0 self-center object-contain"
    />
  );
}

const address = (url: string) => url.replace(/^https?:\/\/(www\.)?/, '');

const LinkIcon = ({ url, note }: { url: string; note: string }) =>
  isPr({ note }) ? (
    <span role="img" aria-label="PR" title="PR" className="self-center">
      <Icon name="pr" className="size-4" />
    </span>
  ) : (
    <Favicon url={url} />
  );

/** A link on its task's page. */
export function LinkRow({ url, note }: { url: string; note: string }) {
  return (
    <div data-row className="group/link relative -mx-2 flex items-center gap-3 rounded-lg px-2 py-1.75 hover:bg-accent">
      {/* The link and its focus ring cover the row. The copy button sits above it. */}
      <External
        href={url}
        className="flex min-w-0 flex-1 items-baseline gap-3 after:absolute after:inset-0 after:rounded-lg focus-visible:outline-hidden focus-visible:after:inset-ring focus-visible:after:inset-ring-selection"
      >
        <LinkIcon url={url} note={note} />
        {note && !isPr({ note }) && <span className="truncate">{note}</span>}
        <span className={cn('flex-1 truncate', note && 'text-xs text-muted-foreground')}>{address(url)}</span>
      </External>
      <Copy url={url} />
    </div>
  );
}

/** A pull request's host, and its number the way that host writes it. The path tells, on your own server too. */
export function hostOf(url: string) {
  const [, kind, n] = /\/(pull|merge_requests)\/(\d+)/.exec(url) ?? [];
  if (kind === 'pull') return { icon: 'github', name: 'GitHub', number: `#${n}` } as const;
  if (kind) return { icon: 'gitlab', name: 'GitLab', number: `!${n}` } as const;
  return { icon: 'pr', name: 'PR', number: address(url) } as const;
}

/** What you would remember a link by. */
export const nameOf = (l: Link) => (isPr(l) ? l.name : l.note || address(l.url));

/** The host of a pull request, or the site of any other link. */
export function SiteIcon({ link: l }: { link: Link }) {
  if (!isPr(l)) return <Favicon url={l.url} />;
  const host = hostOf(l.url);
  return (
    <span role="img" aria-label={host.name} title={host.name}>
      <Icon name={host.icon} className="size-4" />
    </span>
  );
}

/** Copies an address, and names the one just copied for a moment. */
export function useCopy() {
  const [copied, setCopied] = useState<{ url: string }>(); // a new object, so that another click starts the time again
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(undefined), 1500);
    return () => clearTimeout(timer);
  }, [copied]);
  async function copy(url: string) {
    try {
      await navigator.clipboard.writeText(url);
      setCopied({ url });
    } catch {
      say('Could not copy the link');
    }
  }
  return { copied: copied?.url, copy };
}

/** Shows while you are on the row, in place of its age if it has one. Without a mouse, it is always there. */
function Copy({ url, stamp }: { url: string; stamp?: string }) {
  const { copied, copy } = useCopy();
  return (
    <span className="grid shrink-0 items-center justify-items-end *:[grid-area:1/1] [@media(hover:none)]:flex [@media(hover:none)]:gap-2">
      {stamp && (
        <span
          className={cn(
            'text-xs text-muted-foreground tabular-nums [@media(hover:hover)]:group-hover/link:opacity-0 [@media(hover:hover)]:group-has-focus-visible/link:opacity-0',
            copied && '[@media(hover:hover)]:opacity-0',
          )}
        >
          {age(stamp)}
        </span>
      )}
      <button
        type="button"
        aria-label={copied ? 'Copied' : 'Copy link'}
        title={copied ? 'Copied' : 'Copy link'}
        onClick={() => void copy(url)}
        className={cn(
          'relative z-1 -my-1.5 -mr-2 flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors ease-out hover:bg-field hover:text-foreground focus-visible:text-foreground',
          !copied &&
            '[@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover/link:opacity-100 [@media(hover:hover)]:group-has-focus-visible/link:opacity-100',
        )}
      >
        <Icon name={copied ? 'check' : 'copy'} className="size-4" />
      </button>
    </span>
  );
}

/** A link among those of all tasks. It leads with what you would remember it by. */
function FoundLink({ link: l }: { link: Link }) {
  const pr = isPr(l);
  const about = pr
    ? `${projectOf(l)} ${hostOf(l.url).number}`
    : [l.note && address(l.url), `${projectOf(l)} / ${l.name}`].filter(Boolean).join(' · ');
  return (
    <li data-row className="group/link relative flex items-center gap-2.5 rounded-lg px-4 py-1.5 transition-colors ease-out hover:bg-accent has-focus-visible:bg-[color-mix(in_srgb,var(--selection)_10%,var(--card))] max-sm:px-2">
      <SiteIcon link={l} />
      <div className="min-w-0 flex-1">
        {/* The link and its focus ring cover the row. The task number and copy button sit above it. */}
        <External
          href={l.url}
          className="block truncate text-sm font-book after:absolute after:inset-0 after:rounded-lg focus-visible:outline-hidden focus-visible:after:inset-ring focus-visible:after:inset-ring-selection"
        >
          {nameOf(l)}
        </External>
        <div className="flex gap-1 text-xs leading-[1.4] text-muted-foreground">
          <span className="truncate">{about}</span>
          <span className="shrink-0">
            ·{' '}
            <a
              href={`#task/${l.task}`}
              title={l.title}
              aria-label={`View task T${l.task}, ${l.name}`}
              className="relative z-1 tabular-nums underline-offset-3 transition-colors ease-out hover:text-foreground hover:underline focus-visible:text-foreground"
            >
              T{l.task}
            </a>
          </span>
        </div>
      </div>
      <Copy url={l.url} stamp={l.created_at} />
    </li>
  );
}

export function LinksPage({ state }: { state: ServerState }) {
  const { linksTab } = useUi();
  if (!state.links.length) {
    return (
      <Empty>
        <Sketch scene="links" />
        <Title serif>Links</Title>
        <p className="mt-2 text-muted-foreground">No links yet. Add one on a task page.</p>
      </Empty>
    );
  }
  const tabs = [
    { id: 'prs', name: 'Pull requests', links: state.links.filter(isPr) },
    { id: 'context', name: 'Context', links: state.links.filter((l) => !isPr(l)) },
  ];
  // Your tab, unless only the other one has something to show.
  const mine = tabs.find((t) => t.id === linksTab) ?? tabs[0];
  const shown = mine.links.length ? mine : (tabs.find((t) => t.links.length) ?? mine);
  return (
    <Column>
      <div className="mb-5">
        <Title>Links</Title>
      </div>
      <Tabs
        value={shown.id}
        onValueChange={pickLinksTab}
        className="rounded-4xl border border-card-border bg-card"
      >
        <TabsList className="px-6 max-sm:px-4">
          {tabs.map((t) => (
            <TabsTrigger key={t.id} value={t.id} disabled={!t.links.length} className="transition-colors ease-out">
              {t.name} <span className="font-normal text-muted-foreground tabular-nums">{t.links.length}</span>
            </TabsTrigger>
          ))}
        </TabsList>
        {tabs.map((t) => (
          <TabsContent key={t.id} value={t.id}>
            <ul className="p-2">
              {t.links.map((l) => (
                <FoundLink key={l.id} link={l} />
              ))}
            </ul>
          </TabsContent>
        ))}
      </Tabs>
    </Column>
  );
}
