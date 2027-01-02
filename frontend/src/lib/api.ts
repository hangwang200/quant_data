import { market } from './market'

export type Row = Record<string, any>

export interface FactorMeta { label: string; group: string; unit: string; better: 'high' | 'low'; expr?: string }

export interface Meta {
  ready: boolean
  start?: string
  end?: string
  n_stocks?: number
  industries?: string[]
  factors: Record<string, FactorMeta>
  /** 公式里能直接用的原始字段 {名字: 说明} */
  fields?: Record<string, string>
  benchmarks: Record<string, string>
  universes: Record<string, string>
  /** 最新交易日只更新了部分股票时给出 */
  partial?: { date: string; n: number; full: number; full_date: string }
  neutralize: Record<string, string>
  etl: Row[]
}

async function send(method: string, url: string, body?: unknown, extra: Record<string, string> = {}): Promise<Response> {
  const res = await fetch(url, {
    method,
    headers: { 'X-Market': market, ...extra, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`
    try { const j = await res.json(); msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail) } catch { /* ignore */ }
    throw new Error(msg)
  }
  return res
}

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  return (await send(method, url, body)).json()
}

/** 分析结果。allowStale：数据更新后先返回上一次的结果（stale = true） */
export async function postResult<T>(url: string, body: unknown, allowStale: boolean): Promise<{ data: T; at: string; stale: boolean }> {
  const res = await send('POST', url, body, allowStale ? { 'X-Allow-Stale': '1' } : {})
  return { data: await res.json(), at: (res.headers.get('X-Result-Time') ?? '').replace('T', ' ').slice(0, 16), stale: res.headers.get('X-Result-Stale') === '1' }
}

export const api = {
  get: <T,>(url: string) => req<T>('GET', url),
  post: <T,>(url: string, body: unknown) => req<T>('POST', url, body),
  del: <T,>(url: string) => req<T>('DELETE', url),
  put: <T,>(url: string, body: unknown) => req<T>('PUT', url, body),
  patch: <T,>(url: string, body: unknown) => req<T>('PATCH', url, body),
}
