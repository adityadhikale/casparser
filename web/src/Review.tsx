import { useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import { AlertCircle, CheckCircle2, Circle, Download, FileSpreadsheet, Loader2, Presentation, Upload, XCircle } from 'lucide-react'

import DataTable, { type Col } from './DataTable'
import { rupee, units } from './format'
import type { Result } from './types'

/** One equity holding of one owner (several demat accounts of the same person are added up). */
export interface ReviewRow {
  key: string
  owner: string
  isin: string
  symbol: string
  name: string
  quantity: number
  value: number
}
/** What the user entered for a holding. Nothing is ever filled in without a source. */
export interface PriceEntry {
  text: string
  source: string
  note?: string
}
export interface ReviewState {
  prices: Record<string, PriceEntry>
  excluded: Record<string, boolean>
  client: Record<number, string>
  asof: Record<number, string>
  job: Job | null
}
export const emptyReview = (): ReviewState => ({ prices: {}, excluded: {}, client: {}, asof: {}, job: null })

export interface Job {
  id: string
  status: 'queued' | 'running' | 'done' | 'failed'
  stage: string | null
  stages: { key: string; label: string }[]
  queue_position?: number
  error: string | null
  result: null | {
    status: string
    period?: string
    files: { kind: string; label: string; name: string; size: number }[]
    checks: { name: string; status: string; detail: string; items: string[] }[]
    exceptions: { severity: string; kind: string; symbol: string; detail: string }[]
    notes: string[]
    narrative_pending: string[]
  }
}
interface Status {
  google: boolean
  ai: boolean
  web_search: boolean
  deck_template: boolean
  hosted: boolean
  queue: number
}

const MON: Record<string, number> = { jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6, jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12 }
const pad = (n: string | number) => String(n).padStart(2, '0')

/** Statement date ('30-Nov-2026', '30/11/2026', '2026-11-30') -> 'dd/mm/yyyy', or '' when unknown. */
export function toDmy(s?: string): string {
  if (!s) return ''
  const t = s.trim()
  let m = t.match(/^(\d{1,2})[-/ ]([A-Za-z]{3})[A-Za-z]*[-/ ](\d{4})$/)
  if (m && MON[m[2].toLowerCase()]) return `${pad(m[1])}/${pad(MON[m[2].toLowerCase()])}/${m[3]}`
  m = t.match(/^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$/)
  if (m) return `${pad(m[1])}/${pad(m[2])}/${m[3]}`
  m = t.match(/^(\d{4})-(\d{2})-(\d{2})/)
  if (m) return `${m[3]}/${m[2]}/${m[1]}`
  return ''
}

const validDmy = (s: string) => {
  const m = s.trim().match(/^(\d{2})\/(\d{2})\/(\d{4})$/)
  if (!m) return false
  const d = new Date(+m[3], +m[2] - 1, +m[1])
  return d.getFullYear() === +m[3] && d.getMonth() === +m[2] - 1 && d.getDate() === +m[1]
}

/** A typed price -> number above 0, or null. Accepts '1,234.50' and '₹1234'. */
export function priceOf(text: string | undefined): number | null {
  if (!text) return null
  const n = Number(text.replace(/[₹,\s]/g, ''))
  return isFinite(n) && n > 0 ? n : null
}

const normSym = (s: string) => s.toUpperCase().replace(/^(NSE|BSE|BOM)\s*:\s*/, '').replace(/(-EQ|-BE|\.NS|\.BO)$/, '').replace(/[^A-Z0-9&]/g, '')

export function equityRows(r: Result, owner: string): ReviewRow[] {
  const by = new Map<string, ReviewRow>()
  for (const d of r.demat) {
    if (d.category !== 'equities') continue
    const isin = String(d.isin ?? '').toUpperCase()
    const key = `${owner}|${isin || String(d.name)}`
    const cur = by.get(key)
    const q = Number(d.units) || 0
    const v = Number(d.value) || 0
    if (cur) { cur.quantity += q; cur.value += v; continue }
    by.set(key, { key, owner, isin, symbol: String(d.symbol ?? ''), name: String(d.name ?? '').split('#')[0].trim(), quantity: q, value: v })
  }
  return [...by.values()].filter((x) => x.quantity > 0)
}

export function ReviewTab({ res, members, sel, state, setState }: {
  res: Result
  members?: Result[]
  sel: number
  state: ReviewState
  setState: (f: (s: ReviewState) => ReviewState) => void
}) {
  const family = !!members && sel < 0
  const rows: ReviewRow[] = members
    ? family
      ? members.flatMap((m) => equityRows(m, m.investor.name))
      : equityRows(members[sel] ?? res, (members[sel] ?? res).investor.name)
    : equityRows(res, res.investor.name)
  const owners = [...new Set(rows.map((r) => r.owner))]
  const client = state.client[sel] ?? (family ? '' : res.investor.name)
  const asof = state.asof[sel] ?? toDmy(res.statement_period.to)

  const [status, setStatus] = useState<Status | null>(null)
  const job = state.job
  const setJob = (j: Job | null) => setState((s) => ({ ...s, job: j }))
  const lastStatus = useRef(job?.status)
  const [starting, setStarting] = useState(false)
  const [costOwner, setCostOwner] = useState('')
  const [tplBusy, setTplBusy] = useState(false)
  const [costBusy, setCostBusy] = useState(false)
  const costRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    fetch('/api/review/status').then((r) => (r.ok ? r.json() : null)).then(setStatus).catch(() => setStatus(null))
  }, [])

  // follow a run until it finishes
  useEffect(() => {
    if (!job || job.status === 'done' || job.status === 'failed') return
    const t = setTimeout(async () => {
      try {
        const r = await fetch(`/api/review/jobs/${job.id}`)
        if (r.ok) setJob(await r.json())
        else if (r.status === 404) setJob({ ...job, status: 'failed', error: 'The run is no longer on the server. Run it again.' })
      } catch { /* try again on the next tick */ }
    }, 1500)
    return () => clearTimeout(t)
  }, [job])

  useEffect(() => {
    if (job?.status === lastStatus.current) return
    lastStatus.current = job?.status
    if (job?.status === 'done') toast.success('Review files are ready')
    if (job?.status === 'failed') toast.error('The review run stopped')
  }, [job?.status])

  const included = rows.filter((r) => !state.excluded[r.key])
  const missing = included.filter((r) => priceOf(state.prices[r.key]?.text) == null)
  const running = !!job && (job.status === 'queued' || job.status === 'running')
  const problems = [
    !client.trim() && 'Enter the client name.',
    !validDmy(asof) && 'Enter the as-on date as dd/mm/yyyy.',
    !included.length && 'Tick at least one holding.',
    missing.length > 0 && `${missing.length} ticked holding${missing.length === 1 ? ' needs' : 's need'} a cost per share, or untick ${missing.length === 1 ? 'it' : 'them'}.`,
  ].filter(Boolean) as string[]

  const setPrice = (key: string, text: string) =>
    setState((s) => ({ ...s, prices: { ...s.prices, [key]: { text, source: text.trim() ? 'typed' : '' } } }))
  const toggle = (key: string) => setState((s) => ({ ...s, excluded: { ...s.excluded, [key]: !s.excluded[key] } }))
  const setAll = (on: boolean) =>
    setState((s) => ({ ...s, excluded: { ...s.excluded, ...Object.fromEntries(rows.map((r) => [r.key, !on])) } }))

  async function downloadTemplate() {
    setTplBusy(true)
    try {
      const r = await fetch('/api/review/cost-template', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ client, rows: rows.map((x) => ({ owner: x.owner, isin: x.isin, symbol: x.symbol, name: x.name, quantity: x.quantity })) }),
      })
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Could not make the template (${r.status})`)
      const url = URL.createObjectURL(await r.blob())
      const a = document.createElement('a')
      a.href = url
      a.download = `Cost per share - ${client.trim() || 'client'}.xlsx`
      a.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not make the template.')
    } finally { setTplBusy(false) }
  }

  async function uploadCost(file: File) {
    const picked = owners.length === 1 ? owners[0] : costOwner
    setCostBusy(true)
    try {
      const fd = new FormData()
      fd.append('file', file)
      const r = await fetch('/api/review/cost-file', { method: 'POST', body: fd })
      const body = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(body.detail || `Could not read the cost file (${r.status})`)
      const fileRows: { isin: string; symbol: string; owner?: string; quantity: number | null; average_price: number }[] = body.rows
      // A file with an Owner column (the downloaded template, family view) says whose each row is;
      // any other file belongs to the member chosen above.
      const ownerCol = owners.length > 1 && fileRows.some((f) => f.owner && owners.includes(f.owner))
      if (!ownerCol && !picked) throw new Error('Choose whose cost file this is first, or use the template, which has an Owner column.')
      const fkey = (f: { owner?: string }) => (ownerCol ? f.owner ?? '' : '')
      const byIsin = new Map(fileRows.filter((f) => f.isin).map((f) => [`${fkey(f)}|${f.isin}`, f]))
      const bySym = new Map(fileRows.filter((f) => f.symbol).map((f) => [`${fkey(f)}|${normSym(f.symbol)}`, f]))
      let matched = 0, kept = 0
      const used = new Set<object>()
      const next: Record<string, PriceEntry> = {}
      for (const row of rows.filter((x) => ownerCol || x.owner === picked)) {
        const o = ownerCol ? row.owner : ''
        const f = byIsin.get(`${o}|${row.isin}`) ?? (row.symbol ? bySym.get(`${o}|${normSym(row.symbol)}`) : undefined)
        if (!f) continue
        used.add(f)
        if (priceOf(state.prices[row.key]?.text) != null) { kept++; continue }
        const note = f.quantity != null && Math.abs(f.quantity - row.quantity) > 1e-6
          ? `File quantity ${units(f.quantity)}, statement ${units(row.quantity)}` : undefined
        next[row.key] = { text: String(f.average_price), source: `cost file ${body.file}`, note }
        matched++
      }
      setState((s) => ({ ...s, prices: { ...s.prices, ...next } }))
      const unused = fileRows.length - used.size
      toast.success(
        `${matched} cost${matched === 1 ? '' : 's'} filled from ${body.file}` +
          (kept ? `; ${kept} already had a cost and were left as they are` : '') +
          (unused ? `; ${unused} file row${unused === 1 ? '' : 's'} not in this statement` : '') +
          (body.skipped ? `; ${body.skipped} row${body.skipped === 1 ? '' : 's'} in the file had no cost per share` : ''),
      )
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not read the cost file.')
    } finally { setCostBusy(false) }
  }

  async function start(step: 'portfolio' | 'both') {
    setStarting(true)
    try {
      const body = {
        client: client.trim(),
        asof: asof.trim(),
        step,
        holdings: included.map((r) => ({
          isin: r.isin, symbol: r.symbol, name: r.name, quantity: r.quantity,
          average_price: priceOf(state.prices[r.key]?.text),
          owner: family ? r.owner : '',
          price_source: state.prices[r.key]?.source || 'typed',
        })),
      }
      const r = await fetch('/api/review/jobs', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      const out = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(typeof out.detail === 'string' ? out.detail : `Request failed (${r.status})`)
      setJob(out)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not start the review.')
    } finally { setStarting(false) }
  }

  const cols: Col[] = [
    {
      key: 'key', label: 'Use',
      render: (_v, r) => <input type="checkbox" aria-label={`Include ${r.name}`} checked={!state.excluded[r.key]} onChange={() => toggle(r.key)} />,
    },
    { key: 'name', label: 'Security', render: (v) => <span className="sec" title={v}>{v}</span> },
    ...(owners.length > 1 ? [{ key: 'owner', label: 'Owner' }] : []),
    { key: 'isin', label: 'ISIN' },
    { key: 'quantity', label: 'Quantity', numeric: true, render: units },
    { key: 'value', label: 'Statement value', numeric: true, render: rupee },
    {
      key: 'price', label: 'Cost per share (₹)', numeric: true,
      render: (_v, r) => {
        const e = state.prices[r.key]
        const bad = !state.excluded[r.key] && priceOf(e?.text) == null
        return (
          <input
            className="price-in" inputMode="decimal" placeholder="Required"
            aria-label={`Cost per share for ${r.name}`} aria-invalid={bad && !!e?.text}
            disabled={!!state.excluded[r.key]}
            value={e?.text ?? ''} onChange={(ev) => setPrice(r.key, ev.target.value)}
          />
        )
      },
    },
    {
      key: 'source', label: 'Cost from',
      render: (_v, r) => {
        const e = state.prices[r.key]
        if (state.excluded[r.key]) return <span className="muted">Left out</span>
        if (!e?.source) return <span className="muted">—</span>
        return (
          <span>
            {e.source}
            {e.note && <span className="warn-note"><AlertCircle size={13} /> {e.note}</span>}
          </span>
        )
      },
    },
  ]

  const deckOk = status?.deck_template !== false
  const result = job?.result
  const bad = result?.checks.filter((c) => c.status === 'FAIL' || c.status === 'WARN') ?? []

  return (
    <div className="review">
      <div className="row">
        <div className="card">
          <h2>Client</h2>
          <label className="field" htmlFor="rv-client">Client name (shown on every slide)</label>
          <input id="rv-client" value={client} placeholder={family ? 'e.g. the family name' : ''}
            onChange={(e) => setState((s) => ({ ...s, client: { ...s.client, [sel]: e.target.value } }))} />
          <label className="field" htmlFor="rv-asof" style={{ marginTop: 12 }}>As-on date (dd/mm/yyyy)</label>
          <input id="rv-asof" value={asof} placeholder="dd/mm/yyyy"
            onChange={(e) => setState((s) => ({ ...s, asof: { ...s.asof, [sel]: e.target.value } }))} />
          <p className="muted small">
            {family
              ? `Family review: holdings of all ${owners.length} members, the same stock combined at the weighted average cost.`
              : 'Review for this statement only. Choose Family above to make one review for the whole family.'}
          </p>
        </div>
        <div className="card">
          <h2>Cost per share from a file</h2>
          <p className="muted small" style={{ marginTop: 0 }}>
            Download the template (this statement's stocks with an empty cost column), fill it and upload it. A broker
            holdings export (.xlsx or .csv) with an average price / cost column and an ISIN or symbol column works too.
            Costs fill only holdings that have none yet; nothing is guessed.
          </p>
          {owners.length > 1 && (
            <>
              <label className="field" htmlFor="rv-owner">Whose file is it? (not needed for the template)</label>
              <select id="rv-owner" value={costOwner} onChange={(e) => setCostOwner(e.target.value)}>
                <option value="">Choose a member</option>
                {owners.map((o) => <option key={o} value={o}>{o}</option>)}
              </select>
            </>
          )}
          <div style={{ marginTop: 10, display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button className="btn" disabled={tplBusy || !rows.length} onClick={downloadTemplate}>
              {tplBusy ? <Loader2 size={15} className="spin" /> : <Download size={15} />} Download template
            </button>
            <button className="btn" disabled={costBusy} onClick={() => costRef.current?.click()}>
              {costBusy ? <Loader2 size={15} className="spin" /> : <Upload size={15} />} Upload cost file
            </button>
            <input ref={costRef} type="file" accept=".xlsx,.xlsm,.csv" hidden
              onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) uploadCost(f) }} />
          </div>
        </div>
      </div>

      <div className="review-bar">
        <strong>{included.length} of {rows.length} equity holdings ticked</strong>
        <button className="fbtn" onClick={() => setAll(true)}>Tick all</button>
        <button className="fbtn" onClick={() => setAll(false)}>Untick all</button>
        <span className="spacer" />
        <span className="muted small">Mutual funds, bonds and NPS are not part of the review yet.</span>
      </div>
      <DataTable rows={rows as any} cols={cols} empty="No listed equity holdings in this statement." />

      <div className="exports" style={{ marginTop: 16 }}>
        <strong>Make</strong>
        <button className="btn primary" disabled={running || starting || problems.length > 0} onClick={() => start('portfolio')}>
          <FileSpreadsheet size={16} /> Portfolio Excel
        </button>
        <button className="btn primary" disabled={running || starting || problems.length > 0 || !deckOk} onClick={() => start('both')}
          title={deckOk ? 'The deck, with the Portfolio Excel it is built from' : 'The deck template is not set up on this server'}>
          <Presentation size={16} /> Review deck (with Excel)
        </button>
        {status && (
          <span className="muted small">
            Universal Sheet: {status.google ? 'Google Sheet' : 'local file'} · AI research {status.ai ? 'on' : 'off'}
            {!deckOk && ' · deck template missing'}
          </span>
        )}
      </div>
      {problems.length > 0 && <ul className="problems">{problems.map((p) => <li key={p}>{p}</li>)}</ul>}
      <p className="muted small">
        Prices, sectors, views and ratings in the Excel and deck come from the CREST Universal Sheet, which can differ
        from the advisory list shown on the other tabs.
      </p>

      {job && (
        <div className="card" style={{ marginTop: 16 }} aria-live="polite">
          <h2>
            {job.status === 'done' ? `Run finished: ${result?.status ?? ''}` : job.status === 'failed' ? 'Run stopped' : job.status === 'queued' ? `Waiting in the queue (position ${job.queue_position ?? 1})` : 'Working…'}
            {result?.period && <span className="chip" style={{ marginLeft: 8 }}>{result.period}</span>}
          </h2>
          <ol className="stages">
            {job.stages.map((s) => {
              const idx = job.stages.findIndex((x) => x.key === job.stage)
              const me = job.stages.findIndex((x) => x.key === s.key)
              const done = job.status === 'done' || (idx >= 0 && me < idx)
              const now = job.status === 'running' && s.key === job.stage
              return (
                <li key={s.key} className={done ? 'done' : now ? 'now' : ''}>
                  {done ? <CheckCircle2 size={15} /> : now ? <Loader2 size={15} className="spin" /> : job.status === 'failed' ? <XCircle size={15} /> : <Circle size={15} />} {s.label}
                </li>
              )
            })}
          </ol>
          {job.error && <div className="alert" role="alert"><AlertCircle size={16} style={{ verticalAlign: -3 }} /> {job.error}</div>}
          {result && (
            <>
              {result.files.length > 0 && (
                <div className="exports">
                  <strong>Download</strong>
                  {result.files.map((f) => (
                    <a key={f.name} className="btn" href={`/api/review/jobs/${job.id}/files/${encodeURIComponent(f.name)}`} download={f.name}>
                      <Download size={15} /> {f.label}
                    </a>
                  ))}
                </div>
              )}
              <p className="muted small">Files can be downloaded for about an hour; then they are deleted from the server.</p>
              {result.notes.filter((n) => n.startsWith('STOPPED') || n.startsWith('WARN')).map((n) => (
                <div key={n} className="warn-box"><AlertCircle size={14} /> {n}</div>
              ))}
              {result.narrative_pending.length > 0 && (
                <div className="warn-box"><AlertCircle size={14} /> Narrative still to write in the deck: {result.narrative_pending.join(', ')}</div>
              )}
              {bad.length > 0 && (
                <>
                  <h3>Checks to look at</h3>
                  <ul className="checks">
                    {bad.map((c) => (
                      <li key={c.name} className={c.status === 'FAIL' ? 'fail' : 'warn'}>
                        <b>{c.status}</b> {c.name}: {c.detail}
                        {c.items.length > 0 && <ul>{c.items.slice(0, 10).map((i) => <li key={i}>{i}</li>)}</ul>}
                      </li>
                    ))}
                  </ul>
                </>
              )}
              {result.exceptions.length > 0 && (
                <>
                  <h3>Exceptions ({result.exceptions.length})</h3>
                  <ul className="checks">
                    {result.exceptions.slice(0, 40).map((e, i) => (
                      <li key={i} className={e.severity === 'FAIL' ? 'fail' : 'warn'}><b>{e.severity}</b> {e.kind}{e.symbol ? ` · ${e.symbol}` : ''}: {e.detail}</li>
                    ))}
                  </ul>
                </>
              )}
            </>
          )}
        </div>
      )}
    </div>
  )
}
