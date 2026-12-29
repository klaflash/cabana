import { Select as SelectPrimitive } from '@base-ui/react/select';
import type { ReactNode } from 'react';
import { Icon } from '@/components/icons';
import { cn } from '@/lib/utils';

const Select = SelectPrimitive.Root;
const SelectValue = SelectPrimitive.Value;

// The combobox looks the same.
const TRIGGER =
  'flex items-center gap-2 rounded-lg border bg-card py-1.5 pr-2 pl-3.25 text-sm font-medium hover:bg-accent disabled:opacity-35 data-placeholder:text-muted-foreground data-popup-open:bg-accent';
const POPUP =
  'min-w-[max(var(--anchor-width),180px)] origin-(--transform-origin) rounded-xl border bg-popover p-1 text-popover-foreground shadow-popover transition-[opacity,scale] duration-150 ease-out outline-none data-ending-style:opacity-0 data-starting-style:scale-98 data-starting-style:opacity-0';
const ITEM =
  'flex min-h-8.5 cursor-pointer items-center gap-4 rounded-lg px-2.5 text-sm font-medium outline-none select-none data-highlighted:bg-accent';

/** A second line in an item. */
const ItemNote = ({ children }: { children: ReactNode }) => (
  <span className="block truncate text-xs leading-[1.4] font-normal text-muted-foreground">{children}</span>
);

function SelectTrigger({ className, children, ...props }: SelectPrimitive.Trigger.Props) {
  return (
    <SelectPrimitive.Trigger
      data-slot="select-trigger"
      className={cn(TRIGGER, className)}
      {...props}
    >
      {children}
      <Icon name="chevron" tone="mute" className="size-3.5 rotate-90" />
    </SelectPrimitive.Trigger>
  );
}

function SelectContent({ className, children, ...props }: SelectPrimitive.Popup.Props) {
  return (
    <SelectPrimitive.Portal>
      <SelectPrimitive.Positioner alignItemWithTrigger={false} align="start" sideOffset={6} className="z-50">
        <SelectPrimitive.Popup
          data-slot="select-content"
          className={cn(POPUP, 'max-h-(--available-height) overflow-y-auto', className)}
          {...props}
        >
          <SelectPrimitive.List>{children}</SelectPrimitive.List>
        </SelectPrimitive.Popup>
      </SelectPrimitive.Positioner>
    </SelectPrimitive.Portal>
  );
}

function SelectItem({ className, children, ...props }: SelectPrimitive.Item.Props) {
  return (
    <SelectPrimitive.Item
      data-slot="select-item"
      className={cn(ITEM, className)}
      {...props}
    >
      <SelectPrimitive.ItemText className="flex-1 truncate">{children}</SelectPrimitive.ItemText>
      <SelectPrimitive.ItemIndicator>
        <Icon name="ok" className="size-3.5" />
      </SelectPrimitive.ItemIndicator>
    </SelectPrimitive.Item>
  );
}

export { ITEM, ItemNote, POPUP, Select, SelectContent, SelectItem, SelectTrigger, SelectValue, TRIGGER };
