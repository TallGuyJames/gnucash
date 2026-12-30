import { useMutation } from '@tanstack/react-query'
import { Download } from 'lucide-react'

import { download, messageOf } from '@/lib/api'
import { saveFile } from '@/lib/files'
import { Notice } from './states'
import { Button } from './ui'

/** "Invoice 000007" to "invoice-000007". */
export const fileName = (title: string): string => title.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '') || 'download'

/** Saves a file. A plain link would leave a broken download, and no reason, when the server refuses. */
export function DownloadButton({
  path, params = {}, name, children,
}: {
  path: string
  params?: Parameters<typeof download>[1]
  /** What to call the file. */
  name: string
  children: string
}) {
  const get = useMutation({
    mutationFn: () => download(path, params),
    onSuccess: ({ file }) => saveFile(file, name),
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
