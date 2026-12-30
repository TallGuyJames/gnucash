import * as Dialog from '@radix-ui/react-dialog'
import { X } from 'lucide-react'
import { useEffect, useRef, type FormEvent, type ReactNode } from 'react'

import { cn } from '@/lib/cn'
import { Notice } from './states'
import { Button } from './ui'

type ModalProps = {
  open: boolean
  onClose: () => void
  title: string
  description?: ReactNode
  children?: ReactNode
  wide?: boolean
}

export function Modal({ open, onClose, title, description, children, wide }: ModalProps) {
  return (
    <Dialog.Root open={open} onOpenChange={(next) => !next && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/45" />
        <Dialog.Content
          data-modal-open
          // A stray click beside the form must not throw away what was typed. Escape and Cancel close it.
          onInteractOutside={(e) => e.preventDefault()}
          {...(description ? {} : { 'aria-describedby': undefined })}
          className={cn(
            'fixed z-40 flex max-h-[calc(100dvh-2rem)] flex-col overflow-hidden rounded-lg bg-sheet shadow-2xl',
            'inset-x-2 bottom-2 sm:inset-x-auto sm:bottom-auto sm:left-1/2 sm:top-[max(1rem,12vh)] sm:max-h-[80vh] sm:w-full sm:-translate-x-1/2',
            wide ? 'sm:max-w-3xl' : 'sm:max-w-md',
          )}
        >
          <div className="flex items-start justify-between gap-4 px-5 pb-2 pt-4">
            <Dialog.Title className="text-lg font-semibold">{title}</Dialog.Title>
            <Dialog.Close asChild>
              <Button variant="quiet" size="icon" aria-label="Close" className="-mr-2 -mt-1">
                <X />
              </Button>
            </Dialog.Close>
          </div>
          {description && <Dialog.Description className="px-5 pb-3 text-ink-soft">{description}</Dialog.Description>}
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

type FormDialogProps = ModalProps & {
  onSubmit: (event: FormEvent) => void
  /** Says exactly what happens, such as "Add account". */
  submitLabel: string
  busy?: boolean
  /** A problem with the whole form. Problems with one field go on the field. */
  error?: ReactNode
  danger?: boolean
}

/** Every small form in the app: title, fields, one named action, and Cancel. */
export function FormDialog({ onSubmit, submitLabel, busy, error, danger, children, ...modal }: FormDialogProps) {
  const typing = useRef<HTMLElement | null>(null)
  useEffect(() => {
    // A locked field loses the keyboard. Give it back when the save did not go through.
    if (!busy && typing.current?.isConnected && document.activeElement?.matches('body, [role=dialog]')) typing.current.focus()
  }, [busy])
  return (
    <Modal {...modal}>
      <form
        noValidate
        className="flex min-h-0 flex-1 flex-col"
        onSubmit={(e) => {
          // A dialog opened from inside another form must not submit that form too.
          e.stopPropagation()
          e.preventDefault()
          typing.current = document.activeElement as HTMLElement | null
          onSubmit(e)
        }}
      >
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-2">
          {/* The dialog closes when the save works, so anything typed meanwhile would be lost. */}
          <fieldset disabled={busy} className="min-w-0 space-y-4">
            {children}
          </fieldset>
          {error && (typeof error === 'string' ? <Notice tone="danger">{error}</Notice> : error)}
        </div>
        <div className="flex flex-row-reverse justify-start gap-2 px-5 pb-4 pt-3">
          <Button type="submit" variant={danger ? 'danger' : 'primary'} busy={busy}>
            {submitLabel}
          </Button>
          <Button onClick={modal.onClose}>Cancel</Button>
        </div>
      </form>
    </Modal>
  )
}

/** A yes-or-no question before something that is hard to undo. */
export function ConfirmDialog({
  onConfirm,
  confirmLabel,
  danger = true,
  ...rest
}: Omit<FormDialogProps, 'onSubmit' | 'submitLabel' | 'children'> & { onConfirm: () => void; confirmLabel: string }) {
  return <FormDialog {...rest} danger={danger} onSubmit={onConfirm} submitLabel={confirmLabel} />
}
