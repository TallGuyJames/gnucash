import { useMutation } from '@tanstack/react-query'
import { Download } from 'lucide-react'

import { fetchFile, messageOf } from '@/lib/api'
import { Notice } from './states'
import { Button } from './ui'

/** "Invoice 000007" to "invoice-000007". */
export const fileName = (title: string): string => title.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '') || 'download'

/** Saves a file. A plain link would leave a broken download, and no reason, when the server refuses. */
export function DownloadButton({
  path, params = {}, name, children,
}: {
  path: string
  params?: Parameters<typeof fetchFile>[1]
  /** What to call the file. */
  name: string
  children: string
}) {
  const get = useMutation({
    mutationFn: () => fetchFile(path, params),
    onSuccess: (file) => {
      const link = document.createElement('a')
      link.href = URL.createObjectURL(file)
      link.download = name
      link.click()
      // Some browsers read the address a moment after the click.
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000)
    },
  })
  return (
    <>
      <Button busy={get.isPending} onClick={() => get.mutate()}>
        {!get.isPending && <Download aria-hidden />}
        {children}
      </Button>
      {get.error && (
        <Notice tone="danger" className="order-last basis-full">
          {messageOf(get.error)}
        </Notice>
      )}
    </>
  )
}
