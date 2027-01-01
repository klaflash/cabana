import { Icon, type IconName } from '@/components/icons';
import { cn } from '@/lib/utils';

const TAG = {
  work: 'border-work/28 bg-work/11 [&_svg]:text-work',
  need: 'border-need/28 bg-need/11 [&_svg]:text-need',
  ok: 'border-ok/28 bg-ok/11 [&_svg]:text-ok',
  mute: 'border-dashed border-muted-foreground/50 text-muted-foreground',
};
const IN_TAG = 'flex h-6 items-center gap-1.75 rounded-lg px-1.25 transition-colors ease-out hover:bg-foreground/5';

/** Something that is set in a text box, like an option or a file. Without `onRemove` it only shows. */
export function OptionTag({
  tone,
  icon,
  label,
  about,
  title,
  cursor,
  onOpen,
  onRemove,
}: {
  tone: keyof typeof TAG;
  icon?: IconName;
  label: string;
  about?: string; // said before the label
  title?: string;
  cursor?: boolean; // the cursor is in front of it
  onOpen?: () => void;
  onRemove?: () => void;
}) {
  const inside = (
    <>
      {icon && <Icon name={icon} className="size-4" />}
      <span className="max-w-[26ch] truncate">{label}</span>
    </>
  );
  return (
    <span className={cn('relative flex h-7 max-w-full animate-appear items-center rounded-md border px-0.75 text-xs font-label', TAG[tone])}>
      {cursor && <span aria-hidden="true" data-cursor className="absolute -left-1.25 h-5 w-0.5 animate-caret bg-need motion-reduce:animate-none" />}
      {onOpen ? (
        <button type="button" title={title} aria-label={about && `${about}: ${label}`} onClick={onOpen} className={IN_TAG}>
          {inside}
        </button>
      ) : (
        <span title={title} className="flex h-6 items-center gap-1.75 px-1.25">
          {inside}
        </span>
      )}
      {onRemove && (
        <button type="button" aria-label={`Remove ${label}`} onClick={onRemove} className={cn(IN_TAG, 'shrink-0')}>
          <Icon name="clear" className="size-4" />
        </button>
      )}
    </span>
  );
}
