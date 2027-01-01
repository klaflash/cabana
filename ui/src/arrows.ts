// The arrow keys move through the whole page, and Enter does what a click does. Up and Down go through
// a page from top to bottom. An element with `data-row` counts as one place there, and Left and Right
// move inside it. Only Left and Right cross between the sidebar and the page.

import { flushSync } from 'react-dom';
import { act, byId, getUi, keyOf, onQueue, set, shownOf, taskId } from '@/state';

type Way = -1 | 1;

const DIALOG = '[data-slot=dialog-content]';
const SECTIONS = `${DIALOG} nav`; // the left side of the settings
const RADIO = '[data-slot=radio-group-item]';
const CARD = 'section[id^=item]';
const GAP = 12; // between what has focus and the edge

let keyed = false; // the last thing you used was a key, not the mouse
let last: HTMLElement | null = null; // where you were on the page
let card: string | null = null; // the card you were in

const isText = (el: Element): el is HTMLInputElement | HTMLTextAreaElement => el.matches('input, textarea');
const cardOf = (el: Element) => el.closest<HTMLElement>(CARD);

/** Everything you can go to, from top to bottom. */
const stopsIn = (root: Element) =>
  [...root.querySelectorAll<HTMLElement>('a[href], button, input, textarea, [role=radio]')].filter(
    (el) =>
      !el.matches(':disabled, [aria-disabled=true], [data-disabled]') &&
      (el.tabIndex >= 0 || el.matches(RADIO)) &&
      !el.closest('[aria-hidden=true]') &&
      el.checkVisibility({ visibilityProperty: true }),
  );

/** The part of the page that Up and Down stay in. */
function zoneOf(el: Element) {
  const dialog = el.closest(DIALOG);
  const sections = dialog && document.querySelector(SECTIONS);
  if (dialog && !sections?.contains(el)) return stopsIn(dialog).filter((x) => !x.closest('nav, header'));
  if (sections) return stopsIn(sections);
  const side = byId('side')!;
  return side.contains(el) ? stopsIn(side) : pageStops();
}
const pageStops = () => stopsIn(byId('main')!).filter((el) => !el.closest('header'));

/** The outermost row, because a picker with two parts can be in a row of buttons. */
function rowOf(el: Element): Element | null {
  let row = null;
  for (let at = el.closest('[data-row]'); at; at = at.parentElement?.closest('[data-row]') ?? null) row = at;
  return row;
}

/** Where you land in a row: the main button, or what is picked. */
function entry(el: HTMLElement, stops: HTMLElement[]): HTMLElement {
  const row = rowOf(el);
  const inside = row ? stops.filter((x) => row.contains(x)) : [];
  return (
    inside.find((x) => x.matches('[data-main], [type=submit]')) ??
    inside.find((x) => x.matches('[aria-pressed=true], [aria-selected=true], [aria-checked=true]')) ??
    inside[0] ??
    el
  );
}

const optionOf = (el: Element) => el.closest<HTMLElement>('[data-option]');

/** Beside each other, not above each other. */
function level(a: Element, b: Element): boolean {
  const [p, q] = [a.getBoundingClientRect(), b.getBoundingClientRect()];
  return p.top < q.bottom && q.top < p.bottom;
}

/** Options can be side by side. Up and Down then pass over the ones beside yours, and keep the column. */
function column(from: HTMLElement, to: HTMLElement, stops: HTMLElement[]): HTMLElement {
  const [mine, next] = [optionOf(from), optionOf(to)];
  if (!next || mine === next) return to;
  const line = stops.filter((x) => x.dataset.option && level(x, next));
  const left = (x: Element) => x.getBoundingClientRect().left;
  return (mine && line.find((x) => Math.abs(left(x) - left(mine)) < 2)) ?? line[0] ?? to;
}

// ---------- scrolling ----------

function scrollerOf(el: Element | null): HTMLElement | null {
  for (let at = el?.parentElement; at; at = at.parentElement) {
    if (at.scrollHeight > at.clientHeight && /auto|scroll/.test(getComputedStyle(at).overflowY)) return at;
  }
  return null;
}

