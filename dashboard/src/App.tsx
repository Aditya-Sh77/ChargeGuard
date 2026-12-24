import { useEffect, useState } from 'react'

type Page = 'approvals' | 'audit' | 'agents' | 'site'

type Approval = {
  approval_id: string
  status: string
  agent_id: string
  tool: string
  args: Record<string, unknown>
  action_hash: string
  reasons: string[]
  created_at: string
  expires_at: string
  approver: string | null
  outcome: Record<string, unknown> | null
}

type AuditRecord = {
  ts: string
  event: string
  agent_id?: string
  tool?: string
  decision?: string
  outcome?: string
  reasons?: string[]
  approval_id?: string
  request_id?: string
  hash?: string
}

type AgentRecord = {
  level: number
}

type ChargerRecord = {
  charger_id: string
  online: boolean
  status: string
  connector_state: string
  current_limit_a: number
}

type SiteRecord = {
  site_limit_kw: number
  current_load_kw: number
  headroom_kw: number
  chargers: ChargerRecord[]
}

async function apiRequest(path: string, method = 'GET') {
  const response = await fetch(`/api${path}`, { method })
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: 'Request failed' }))
    throw new Error(typeof body.detail === 'string' ? body.detail : 'Request failed')
  }
  return response.json()
}

function formatTime(value?: string | null) {
  if (!value) return '-'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat(undefined, {
        dateStyle: 'medium',
        timeStyle: 'short',
      }).format(date)
}

function Navigation({ page, setPage }: { page: Page; setPage: (page: Page) => void }) {
  const items: { id: Page; label: string }[] = [
    { id: 'approvals', label: 'Approvals' },
    { id: 'audit', label: 'Audit' },
    { id: 'agents', label: 'Agents' },
    { id: 'site', label: 'Site' },
  ]
  return (
    <nav aria-label="Dashboard navigation" className="flex gap-1 rounded-lg border border-slate-200 bg-slate-50 p-1">
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          onClick={() => setPage(item.id)}
          className={`rounded-md px-3 py-2 text-sm font-medium focus:outline-none focus:ring-2 focus:ring-emerald-600 ${
            page === item.id
              ? 'bg-white text-emerald-800 shadow-sm'
              : 'text-slate-600 hover:text-slate-900'
          }`}
          aria-current={page === item.id ? 'page' : undefined}
        >
          {item.label}
        </button>
      ))}
    </nav>
  )
}

function ErrorBanner({ error }: { error: string }) {
  if (!error) return null
  return (
    <div role="alert" className="mb-5 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
      {error}
    </div>
  )
}

