import { useEffect, useRef, useState } from 'react';
import { encode } from 'uqr';
import { get, type PhoneAccess, post } from '@/api';
import { CopyButton } from '@/components/copy-code';
import { External } from '@/components/text';
import { Button, buttonVariants } from '@/components/ui/button';

/** Dark on white in every theme, because some cameras cannot read it the other way round. */
function Code({ text }: { text: string }) {
  const { data, size } = encode(text, { border: 3 });
  const dots = data.flatMap((row, y) => row.flatMap((on, x) => (on ? `M${x} ${y}h1v1h-1z` : []))).join('');
  return (
    <svg role="img" aria-label="QR code of the address" viewBox={`0 0 ${size} ${size}`} shapeRendering="crispEdges" className="size-44 shrink-0 rounded-2xl bg-white">
      <path d={dots} fill="black" />
    </svg>
  );
}

const RETRY_MS = 3000;
const link = 'text-foreground underline underline-offset-3';

/** Turns the page's private address on and off. Only on the computer itself. */
export function Phone() {
  const [now, setNow] = useState<PhoneAccess | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let gone = false;
    const load = () =>
      get<PhoneAccess>('/api/phone').then(
        // What Tailscale asked you to allow is known only from turning it on.
        (next) => !gone && setNow((was) => (was?.allow ? was : next)),
        (e: Error) => !gone && setError(e.message),
      );
    void load();
    addEventListener('focus', load); // you may have installed Tailscale or logged in meanwhile
    return () => {
      gone = true;
      removeEventListener('focus', load);
    };
  }, []);
  const turn = async (to: 'on' | 'off') => {
    setBusy(true);
    setError('');
    try {
      setNow(await post<PhoneAccess>(`/api/phone/${to}`, {}));
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  };
  const waits = !!now?.allow;
  const trying = useRef(false);
  useEffect(() => {
    if (!waits) return;
    let gone = false;
    const again = async () => {
      if (trying.current) return;
      trying.current = true;
      try {
        const next = await post<PhoneAccess>('/api/phone/on?again=true', {});
        if (!gone) setNow(next);
      } catch (e) {
        if (!gone) {
          setError((e as Error).message);
          setNow((was) => was && { ...was, allow: null });
        }
      }
      trying.current = false;
    };
    const timer = setInterval(() => void again(), RETRY_MS);
    addEventListener('focus', again); // you come back from allowing it
    return () => {
      gone = true;
      clearInterval(timer);
      removeEventListener('focus', again);
    };
  }, [waits]);
  const problem = error || now?.problem;
  return (
    <>
      <p className="text-sm text-muted-foreground">
        See your tasks, answer and approve on your phone. It works while this computer is on and awake. A closed laptop usually sleeps.
      </p>
      {!now && !error && <p role="status" className="text-sm text-muted-foreground">Checking this computer</p>}
      {now?.state === 'missing' && (
        <>
          <p className="text-sm">
            This uses Tailscale, a private network between your own devices. It is free for personal use. Install it on this computer and on your phone, and log in to the same account on both.
          </p>
          <External className={buttonVariants({ className: 'w-fit' })} href="https://tailscale.com/download">Get Tailscale</External>
        </>
      )}
      {now?.state === 'login' && <p className="text-sm">Open Tailscale on this computer and log in. Use the same account on your phone.</p>}
      {now?.state === 'ready' && !now.on && (
        <>
          {now.allow && (
            <p role="status" className="text-sm">
              Allow this once on the Tailscale page that opened. It then turns on by itself.{' '}
              <External className={link} href={now.allow}>Open the page again</External>
            </p>
          )}
          <Button className="w-fit" disabled={busy || waits} onClick={() => void turn('on')}>{waits ? 'Waiting for Tailscale' : busy ? 'Getting the address ready' : 'Turn on'}</Button>
        </>
      )}
      {now?.on && !now.secure && (
        <p role="status" className="text-sm">The address has no certificate yet, so your phone would show a warning. Try again in a minute.</p>
      )}
      {now?.on && now.address && (
        <>
          {now.secure && <div className="flex items-center gap-5 max-sm:flex-col max-sm:items-start">
            <Code text={now.address} />
            <div className="min-w-0 text-sm">
              <p>Connect your phone to Tailscale, then scan this with its camera.</p>
              <p className="mt-2 flex items-center gap-1">
                <span className="min-w-0 font-mono text-xs wrap-anywhere">{now.address}</span>
                <CopyButton text={now.address} label="Copy address" />
              </p>
              <p className="mt-2 text-muted-foreground wrap-anywhere">Only {now.login} can open it.</p>
            </div>
          </div>}
          <div className="flex gap-2">
            {!now.secure && <Button disabled={busy} onClick={() => void turn('on')}>Try again</Button>}
            <Button variant="outline" disabled={busy} onClick={() => void turn('off')}>Turn off</Button>
          </div>
        </>
      )}
      {problem && <p role="alert" className="text-sm text-bad wrap-anywhere">{problem}</p>}
    </>
  );
}
