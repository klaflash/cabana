import { Button as ButtonPrimitive } from '@base-ui/react/button';
import { cva, type VariantProps } from 'class-variance-authority';
import { cn } from '@/lib/utils';

const buttonVariants = cva(
  'inline-block max-w-80 shrink-0 truncate rounded-lg border px-3.25 py-2 text-left text-sm font-medium max-sm:px-2.5 disabled:cursor-default disabled:opacity-35',
  {
    variants: {
      variant: {
        default:
          'border-white bg-white font-semibold text-background hover:brightness-92 disabled:cursor-not-allowed disabled:border-border disabled:bg-accent disabled:text-muted-foreground disabled:opacity-100',
        outline: 'border-button-border hover:bg-accent',
        quiet: 'border-0 p-0 max-sm:px-0 text-sm/5 font-normal text-muted-foreground hover:text-foreground hover:underline underline-offset-3',
        ghost: 'border-transparent px-2.25 text-muted-foreground hover:bg-accent hover:text-foreground',
      },
    },
    defaultVariants: { variant: 'default' },
  },
);

function Button({ className, variant, ...props }: ButtonPrimitive.Props & VariantProps<typeof buttonVariants>) {
  return <ButtonPrimitive data-slot="button" className={cn(buttonVariants({ variant }), className)} {...props} />;
}

export { Button, buttonVariants };
