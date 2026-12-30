/** The server's limit, in megabytes. */
export const MAX_FILE = 20
export const tooBig = (file: Blob): boolean => file.size > MAX_FILE * 1024 * 1024

/** Hand a file that is already here to the person, under the name the server gave it. */
export function saveFile(file: Blob, name: string) {
  const url = URL.createObjectURL(file)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}