/** What you can see of it, without what is under the search bar. */
function viewOf(box: HTMLElement) {
  const { top, bottom } = box.getBoundingClientRect();
  return { top: box.id === 'main' ? box.querySelector('header')!.getBoundingClientRect().bottom : top, bottom };
}

/** How far to scroll until all of it shows. Its top counts first. */
function hiddenBy(el: Element, box: HTMLElement): number {
  const [at, view] = [el.getBoundingClientRect(), viewOf(box)];
  const above = at.top - GAP - view.top;
  return above < 0 ? above : Math.min(above, Math.max(0, at.bottom + GAP - view.bottom));
}

const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const stepOf = (box: HTMLElement) => Math.max(120, (viewOf(box).bottom - viewOf(box).top) * 0.4);
const scroll = (box: HTMLElement, way: Way) =>
  box.scrollBy({ top: way * stepOf(box), behavior: calm() ? 'auto' : 'smooth' });

// ---------- moving ----------

function focus(el: HTMLElement): void {
  const id = Number(el.dataset.title);
  // As with J and K, the card you go to opens.
  if (id && getUi().open !== id) flushSync(() => set({ open: id }));
  el.focus({ preventScroll: true });
  if (el instanceof HTMLTextAreaElement) el.setSelectionRange(el.value.length, el.value.length);
  const box = scrollerOf(el);
  if (box) box.scrollBy(0, hiddenBy(el, box));
}

function vertical(from: HTMLElement | null, way: Way): void {
  const dialog = document.querySelector<HTMLElement>(DIALOG);
  const stops = from ? zoneOf(from) : dialog ? zoneOf(dialog) : pageStops();
  let to: HTMLElement | undefined;
  if (from) {
    const row = rowOf(from);
    const mine = optionOf(from);
    const passes = (x: HTMLElement) => mine && optionOf(x) && optionOf(x) !== mine && level(optionOf(x)!, mine);
    const rest = way > 0 ? stops.slice(stops.indexOf(from) + 1) : stops.slice(0, stops.indexOf(from)).reverse();
    // The task link and menu above the title are only on the way up. A text box's paperclip needs Tab.
    to = rest.find((x) => !row?.contains(x) && !(way > 0 && x.matches('[data-up]')) && !x.matches('[data-attach]') && !passes(x));
    to &&= column(from, entry(to, stops), stops);
  } else {
    to = home(stops);
  }
  // The ends of the sidebar are the end, and the page behind it stays where it is.
  const box = scrollerOf(to ?? from ?? stops[0] ?? null) ?? (dialog || (from && byId('side')!.contains(from)) ? null : byId('main'));
  // Long text comes first, so you do not jump over it.
  if (box && (!to || way * hiddenBy(to, box) > stepOf(box))) scroll(box, way);
  else if (to) focus(to);
}

/** Where you start on a page: the open card, or the first thing in view. */
function home(stops = pageStops()): HTMLElement | undefined {
  const { open } = getUi();
  const titles = onQueue() ? stops.filter((x) => x.dataset.title) : [];
  const title = titles.find((x) => Number(x.dataset.title) === open) ?? titles[0];
  if (title) return title;
  const box = byId('main')!;
  const to = stops.find((x) => !x.matches('[data-up]') && x.getBoundingClientRect().top >= viewOf(box).top) ?? stops[0];
  return to && entry(to, stops);
}

export function toSidebar(): void {
  if (getUi().dialog) return;
  flushSync(() => set({ menu: true })); // only a narrow window hides it
  const stops = stopsIn(byId('side')!);
  const to = stops.find((x) => x.matches('[aria-current]')) ?? stops[0];
  if (to) focus(to);
}

/** While the sidebar covers the page, wrap at the ends and let the browser handle the rest. */
export function tabInSidebar(e: KeyboardEvent): void {
  const stops = stopsIn(byId('side')!);
  const from = e.target as HTMLElement;
  if (stops.includes(from) && from !== (e.shiftKey ? stops[0] : stops.at(-1))) return;
  e.preventDefault();
  const to = e.shiftKey ? stops.at(-1) : stops[0];
  if (to) focus(to);
}

