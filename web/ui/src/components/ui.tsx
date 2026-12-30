import * as LabelPrimitive from '@radix-ui/react-label'
import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { cloneElement, forwardRef, useId, type ComponentProps, type ReactElement, type ReactNode } from 'react'

import { cn } from '@/lib/cn'

const button = cva(
  'inline-flex shrink-0 select-none items-center justify-center gap-1.5 whitespace-nowrap rounded font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0',
  {
    variants: {
      variant: {
        primary: 'bg-accent text-accent-ink enabled:hover:brightness-110',
        plain: 'border border-rule-strong bg-sheet text-ink hover:bg-band',
        quiet: 'text-ink hover:bg-band',
        danger: 'bg-danger text-danger-ink enabled:hover:brightness-110',
      },
      size: {
        md: 'h-9 px-3.5 pointer-coarse:h-11',
        sm: 'h-7 px-2.5 text-sm pointer-coarse:h-10',
        icon: 'size-8 pointer-coarse:size-11',
      },
    },
    defaultVariants: { variant: 'plain', size: 'md' },
  },
)

type ButtonProps = ComponentProps<'button'> & VariantProps<typeof button> & { asChild?: boolean; busy?: boolean }

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { asChild, variant, size, busy, className, children, disabled, type = 'button', ...rest },
  ref,
) {
  const classes = cn(button({ variant, size }), className)
  if (asChild) {
    return (
      <Slot ref={ref} className={classes} {...rest}>
        {children}
      </Slot>
    )
  }
  return (
    <button ref={ref} type={type} className={classes} disabled={disabled || busy} aria-busy={busy || undefined} {...rest}>
      {busy && <span className="spinner" aria-hidden />}
      {children}
    </button>
  )
})

const control =
  'w-full min-w-0 rounded border border-rule-strong bg-field px-2 text-ink disabled:opacity-60 aria-[invalid=true]:border-danger aria-[invalid=true]:outline-danger'

export const Input = forwardRef<HTMLInputElement, ComponentProps<'input'>>(function Input({ className, ...rest }, ref) {
  return <input ref={ref} autoComplete="off" className={cn(control, 'h-8 pointer-coarse:h-11', className)} {...rest} />
})

export const Textarea = forwardRef<HTMLTextAreaElement, ComponentProps<'textarea'>>(function Textarea({ className, ...rest }, ref) {
  return <textarea ref={ref} rows={2} className={cn(control, 'py-1.5', className)} {...rest} />
})

/** The browser's own select: quick from the keyboard, and the right thing on a phone. */
export const Select = forwardRef<HTMLSelectElement, ComponentProps<'select'>>(function Select({ className, ...rest }, ref) {
  return <select ref={ref} className={cn(control, 'h-8 pointer-coarse:h-11', className)} {...rest} />
})

export const Checkbox = forwardRef<HTMLInputElement, ComponentProps<'input'> & { label: ReactNode; hint?: ReactNode }>(function Checkbox(
  { label, hint, className, ...rest },
  ref,
) {
  return (
    <label className={cn('flex cursor-pointer items-start gap-2 pointer-coarse:py-2', className)}>
      <input ref={ref} type="checkbox" className="mt-0.5 size-4 accent-[var(--accent)]" {...rest} />
      <span>
        {label}
        {hint && <span className="block text-sm text-ink-soft">{hint}</span>}
      </span>
    </label>
  )
})

type FieldProps = {
  label: string
  error?: string
  hint?: string
  className?: string
  /** One control. It gets the id and the aria attributes. */
  children: ReactElement<{ id?: string; 'aria-invalid'?: boolean; 'aria-describedby'?: string }>
}

export function Field({ label, error, hint, className, children }: FieldProps) {
  const id = useId()
  const note = error ?? hint
  return (
    <div className={cn('min-w-0 space-y-1', className)}>
      <LabelPrimitive.Root htmlFor={id} className="block text-sm font-medium">
        {label}
      </LabelPrimitive.Root>
      {cloneElement(children, { id, 'aria-invalid': error ? true : undefined, 'aria-describedby': note ? `${id}-note` : undefined })}
      {note && (
        <p id={`${id}-note`} className={cn('text-sm', error ? 'text-negative' : 'text-ink-soft')}>
          {note}
        </p>
      )}
    </div>
  )
}

export function Tag({ children, tone = 'plain' }: { children: ReactNode; tone?: 'plain' | 'caution' }) {
  return (
    <span
      className={cn(
        'inline-block whitespace-nowrap rounded px-1.5 text-xs font-medium leading-5',
        tone === 'caution' ? 'bg-caution-soft text-caution' : 'bg-rule/60 text-ink',
      )}
    >
      {children}
    </span>
  )
}
