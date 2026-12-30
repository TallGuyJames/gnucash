import { useQuery } from '@tanstack/react-query'
import { createRoute, Link } from '@tanstack/react-router'
import { Printer } from 'lucide-react'
import { forwardRef, useEffect, useRef, useState } from 'react'
import { z } from 'zod'

import { rootRoute } from '@/app/root'
import { Page, Sheet } from '@/components/page'
import { defaultsOf, filled, missing, ReportOptions } from '@/components/report-options'
import { Empty, Loading, Notice, QueryState } from '@/components/states'
import { Button } from '@/components/ui'
import { api, ApiError, messageOf } from '@/lib/api'
import { useReports } from '@/lib/queries'
import type { Report, ReportValues } from '@/lib/types'

export const reportsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/reports',
  component: function ReportList() {
    const reports = useReports()
    return (
      <Page title="Reports">
        <QueryState query={reports}>
          {(list) => (
            <div className="grid items-start gap-6 lg:grid-cols-2">
              {[...new Set(list.map((r) => r.group))].map((group) => (
                <section key={group}>
                  <h2 className="px-4 pb-2 font-semibold md:px-0">{group}</h2>
                  <Sheet>
                    <ul>
                      {list
                        .filter((r) => r.group === group)
                        .map((r) => (
                          <li key={r.id} className="border-b border-rule last:border-0 even:bg-band">
                            <Link to="/reports/$reportId" params={{ reportId: r.id }} search={{}} className="group block px-4 py-2.5 outline-offset-[-2px]">
                              <span className="font-medium underline-offset-2 group-hover:underline">{r.title}</span>
                              <span className="block text-ink-soft">{r.description}</span>
                            </Link>
                          </li>
                        ))}
                    </ul>
                  </Sheet>
                </section>
              ))}
            </div>
          )}
        </QueryState>
      </Page>
    )
  },
})

const values = z.record(z.string(), z.union([z.string(), z.boolean(), z.array(z.string())]))
/** `with` holds the options of the report on screen, so a report can be linked to, bookmarked and gone back to. */
const search = z.object({ with: values.optional().catch(undefined) })

export const reportRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/reports/$reportId',
  validateSearch: (s): z.infer<typeof search> => search.parse(s),
  component: function ReportPage() {
    const { reportId } = reportRoute.useParams()
    const chosen = reportRoute.useSearch().with
    const reports = useReports()
    const report = reports.data?.find((r) => r.id === reportId)
    return report ? (
      <RunReport key={`${reportId} ${JSON.stringify(chosen)}`} report={report} chosen={chosen} />
    ) : (
      <Page title="Report" above={<BackToList />}>
        <QueryState query={reports}>{() => <Empty title="There is no such report">Choose one from the list.</Empty>}</QueryState>
      </Page>
    )
  },
})

const BackToList = () => (
  <Link to="/reports" className="underline underline-offset-2">
    Reports
  </Link>
)

// The server keeps a finished page for 15 minutes. Past this, coming back to it runs it again.
const KEEP = 12 * 60_000

function RunReport({ report, chosen }: { report: Report; chosen: ReportValues | undefined }) {
  const navigate = reportRoute.useNavigate()
  const [form, setForm] = useState<ReportValues>(() => ({ ...defaultsOf(report), ...chosen }))
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [expired, setExpired] = useState(false)
  const frame = useRef<HTMLIFrameElement>(null)

  const run = useQuery({
    queryKey: ['report-run', report.id, chosen],
    queryFn: () => api<{ id: string; url: string }>('POST', `/reports/${report.id}/run`, { body: { options: chosen } }),
    enabled: chosen !== undefined,
    staleTime: KEEP,
    gcTime: KEEP,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  })
  const problem = run.isFetching ? null : run.error
  const field = problem instanceof ApiError ? problem.field?.replace(/^options\./, '') : undefined
  const onField = field && report.options.some((o) => o.id === field) ? { [field]: messageOf(problem) } : {}
  const again = () => {
    setExpired(false)
    void run.refetch()
  }

  const submit = () => {
    const wrong = missing(report, form)
    setErrors(wrong)
    if (Object.keys(wrong).length) return
    const next = filled(form)
    if (JSON.stringify(next) === JSON.stringify(chosen)) again()
    else void navigate({ search: { with: next }, resetScroll: false })
  }

  const url = run.data && !run.isFetching && !expired && !problem ? run.data.url : null

  return (
    <Page
      title={report.title}
      above={<BackToList />}
      actions={
        url && (
          <Button onClick={() => frame.current?.contentWindow?.print()}>
            <Printer aria-hidden />
            Print
          </Button>
        )
      }
    >
      <form
        noValidate
        aria-label="Report options"
        className="space-y-4 px-4 pb-5 md:px-0"
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
      >
        <ReportOptions
          report={report}
          values={form}
          errors={{ ...onField, ...errors }}
          onChange={(next, id) => {
            setForm(next)
            if (id) setErrors(({ [id]: _, ...rest }) => rest)
          }}
        />
        <Button type="submit" variant="primary" busy={run.isFetching}>
          {run.isFetching ? 'Preparing report' : 'Show report'}
        </Button>
      </form>

      {run.isFetching && (
        <Sheet>
          <Waiting />
        </Sheet>
      )}
      {problem && Object.keys(onField).length === 0 && (
        <Notice tone="danger" actions={<Button size="sm" onClick={again}>Try again</Button>}>
          {messageOf(problem)}
          {problem instanceof ApiError && problem.status === 503 && ' Nothing in the book has changed.'}
        </Notice>
      )}
      {expired && (
        <Notice tone="info" actions={<Button size="sm" onClick={again}>Show it again</Button>}>
          This report is no longer kept on the server. Showing it again uses the book as it is now.
        </Notice>
      )}
      {url && <ReportFrame key={url} ref={frame} url={url} title={report.title} onExpired={() => setExpired(true)} />}
    </Page>
  )
}

function Waiting() {
  const [long, setLong] = useState(false)
  useEffect(() => {
    const timer = setTimeout(() => setLong(true), 8000)
    return () => clearTimeout(timer)
  }, [])
  return <Loading label={long ? 'Still working. A large report can take up to a minute.' : 'Preparing report'} />
}

/**
 * The finished page, on white paper in both themes. Scripts stay off: allow-scripts together
 * with allow-same-origin would undo the sandbox.
 */
const ReportFrame = forwardRef<HTMLIFrameElement, { url: string; title: string; onExpired: () => void }>(function ReportFrame(
  { url, title, onExpired },
  ref,
) {
  const [height, setHeight] = useState<number | null>(null)
  return (
    <div className="border-y border-rule bg-white md:rounded md:border-x">
      <iframe
        ref={ref}
        src={url}
        title={title}
        sandbox="allow-same-origin allow-modals"
        className="block w-full"
        style={{ height: height ?? 480, colorScheme: 'light' }}
        onLoad={(e) => {
          const page = e.currentTarget.contentDocument
          // An error answer is JSON, not a report.
          if (!page || page.contentType !== 'text/html') return onExpired()
          // As tall as its content, so there is one scroll bar and not two.
          setHeight(page.documentElement.scrollHeight + 24)
        }}
      />
    </div>
  )
})