function toPage(): void {
  set({ menu: false });
  const stops = pageStops();
  const to = last && stops.includes(last) ? last : home(stops);
  if (to) focus(to);
  else (document.activeElement as HTMLElement | null)?.blur(); // nothing here, and the sidebar closes
}

/** The next place in the same row, or the option beside this one. */
function beside(el: HTMLElement, way: Way): HTMLElement | undefined {
  let stops = zoneOf(el);
  // From a link in an option, to the same link in the next.
  if (optionOf(el)) stops = stops.filter((x) => optionOf(x) && !!x.dataset.option === !!el.dataset.option && level(x, el));
  const to = stops[stops.indexOf(el) + way];
  if (!to || optionOf(el)) return to;
  return rowOf(el)?.contains(to) ? to : undefined;
}

/** The arrows of the card you are in, or of the open one, if it has several questions. */
function pagerOf(from: HTMLElement | null): HTMLElement | null {
  if (getUi().dialog) return null;
  const card = from ? from.closest(`${CARD}, [data-past]`) : byId('main')!.querySelector(`${CARD}:has([data-pager])`);
  return card?.querySelector<HTMLElement>('[data-pager]') ?? null;
}

/** Goes to the question before or after this one. False at the ends, where the keys move on. */
function turned(from: HTMLElement | null, way: Way): boolean {
  const button = pagerOf(from)?.querySelector<HTMLElement>(`[data-turn="${way}"]:not([aria-disabled=true])`);
  button?.click();
  return !!button;
}

function sideways(from: HTMLElement | null, way: Way): void {
  if (turned(from, way)) return;
  if (!from) {
    if (way < 0) toSidebar();
    else if (!getUi().dialog) toPage();
    return;
  }
  const sections = document.querySelector(SECTIONS);
  if (sections?.contains(from)) {
    const to = way > 0 && zoneOf(from.closest(DIALOG)!)[0];
    if (to) focus(to);
    return;
  }
  const inCard = way > 0 && cardOf(from);
  const main = inCard && stopsIn(inCard).find((x) => x.matches('[data-main]'));
  const to = (optionOf(from) && beside(from, way)) || main || beside(from, way);
  if (to) return focus(to);
  if (sections && way < 0) return focus(stopsIn(sections).find((x) => x.matches('[aria-current]'))!);
  if (byId('side')!.contains(from)) {
    if (way > 0) toPage();
  } else if (way < 0) toSidebar();
}

/** The buttons of the open search bar. Its text has its own keys. */
function inBar(from: HTMLElement, key: string): boolean {
  const form = from.closest('form')!;
  const text = byId('bar') as HTMLTextAreaElement | null;
  if (from === text) {
    const end = text.selectionStart === text.selectionEnd && text.selectionEnd === text.value.length;
    if (key !== 'ArrowRight' || !end) return false;
  } else if (isText(from)) return false;
  if (key === 'ArrowUp' || key === 'ArrowDown') {
    text?.focus();
    return true;
  }
  const stops = stopsIn(form);
  stops[stops.indexOf(from) + (key === 'ArrowRight' ? 1 : -1)]?.focus();
  return true;
}

/** True if the text still needs this key for its cursor. */
function typing(el: HTMLElement, key: string): boolean {
  if (!isText(el) || el.matches('[type=radio], [type=checkbox]')) return false;
  if (el instanceof HTMLInputElement) return key === 'ArrowLeft' || key === 'ArrowRight';
  if (key === 'ArrowLeft' || key === 'ArrowRight') {
    if (!el.value && pagerOf(el)) return false;
    if (key === 'ArrowRight') return true;
  }
  const at = key === 'ArrowDown' ? el.value.length : 0;
  return el.selectionStart !== at || el.selectionEnd !== at;
}

