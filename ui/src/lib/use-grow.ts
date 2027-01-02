import { type RefObject, useLayoutEffect } from 'react';

/** Makes a text box as high as its text in browsers that cannot do it with CSS, such as Safari before 26.2.
    There its first lines would scroll away. `scroller` is its parent if that scrolls instead of the box. */
export function useGrow(box: RefObject<HTMLTextAreaElement | null>, on: boolean, changes: unknown[], scroller: 'box' | 'parent' = 'box') {
  useLayoutEffect(() => {
    if (CSS.supports('field-sizing', 'content')) return;
    const fit = () => {
      const t = box.current;
      if (!t) return;
      if (!on) {
        t.style.height = '';
        return;
      }
      const parent = t.parentElement!;
      const view = scroller === 'box' ? t : parent;
      const top = view.scrollTop;
      parent.style.minHeight = `${parent.offsetHeight}px`; // else the page could jump while the box is measured
      t.style.height = '0';
      t.style.height = `${t.scrollHeight}px`;
      parent.style.minHeight = '';
      view.scrollTop = document.activeElement === t && t.selectionEnd === t.value.length ? view.scrollHeight : top;
    };
    fit();
    window.addEventListener('resize', fit);
    return () => window.removeEventListener('resize', fit);
  }, [on, ...changes]);
}