function ApprovalsPage({ setError }: { setError: (error: string) => void }) {
  const [approvals, setApprovals] = useState<Approval[]>([])
  const [selected, setSelected] = useState<Approval | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)

  async function loadApprovals() {
    try {
      const rows = await apiRequest('/approvals?status=pending&limit=100')
      setApprovals(rows)
      setSelected((current) => current
        ? rows.find((row: Approval) => row.approval_id === current.approval_id) ?? null
        : null)
      setError('')
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to load approvals')
    }
  }

  useEffect(() => {
    void loadApprovals()
    const timer = window.setInterval(() => void loadApprovals(), 5000)
    return () => window.clearInterval(timer)
  }, [])

  async function decide(approvalId: string, decision: 'approve' | 'deny') {
    setBusyId(approvalId)
    try {
      await apiRequest(`/approvals/${approvalId}/${decision}`, 'POST')
      await loadApprovals()
      setSelected(null)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : `Unable to ${decision} approval`)
    } finally {
      setBusyId(null)
    }
  }

  return (
    <>
      <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm" aria-label="Pending approvals">
        <div className="hidden grid-cols-[1fr_180px_140px_180px] border-b border-slate-200 bg-slate-50 px-5 py-3 text-xs font-semibold uppercase tracking-wide text-slate-500 md:grid">
          <span>Action</span>
          <span>Agent</span>
          <span>Status</span>
          <span>Expires</span>
        </div>
        {approvals.length === 0 ? (
          <p className="px-5 py-10 text-center text-sm text-slate-500">No pending approvals.</p>
        ) : approvals.map((approval) => (
          <button
            key={approval.approval_id}
            type="button"
            onClick={() => setSelected(approval)}
            className="grid w-full grid-cols-1 gap-2 border-b border-slate-100 px-5 py-4 text-left text-sm last:border-b-0 hover:bg-emerald-50 focus:outline-none focus:ring-2 focus:ring-inset focus:ring-emerald-600 md:grid-cols-[1fr_180px_140px_180px] md:items-center md:gap-0"
          >
            <span>
              <strong className="block font-semibold text-slate-900">{approval.tool}</strong>
              <code className="mt-1 block max-w-md truncate text-xs text-slate-500">{JSON.stringify(approval.args)}</code>
            </span>
            <span className="text-slate-700">{approval.agent_id}</span>
            <span><span className="rounded-full bg-amber-100 px-2.5 py-1 text-xs font-semibold text-amber-800">Pending</span></span>
            <span className="text-slate-600">{formatTime(approval.expires_at)}</span>
          </button>
        ))}
      </section>

      {selected && (
        <>
          <button type="button" aria-label="Close approval detail" className="fixed inset-0 z-40 bg-slate-950/20" onClick={() => setSelected(null)} />
          <aside role="dialog" aria-modal="true" aria-label="Approval details" className="fixed right-0 top-0 z-50 h-full w-full max-w-lg overflow-y-auto border-l border-slate-200 bg-white p-6 shadow-2xl">
            <div className="flex items-start justify-between">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Approval request</p>
                <h2 className="mt-1 text-xl font-semibold">{selected.tool}</h2>
              </div>
              <button type="button" onClick={() => setSelected(null)} className="rounded-md px-3 py-2 text-sm text-slate-600 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-emerald-600">Close</button>
            </div>
            <dl className="mt-6 space-y-4 text-sm">
              <div><dt className="font-medium text-slate-500">Agent</dt><dd className="mt-1">{selected.agent_id}</dd></div>
              <div>
                <dt className="font-medium text-slate-500">Arguments</dt>
                <dd className="mt-1 rounded-lg bg-slate-950 p-3 text-xs text-slate-100"><pre className="overflow-x-auto">{JSON.stringify(selected.args, null, 2)}</pre></dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Guard reasons</dt>
                <dd className="mt-1 flex flex-wrap gap-2">
                  {selected.reasons.map((reason) => (
                    <span key={reason} className="rounded-full bg-amber-100 px-2.5 py-1 text-xs font-semibold text-amber-800">{reason}</span>
                  ))}
                </dd>
              </div>
              <div><dt className="font-medium text-slate-500">Action hash</dt><dd className="mt-1 break-all font-mono text-xs text-slate-700">{selected.action_hash}</dd></div>
              <div><dt className="font-medium text-slate-500">Expires</dt><dd className="mt-1">{formatTime(selected.expires_at)}</dd></div>
            </dl>
            <div className="mt-8 grid grid-cols-2 gap-3">
              <button type="button" disabled={busyId === selected.approval_id} onClick={() => void decide(selected.approval_id, 'deny')} className="rounded-lg border border-red-300 px-4 py-3 text-sm font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-red-600">Deny</button>
              <button type="button" disabled={busyId === selected.approval_id} onClick={() => void decide(selected.approval_id, 'approve')} className="rounded-lg bg-emerald-700 px-4 py-3 text-sm font-semibold text-white hover:bg-emerald-800 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-emerald-600">Approve</button>
            </div>
          </aside>
        </>
      )}
    </>
  )
}

