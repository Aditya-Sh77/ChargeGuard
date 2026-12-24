import { useEffect, useState } from 'react'

type Approval = {
  approval_id: string
  status: string
  agent_id: string
  tool: string
  args: Record<string, unknown>
  action_hash: string
  context_hash: string
  reasons: string[]
  created_at: string
  expires_at: string
  approver: string | null
  decided_at: string | null
  completed_at: string | null
  outcome: Record<string, unknown> | null
}

async function apiRequest(path: string, method = 'GET') {
  const response = await fetch(`/api${path}`, { method })
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: 'Request failed' }))
    throw new Error(typeof body.detail === 'string' ? body.detail : 'Request failed')
  }
  return response.json()
}

function formatTime(value: string) {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(new Date(value))
}

function App() {
  const [approvals, setApprovals] = useState<Approval[]>([])
  const [selected, setSelected] = useState<Approval | null>(null)
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState<string | null>(null)

  async function loadApprovals() {
    try {
      const rows = await apiRequest('/approvals?status=pending&limit=100')
      setApprovals(rows)
      setError('')
      setSelected((current) => {
        if (!current) return null
        return rows.find((row: Approval) => row.approval_id === current.approval_id) ?? null
      })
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
    setError('')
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
    <main className="min-h-screen bg-slate-100 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-emerald-700">ChargeGuard</p>
            <h1 className="mt-1 text-2xl font-semibold">Pending approvals</h1>
          </div>
          <button
            type="button"
            onClick={() => void loadApprovals()}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-emerald-600"
          >
            Refresh
          </button>
        </div>
      </header>

      <div className="mx-auto max-w-6xl px-6 py-8">
        {error && (
          <div role="alert" className="mb-5 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
            {error}
          </div>
        )}

        <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm" aria-label="Pending approvals">
          <div className="hidden grid-cols-[1fr_180px_140px_180px] border-b border-slate-200 bg-slate-50 px-5 py-3 text-xs font-semibold uppercase tracking-wide text-slate-500 md:grid">
            <span>Action</span>
            <span>Agent</span>
            <span>Status</span>
            <span>Expires</span>
          </div>
          {approvals.length === 0 ? (
            <p className="px-5 py-10 text-center text-sm text-slate-500">No pending approvals.</p>
          ) : (
            approvals.map((approval) => (
              <button
                key={approval.approval_id}
                type="button"
                onClick={() => setSelected(approval)}
                className="grid w-full grid-cols-1 gap-2 border-b border-slate-100 px-5 py-4 text-left text-sm last:border-b-0 hover:bg-emerald-50 focus:outline-none focus:ring-2 focus:ring-inset focus:ring-emerald-600 md:grid-cols-[1fr_180px_140px_180px] md:items-center md:gap-0"
              >
                <span>
                  <strong className="block font-semibold text-slate-900">{approval.tool}</strong>
                  <code className="mt-1 block max-w-md truncate text-xs text-slate-500">
                    {JSON.stringify(approval.args)}
                  </code>
                </span>
                <span className="text-slate-700">{approval.agent_id}</span>
                <span>
                  <span className="rounded-full bg-amber-100 px-2.5 py-1 text-xs font-semibold text-amber-800">Pending</span>
                </span>
                <span className="text-slate-600">{formatTime(approval.expires_at)}</span>
              </button>
            ))
          )}
        </section>
      </div>

      {selected && (
        <>
          <button
            type="button"
            aria-label="Close approval detail"
            className="fixed inset-0 bg-slate-950/20"
            onClick={() => setSelected(null)}
          />
          <aside
            role="dialog"
            aria-modal="true"
            aria-label="Approval details"
            className="fixed right-0 top-0 h-full w-full max-w-lg overflow-y-auto border-l border-slate-200 bg-white p-6 shadow-2xl"
          >
            <div className="flex items-start justify-between">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Approval request</p>
                <h2 className="mt-1 text-xl font-semibold">{selected.tool}</h2>
              </div>
              <button
                type="button"
                onClick={() => setSelected(null)}
                className="rounded-md px-3 py-2 text-sm text-slate-600 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-emerald-600"
              >
                Close
              </button>
            </div>

            <dl className="mt-6 space-y-4 text-sm">
              <div>
                <dt className="font-medium text-slate-500">Agent</dt>
                <dd className="mt-1">{selected.agent_id}</dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Arguments</dt>
                <dd className="mt-1 rounded-lg bg-slate-950 p-3 text-xs text-slate-100">
                  <pre className="overflow-x-auto">{JSON.stringify(selected.args, null, 2)}</pre>
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Guard reasons</dt>
                <dd className="mt-1 flex flex-wrap gap-2">
                  {selected.reasons.map((reason) => (
                    <span key={reason} className="rounded-full bg-amber-100 px-2.5 py-1 text-xs font-semibold text-amber-800">
                      {reason}
                    </span>
                  ))}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Action hash</dt>
                <dd className="mt-1 break-all font-mono text-xs text-slate-700">{selected.action_hash}</dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Expires</dt>
                <dd className="mt-1">{formatTime(selected.expires_at)}</dd>
              </div>
            </dl>

            <div className="mt-8 grid grid-cols-2 gap-3">
              <button
                type="button"
                disabled={busyId === selected.approval_id}
                onClick={() => void decide(selected.approval_id, 'deny')}
                className="rounded-lg border border-red-300 px-4 py-3 text-sm font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-red-600"
              >
                Deny
              </button>
              <button
                type="button"
                disabled={busyId === selected.approval_id}
                onClick={() => void decide(selected.approval_id, 'approve')}
                className="rounded-lg bg-emerald-700 px-4 py-3 text-sm font-semibold text-white hover:bg-emerald-800 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-emerald-600"
              >
                Approve
              </button>
            </div>
          </aside>
        </>
      )}
    </main>
  )
}

export default App
