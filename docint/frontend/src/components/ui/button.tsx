import type { ButtonHTMLAttributes } from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const buttonVariants = cva(
  'inline-flex items-center justify-center rounded-lg text-sm font-semibold transition-all focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2563EB] disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        default: 'bg-[#0F172A] text-white hover:brightness-125',
        destructive: 'bg-[#B91C1C] text-white hover:brightness-110',
        outline: 'border border-[#E2E8F0] bg-white text-[#0F172A] hover:bg-slate-50',
        ghost: 'text-[#475569] hover:text-[#0F172A] hover:bg-slate-100',
      },
      size: {
        default: 'min-h-[44px] px-5 py-2',
        sm: 'min-h-[36px] px-3 text-xs',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  },
)

export interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

export function Button({ className, variant, size, ...props }: ButtonProps) {
  return <button className={cn(buttonVariants({ variant, size, className }))} {...props} />
}
