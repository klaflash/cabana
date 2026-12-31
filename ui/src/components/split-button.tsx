import type { ComponentProps } from 'react';
import { Icon, type IconName } from '@/components/icons';
import { cn } from '@/lib/utils';

/** A button in the row under the text. */
export const Tool = ({ className, ...props }: ComponentProps<'button'>) => (
  <button
    type="button"
    className={cn(
      'flex h-8 items-center justify-center gap-1.25 rounded-lg px-1.5 text-xs font-label whitespace-nowrap transition-colors ease-out hover:bg-field aria-expanded:bg-field',
      className,
    )}
    {...props}
  />
);

export const PRIMARY =
  'flex h-8.5 items-center justify-center gap-1.75 bg-foreground text-xs font-semibold whitespace-nowrap text-background transition-colors ease-out hover:bg-white';

/** What the arrow opens. */
interface Menu {
  id: string;
  label: string; // of the arrow
  icon?: IconName;
  text: string; // of what it offers
  onClick: () => void;
  off?: boolean; // the arrow cannot be clicked either
}

/** The main button, with the other thing it can do behind an arrow. Without a menu it is alone. */
export function SplitButton({
  label,
  icon,
  disabled,
  onClick,
  menu,
  at,
  onAt,
  onEscape,
}: {
  label: string;
  icon?: IconName;
  disabled: boolean;
  onClick: () => void;
  menu?: Menu;
  at?: 'above' | 'below'; // where the menu is open
  onAt: (to?: 'above' | 'below') => void;
  onEscape: () => void;
}) {
  return (
    <div data-actions className="relative flex shrink-0">
      <button
        type="button"
        disabled={disabled}
        onClick={onClick}
        className={cn(
          PRIMARY,
          'peer min-w-26.25 rounded-lg px-3 disabled:bg-field disabled:text-muted-foreground max-sm:min-w-0 max-sm:px-2.25',
          menu && 'rounded-r-none',
        )}
      >
        {label}
        {icon && <Icon name={icon} className="size-4" />}
      </button>
      {menu && (
        <button
          type="button"
          disabled={menu.off}
          aria-label={menu.label}
          aria-expanded={!!at}
          aria-controls={menu.id}
          onClick={(e) => {
            // Above the button, unless the window ends there.
            const room = e.currentTarget.getBoundingClientRect().top;
            onAt(at ? undefined : room < 52 ? 'below' : 'above');
          }}
          className={cn(
            PRIMARY,
            'w-8 rounded-r-lg border-l border-black/20',
            menu.off
              ? 'disabled:bg-field disabled:text-muted-foreground'
              : 'peer-disabled:bg-input peer-disabled:text-foreground hover:inset-shadow-[0_0_0_20px_#0002] aria-expanded:inset-shadow-[0_0_0_20px_#0002]',
          )}
        >
          <Icon name="down" className="size-4" />
        </button>
      )}
      {menu && at && (
        <div
          id={menu.id}
          className={cn(
            'absolute right-0 z-2 min-w-full rounded-xl border border-input bg-popover p-1 shadow-popover',
            at === 'above' ? 'bottom-[calc(100%+6px)]' : 'top-[calc(100%+6px)]',
          )}
        >
          <Tool
            autoFocus
            onClick={menu.onClick}
            onBlur={() => onAt(undefined)}
            onKeyDown={(e) => {
              if (e.key !== 'Escape') return;
              e.stopPropagation(); // only this closes
              onEscape();
            }}
            className="w-full justify-start gap-1.75 px-2.25 focus-visible:bg-field focus-visible:outline-none"
          >
            {menu.icon && <Icon name={menu.icon} className="size-4" />}
            {menu.text}
          </Tool>
        </div>
      )}
    </div>
  );
}
