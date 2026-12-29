import { useCallback, useEffect, useRef, useState } from 'react'
import { api, postResult } from './api'

export function useFetch<T>(url: string | null) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [tick, setTick] = useState(0)
  const seq = useRef(0)
  useEffect(() => {
    if (!url) return
    const id = ++seq.current
    setLoading(true)
    setError(null)
    api.get<T>(url)
      .then(d => { if (id === seq.current) setData(d) })
      .catch(e => { if (id === seq.current) setError(String(e.message ?? e)) })
      .finally(() => { if (id === seq.current) setLoading(false) })
  }, [url, tick])
  const reload = useCallback(() => setTick(t => t + 1), [])
  return { data, error, loading, reload }
}

/** 记住上次选择的 useState（localStorage） */
export function useStored<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(() => {
    try { const s = localStorage.getItem(key); return s == null ? initial : JSON.parse(s) as T } catch { return initial }
  })
  const set = useCallback((v: T) => {
    setValue(v)
    try { localStorage.setItem(key, JSON.stringify(v)) } catch { /* ignore */ }
  }, [key])
  return [value, set] as const
}

/** 分析类请求：先显示上一次的结果；如果数据已经更新，再在后台重算并替换 */
export function useAnalysis<T>(url: string) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)          // 还没有结果可显示
  const [updating, setUpdating] = useState(false)  // 正显示旧结果，后台重算中
  const [at, setAt] = useState('')
  const seq = useRef(0)
  /** 返回这次请求是否成功（被后来的请求取代时为 false） */
  const run = useCallback(async (body: unknown): Promise<boolean> => {
    const id = ++seq.current
    setBusy(true); setUpdating(false); setError(null)
    try {
      const r = await postResult<T>(url, body, true)
      if (id !== seq.current) return false
      setData(r.data); setAt(r.at); setBusy(false)
      if (r.stale) {
        setUpdating(true)
        const n = await postResult<T>(url, body, false)
        if (id !== seq.current) return false
        setData(n.data); setAt(n.at)
      }
      return true
    } catch (e) {
      if (id === seq.current) setError((e as Error).message)
      return false
    } finally {
      if (id === seq.current) { setBusy(false); setUpdating(false) }
    }
  }, [url])
  return { data, error, busy, updating, at, run }
}