function AuditPage({ setError }: { setError: (error: string) => void }) {
  const [records, setRecords] = useState<AuditRecord[]>([])
  const [filter, setFilter] = useState('')

  async function loadAudit() {
    try {
      setRecords(await apiRequest('/audit?tail=200'))
      setError('')
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to load audit log')
    }
  }

  useEffect(() => {
    void loadAudit()
    const timer = window.setInterval(() => void loadAudit(), 5000)
    return () => window.clearInterval(timer)
  }, [])

  const visible = records.filter((record) => {
    const text = JSON.stringify(record).toLowerCase()
    return text.includes(filter.toLowerCase())
  }).reverse()

  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
        <h2 className="font-semibold">Audit log</h2>
        <input
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
          placeholder="Filter audit events"
          aria-label="Filter audit events"
          className="w-64 rounded-lg border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-600"
        />
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
            <tr><th className="px-5 py-3">Time</th><th className="px-5 py-3">Event</th><th className="px-5 py-3">Agent</th><th className="px-5 py-3">Tool</th><th className="px-5 py-3">Decision / outcome</th></tr>
          </thead>
          <tbody>
            {visible.map((record, index) => (
              <tr key={`${record.request_id ?? record.hash ?? record.ts}-${index}`} className="border-t border-slate-100">
                <td className="whitespace-nowrap px-5 py-3 text-slate-600">{formatTime(record.ts)}</td>
                <td className="px-5 py-3 font-medium">{record.event}</td>
                <td className="px-5 py-3">{record.agent_id ?? '-'}</td>
                <td className="px-5 py-3">{record.tool ?? '-'}</td>
                <td className="px-5 py-3">{record.decision ?? record.outcome ?? '-'}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {visible.length === 0 && <p className="px-5 py-10 text-center text-sm text-slate-500">No audit records match.</p>}
      </div>
    </section>
  )
}

function AgentsPage({ setError }: { setError: (error: string) => void }) {
  const [agents, setAgents] = useState<Record<string, AgentRecord>>({})

  useEffect(() => {
    async function loadAgents() {
      try {
        setAgents(await apiRequest('/agents'))
        setError('')
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : 'Unable to load agents')
      }
    }
    void loadAgents()
  }, [])

  return (
    <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-label="Agent autonomy levels">
      {Object.entries(agents).map(([agentId, agent]) => (
        <article key={agentId} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <p className="text-sm font-medium text-slate-700">{agentId}</p>
          <p className="mt-3 text-4xl font-semibold text-emerald-800">L{agent.level}</p>
          <p className="mt-2 text-sm text-slate-500">
            {agent.level === 0 ? 'Reads only' : agent.level === 1 ? 'Proposes writes' : agent.level === 2 ? 'Requires human approval' : 'Executes within policy'}
          </p>
        </article>
      ))}
      {Object.keys(agents).length === 0 && <p className="text-sm text-slate-500">No configured agents.</p>}
    </section>
  )
}

function SitePage({ setError }: { setError: (error: string) => void }) {
  const [site, setSite] = useState<SiteRecord | null>(null)

  async function loadSite() {
    try {
      setSite(await apiRequest('/site'))
      setError('')
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Unable to load site status')
    }
  }

  useEffect(() => {
    void loadSite()
    const timer = window.setInterval(() => void loadSite(), 5000)
    return () => window.clearInterval(timer)
  }, [])

  const percentage = site ? Math.max(0, Math.min(100, (site.current_load_kw / site.site_limit_kw) * 100)) : 0
  return (
    <div className="space-y-5">
      {site && (
        <>
          <section className="grid gap-4 sm:grid-cols-3">
            <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"><p className="text-sm text-slate-500">Site limit</p><p className="mt-2 text-3xl font-semibold">{site.site_limit_kw} kW</p></article>
            <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"><p className="text-sm text-slate-500">Current load</p><p className="mt-2 text-3xl font-semibold">{site.current_load_kw} kW</p></article>
            <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"><p className="text-sm text-slate-500">Headroom</p><p className="mt-2 text-3xl font-semibold">{site.headroom_kw} kW</p></article>
          </section>
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="mb-2 flex justify-between text-sm"><span>Site capacity</span><span>{percentage.toFixed(1)}%</span></div>
            <div className="h-3 overflow-hidden rounded-full bg-slate-100"><div className="h-full rounded-full bg-emerald-600" style={{ width: `${percentage}%` }} /></div>
          </section>
          <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="grid grid-cols-[1fr_120px_120px_140px] border-b border-slate-200 bg-slate-50 px-5 py-3 text-xs font-semibold uppercase tracking-wide text-slate-500">
              <span>Charger</span><span>Online</span><span>Limit</span><span>Status</span>
            </div>
            {site.chargers.map((charger) => (
              <div key={charger.charger_id} className="grid grid-cols-[1fr_120px_120px_140px] items-center border-b border-slate-100 px-5 py-4 text-sm last:border-b-0">
                <strong>{charger.charger_id}</strong>
                <span>{charger.online ? 'Yes' : 'No'}</span>
                <span>{charger.current_limit_a} A</span>
                <span>{charger.status}</span>
              </div>
            ))}
          </section>
        </>
      )}
    </div>
  )
}

function App() {
  const [page, setPage] = useState<Page>('approvals')
  const [error, setError] = useState('')
  const titles: Record<Page, { title: string; eyebrow: string }> = {
    approvals: { eyebrow: 'Human review', title: 'Pending approvals' },
    audit: { eyebrow: 'Traceability', title: 'Audit log' },
    agents: { eyebrow: 'Autonomy', title: 'Agents' },
    site: { eyebrow: 'Fleet capacity', title: 'Site status' },
  }

  return (
    <main className="min-h-screen bg-slate-100 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-col gap-4 px-6 py-5 md:flex-row md:items-center md:justify-between">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-emerald-700">ChargeGuard</p>
            <h1 className="mt-1 text-2xl font-semibold">{titles[page].title}</h1>
          </div>
          <Navigation page={page} setPage={setPage} />
        </div>
      </header>
      <div className="mx-auto max-w-6xl px-6 py-8">
        <ErrorBanner error={error} />
        {page === 'approvals' && <ApprovalsPage setError={setError} />}
        {page === 'audit' && <AuditPage setError={setError} />}
        {page === 'agents' && <AgentsPage setError={setError} />}
        {page === 'site' && <SitePage setError={setError} />}
      </div>
    </main>
  )
}

export default App
