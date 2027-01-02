import { type ClipboardEvent, type DragEvent, type RefObject, useState } from 'react';
import { type Added, elsewhere } from '@/api';
import { Icon } from '@/components/icons';
import { OptionTag } from '@/components/option-tag';
import { Tool } from '@/components/split-button';
import { filesIn } from '@/format';
import { addingTo, files, filesOf, type Key, say, useUi } from '@/state';

export const NOT_IN_CLOUD = 'A task in the cloud cannot read files on this computer.';
const KINDS = { image: 'Image', file: 'File', folder: 'Folder' };

export const fileTag = (f: Added) =>
  ({ tone: 'work', icon: f.kind, label: f.name, title: f.path, about: KINDS[f.kind] }) as const;

/** The lines of a pasted text, if each can be a path on this computer. */
function pathsIn(text: string): string[] | undefined {
  const lines = text.split('\n').map((x) => x.trim()).filter(Boolean);
  return lines.length && lines.every((x) => /^(['"]?(~|\/[^/\s]+)\/|file:\/\/)/.test(x)) ? lines : undefined;
}

/** Lets a text box take files that you paste, drop or pick. `off` says why it cannot. */
export function useFiles(key: Key, box: RefObject<HTMLTextAreaElement | null>, off?: string) {
  const [over, setOver] = useState(false); // files are dragged over it
  const adding = useUi().busy.has(addingTo(key));

  async function pick() {
    if (!adding) await files.pick(key);
    box.current?.focus();
  }

  /** The browser does not say where a folder is, so that needs the picker. */
  function take(from: DataTransfer) {
    if (off) return say(off);
    const all = [...from.items].filter((i) => i.kind === 'file');
    const isFolder = (i: DataTransferItem) => !!i.webkitGetAsEntry()?.isDirectory;
    if (all.some(isFolder)) say('The browser does not say where that folder is', { label: 'Choose it', run: () => void pick() });
    files.copy(key, all.filter((i) => !isFolder(i)).flatMap((i) => i.getAsFile() ?? []));
  }

  function onPaste(e: ClipboardEvent<HTMLTextAreaElement>) {
    const data = e.clipboardData;
    const said = data.getData('text/plain');
    // Office apps add a picture of the text they copy.
    if (data.types.includes('Files') && !(said && data.types.includes('text/html'))) {
      e.preventDefault();
      return take(data);
    }
    const paths = off || elsewhere ? undefined : pathsIn(said);
    if (!paths) return;
    e.preventDefault();
    void files.find(key, paths).then((found) => {
      if (found) return;
      box.current?.focus();
      document.execCommand('insertText', false, said); // keeps undo, and it is then read like any text
    });
  }

  const has = (e: DragEvent) => e.dataTransfer.types.includes('Files');
  const drop = {
    onDragOver(e: DragEvent) {
      if (!has(e)) return;
      e.preventDefault(); // else the browser opens the file
      setOver(!off);
    },
    onDragLeave(e: DragEvent) {
      if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false);
    },
    onDrop(e: DragEvent) {
      if (!has(e)) return;
      e.preventDefault();
      setOver(false);
      take(e.dataTransfer);
      box.current?.focus();
    },
  };
  return { over, pick, onPaste, drop };
}

/** Opens the picker. Up and Down pass over it. */
export function Attach({ of, onClick }: { of: Key; onClick: () => void }) {
  const label = elsewhere ? 'Add files' : 'Add files or folders';
  return (
    <Tool data-attach title={label} aria-label={label} disabled={useUi().busy.has(addingTo(of))} onClick={onClick}>
      <Icon name="attach" className="size-4" />
    </Tool>
  );
}

/** The files in a text box, which you can still remove. */
export function FileTags({ of, box, className }: { of: Key; box: RefObject<HTMLTextAreaElement | null>; className?: string }) {
  useUi();
  const list = filesOf(of);
  if (!list.length) return null;
  const toText = () => box.current?.focus();
  return (
    <div data-row className={className}>
      {list.map((f) => (
        <OptionTag
          key={f.path}
          {...fileTag(f)}
          onOpen={toText}
          onRemove={() => {
            files.remove(of, f.path);
            toText();
          }}
        />
      ))}
    </div>
  );
}

/** What you wrote, with its files as tags. */
export function Written({ text }: { text: string }) {
  const said = filesIn(text);
  return (
    <>
      {said.text}
      {said.files.length > 0 && (
        <span className="my-1 flex flex-wrap gap-1.5 whitespace-normal">
          {said.files.map((f) => (
            <OptionTag key={f.path} {...fileTag(f)} />
          ))}
        </span>
      )}
    </>
  );
}
