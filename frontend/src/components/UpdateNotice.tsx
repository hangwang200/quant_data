import { useEffect, useState } from 'react'

const entry = (html: string) => /assets\/index-[\w-]+\.js/.exec(html)?.[0]

/** 页面开着的时候后端换了新版前端，这个标签页仍在运行旧代码：切回页面时检查并提示刷新 */
export function UpdateNotice() {
  const [stale, setStale] = useState(false)
  useEffect(() => {
    if (import.meta.env.DEV) return
    const mine = entry(document.documentElement.innerHTML)
    const check = async () => {
      if (document.hidden) return
      try { const now = entry(await (await fetch('/', { cache: 'no-store' })).text()); if (mine && now && now !== mine) setStale(true) } catch { /* 后端没开 */ }
    }
    window.addEventListener('focus', check)
    document.addEventListener('visibilitychange', check)
    const t = window.setInterval(check, 60_000)
    return () => { window.removeEventListener('focus', check); document.removeEventListener('visibilitychange', check); window.clearInterval(t) }
  }, [])
  if (!stale) return null
  return (
    <button onClick={() => window.location.reload()} className="mb-4 w-full cursor-pointer rounded-xl border border-accent bg-accent-soft px-4 py-2.5 text-left text-[13px] text-accent-text">
      页面有更新，你看到的还是旧版本。点这里刷新
    </button>
  )
}
