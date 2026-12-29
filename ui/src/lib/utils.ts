import { type ClassValue, clsx } from 'clsx';
import { extendTailwindMerge } from 'tailwind-merge';

// Sizes that only theme.css defines, so they are not taken for colors.
const merge = extendTailwindMerge({ extend: { theme: { text: ['2xs', 'lead', 'read', 'question', 'title'] } } });

export const cn = (...inputs: ClassValue[]) => merge(clsx(inputs));
