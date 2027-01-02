import { Combobox as ComboboxPrimitive } from '@base-ui/react/combobox';
import type { ReactNode } from 'react';
import { Icon } from '@/components/icons';
import { ITEM, POPUP, TRIGGER } from '@/components/ui/select';
import { cn } from '@/lib/utils';

/** A select with a search box, for long lists. */
const Combobox = ComboboxPrimitive.Root;

function ComboboxTrigger({ className, children, ...props }: ComboboxPrimitive.Trigger.Props) {
  return (
    <ComboboxPrimitive.Trigger data-slot="combobox-trigger" className={cn(TRIGGER, className)} {...props}>
      <span className="flex-1 truncate text-left">{children}</span>
      <Icon name="chevron" tone="mute" className="size-3.5 rotate-90" />
    </ComboboxPrimitive.Trigger>
  );
}

function ComboboxContent({
  className,
  label,
  placeholder = 'Search',
  empty,
  footer,
  children,
  ...props
}: Omit<ComboboxPrimitive.Popup.Props, 'children'> & {
  label: string;
  placeholder?: string;
  empty: ReactNode;
  footer?: ReactNode; // stays below the list while it scrolls
  children: ComboboxPrimitive.List.Props['children'];
}) {
  return (
    <ComboboxPrimitive.Portal>
      <ComboboxPrimitive.Positioner align="start" sideOffset={6} className="z-50">
        <ComboboxPrimitive.Popup
          data-slot="combobox-content"
          aria-label={label}
          className={cn(
            POPUP,
            'flex max-h-[min(340px,var(--available-height))] w-(--anchor-width) max-w-(--available-width) min-w-[min(300px,var(--available-width))] flex-col overflow-hidden p-0',
            className,
          )}
          {...props}
        >
          <div className="flex items-center gap-2 border-b px-3.5 py-2.5 text-sm">
            <Icon name="find" tone="mute" />
            <ComboboxPrimitive.Input
              aria-label={label}
              placeholder={placeholder}
              className="flex-1 bg-transparent outline-none placeholder:text-muted-foreground"
            />
          </div>
          <ComboboxPrimitive.Empty className="px-3.5 py-2.5 text-sm text-muted-foreground empty:p-0">
            {empty}
          </ComboboxPrimitive.Empty>
          <ComboboxPrimitive.List className="flex-1 scroll-py-1 overflow-y-auto p-1 outline-none data-empty:p-0">
            {children}
          </ComboboxPrimitive.List>
          {footer && <div className="border-t p-1">{footer}</div>}
        </ComboboxPrimitive.Popup>
      </ComboboxPrimitive.Positioner>
    </ComboboxPrimitive.Portal>
  );
}

function ComboboxItem({ className, children, ...props }: ComboboxPrimitive.Item.Props) {
  return (
    <ComboboxPrimitive.Item
      data-slot="combobox-item"
      className={cn(ITEM, className)}
      render={({ children, ...item }, { highlighted }) => (
        <div {...item}>
          {children}
          {highlighted && (
            <Icon name="enter" className="hidden size-6 rounded-md bg-white p-1 text-background in-[.settings-menu]:block" />
          )}
        </div>
      )}
      {...props}
    >
      <span className="flex-1 truncate">{children}</span>
      <ComboboxPrimitive.ItemIndicator>
        <Icon name="ok" className="size-3.5" />
      </ComboboxPrimitive.ItemIndicator>
    </ComboboxPrimitive.Item>
  );
}

export { Combobox, ComboboxContent, ComboboxItem, ComboboxTrigger };
