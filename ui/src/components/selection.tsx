import { type ReactNode, useEffect, useRef, useState } from 'react';
import type { Item } from '@/api';
import { Button } from '@/components/ui/button';
import { act, useUi } from '@/state';

interface Picked {
  text: string;
  x: number;
  y: number;
}

/** Highlight something an agent wrote to ask about it. The idea is from Beautiful UI's Selection
    Actions (beautifului.dev), and the question goes out as a normal follow-up. */
export function Selectable({ item, children }: { item: Item; children: ReactNode }) {
  const area = useRef<HTMLDivElement>(null);
  const [picked, setPicked] = useState<Picked | null>(null);
  const busy = useUi().busy.has(item.id);

  useEffect(() => {
    let dragging = false;
    const look = () => {
      const s = getSelection();
      const text = s?.toString().trim();
      if (dragging || !s?.rangeCount || !text || !area.current) return setPicked(null);
      const range = s.getRangeAt(0);
      if (!area.current.contains(range.commonAncestorContainer)) return setPicked(null);
      const box = range.getBoundingClientRect();
      const x = Math.min(Math.max(box.left + box.width / 2, 120), innerWidth - 120);
      setPicked({ text, x, y: Math.min(box.bottom + 8, innerHeight - 52) });
    };
    const down = (e: PointerEvent) => {
      dragging = !(e.target as Element).closest('[role=toolbar]');
    };
    const up = () => {
      dragging = false;
      setTimeout(look); // a click clears the selection after this event
    };
    const hide = () => setPicked(null);
    document.addEventListener('selectionchange', look);
    document.addEventListener('pointerdown', down);
    document.addEventListener('pointerup', up);
    document.addEventListener('pointercancel', up);
    document.addEventListener('scroll', hide, true);
    return () => {
      document.removeEventListener('selectionchange', look);
      document.removeEventListener('pointerdown', down);
      document.removeEventListener('pointerup', up);
      document.removeEventListener('pointercancel', up);
      document.removeEventListener('scroll', hide, true);
    };
  }, []);

  const finish = (run: (text: string) => void) => () => {
    if (!picked) return;
    getSelection()?.removeAllRanges();
    setPicked(null);
    run(picked.text);
  };
  return (
    <div ref={area}>
      {children}
      {picked && (
        <div
          role="toolbar"
          aria-label="Selected text"
          onMouseDown={(e) => e.preventDefault()} // keeps the selection
          style={{ left: picked.x, top: picked.y }}
          className="fixed z-20 flex -translate-x-1/2 gap-0.5 rounded-xl border bg-popover p-1 shadow-popover select-none"
        >
          <Button variant="ghost" disabled={busy} onClick={finish((text) => void act.explain(item, text))}>
            Explain
          </Button>
          <Button variant="ghost" onClick={finish((text) => act.quote(item, text))}>
            Ask about this
          </Button>
        </div>
      )}
    </div>
  );
}
