import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { External } from '@/components/text';
import { cn } from '@/lib/utils';
import { getUi, set, useUi } from '@/state';

/** An agent's mockup or picture. Give it its address as `key`, so an update never reloads it. */
export function Visual({ url, title, option = false }: { url: string; title: string; option?: boolean }) {
  return (
    <span className={cn('block w-full overflow-hidden rounded-lg border bg-background', option && 'pointer-events-none')}>
      {url.endsWith('.html') ? (
        <Frame url={url} title={title} option={option} />
      ) : (
        <img src={url} alt={title} className={cn('block w-full object-contain', option ? 'max-h-80' : 'max-h-150')} />
      )}
    </span>
  );
}

/** Lays the frame out as wide as its content needs, then scales it down to the space there is. */
function Frame({ url, title, option }: { url: string; title: string; option: boolean }) {
  const box = useRef<HTMLSpanElement>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const [room, setRoom] = useState(0);
  const { width, height } = useUi().sizes[url] ?? { width: 0, height: 160 };

  useLayoutEffect(() => {
    const el = box.current!;
    const measure = () => setRoom(el.clientWidth);
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  useEffect(() => {
    // The content is untrusted, so only clamped numbers are used.
    const reported = (e: MessageEvent) => {
      if (!frame.current || e.source !== frame.current.contentWindow) return;
      const w = Number(e.data?.cabanaWidth);
      const h = Number(e.data?.cabanaHeight);
      if (!w || !h) return;
      const { sizes } = getUi();
      // The first width stands. Content wider than its frame by a percentage would grow forever.
      set({ sizes: { ...sizes, [url]: { width: sizes[url]?.width ?? Math.min(w, 1600), height: h } } });
    };
    addEventListener('message', reported);
    return () => removeEventListener('message', reported);
  }, [url]);

  const wide = Math.max(room, option ? 220 : 0, width);
  const scale = room / wide || 1;
  const shown = Math.min(option ? 320 : 600, Math.max(40, height * scale));
  return (
    <span ref={box} className="block" style={{ height: Math.ceil(shown) }}>
      <iframe
        ref={frame}
        sandbox="allow-scripts"
        src={url}
        title={title}
        tabIndex={-1}
        className="block origin-top-left border-0"
        style={{ width: wide, height: shown / scale, transform: `scale(${scale})` }}
      />
    </span>
  );
}

export const Larger = ({ url, className }: { url: string; className?: string }) => (
  <External href={url} className={cn('py-1 text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground', className)}>
    Open larger
  </External>
);