/** Enter on an option picks it and goes to the button that sends it. */
function pickOption(el: HTMLElement): boolean {
  const { server, picks } = getUi();
  const card = server?.items.find((i) => `item${i.id}` === cardOf(el)?.id);
  const item = card && shownOf(card);
  const key = el.dataset.option;
  if (!item || !key || picks[keyOf(item)] === key) return false; // Enter on your pick sends it
  flushSync(() => act.pick(item, key));
  const main = cardOf(el)!.querySelector<HTMLButtonElement>('[data-main]:not(:disabled)');
  if (main) focus(main);
  return true;
}

function onKey(e: KeyboardEvent): void {
  keyed = true;
  if (e.isComposing || e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
  const el = e.target as HTMLElement;
  // From the counters beside the search bar, you start on the page.
  const counters = el.closest('#main header') && !el.closest('form');
  const from = el === document.body || el.matches(DIALOG) || counters ? null : el;
  const done = () => {
    e.preventDefault();
    e.stopPropagation(); // or the component under it moves too
  };
  if (e.key === 'Enter' && from) {
    if (e.repeat && from.matches('[data-main]')) return done(); // holding it must not approve
    if (from.matches(RADIO)) {
      from.click();
      done();
    } else if (pickOption(from)) done();
    return;
  }
  if (!/^Arrow(Up|Down|Left|Right)$/.test(e.key) || !getUi().server) return;
  // An open menu has its own arrow keys.
  if (from?.closest('[data-slot=select-content], [data-slot=combobox-content], [role=menu]')) return;
  if (from?.matches('[aria-haspopup][aria-expanded=true]')) return;
  if (getUi().dialog?.kind === 'bar') {
    if (from?.closest('form') && inBar(from, e.key)) done();
    return;
  }
  if (from && typing(from, e.key)) return;
  const way = e.key === 'ArrowDown' || e.key === 'ArrowRight' ? 1 : -1;
  const across = e.key === 'ArrowLeft' || e.key === 'ArrowRight';
  // The tabs move by themselves, except out of the first one.
  if (across && from?.matches('[role=tab]')) {
    const first = from.parentElement!.querySelector('[role=tab]:not([data-disabled])');
    if (way > 0 || from !== first) return;
  }
  done();
  if (across) sideways(from, way);
  else vertical(from, way);
}

/** After you open a page. Enter in the sidebar goes to the first card of the queue. Without one, and on
    Completed and Links, you stay in the sidebar, so Down goes on from there. */
function arrive(): void {
  last = null;
  const at = document.activeElement as HTMLElement | null;
  const first = onQueue() ? getUi().server?.items[0] : undefined;
  const inSidebar = keyed && !!at?.closest('#side');
  // In a narrow window the sidebar has closed.
  if (at && inSidebar && !first && !taskId() && at.checkVisibility({ visibilityProperty: true })) return;
  at?.blur(); // so option keys and Enter act on the new page, not on the link
  if (!inSidebar || !first) return;
  flushSync(() => set({ open: first.id }));
  const to = home();
  if (to) focus(to);
}

/** When the card you were in is gone, you go to the title of the next, so a second Enter answers nothing. */
export function followCard(): void {
  if (!keyed || !card || byId(card) || document.activeElement !== document.body || getUi().dialog) return;
  card = null;
  const to = onQueue() && pageStops().find((x) => Number(x.dataset.title) === getUi().open);
  if (to) focus(to);
}

/** Call it after the page's own listeners, so an address has already changed. */
export function listenToArrows(): () => void {
  const off = new AbortController();
  const { signal } = off;
  document.addEventListener('keydown', onKey, { capture: true, signal });
  document.addEventListener('pointerdown', () => (keyed = false), { capture: true, signal });
  document.addEventListener(
    'focusin',
    (e) => {
      const el = e.target as HTMLElement;
      if (el.closest('#main') && !el.closest('header')) last = el;
      card = cardOf(el)?.id ?? null;
    },
    { signal },
  );
  document.addEventListener(
    'click',
    (e) => {
      const link = (e.target as Element).closest<HTMLAnchorElement>('#side a[href^="#"]');
      // The page you are on already sends no hashchange.
      if (link && link.hash === location.hash && !e.detail) arrive();
    },
    { signal },
  );
  addEventListener('hashchange', arrive, { signal });
  return () => off.abort();
}
