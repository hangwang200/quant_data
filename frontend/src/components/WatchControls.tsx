import { useMemo, useState } from 'react'
import { Badge, Button, cx } from './ui'
import { api } from '../lib/api'
import { useFetch } from '../lib/hooks'

export interface WatchItem { code: string; tags: string[]; val_metric: 'pe_ttm' | 'pb' | null; val_manual: number | null; val_manual_pb: number | null; biz_manual: number | null; fair_pe: number | null; fair_pb: number | null; created_at: string }

export const saveWatch = (code: string, changes: Partial<Omit<WatchItem, 'code' | 'created_at'>>) =>
  api.put<WatchItem>(`/api/watch/${code}`, changes)

/** 取消关注会丢失标签和手动打分，有内容时先确认。返回是否已取消 */
export async function removeWatch(w: WatchItem, name: string) {
  const has = [w.tags.length && '标签', [w.val_manual, w.val_manual_pb, w.biz_manual, w.fair_pe, w.fair_pb].some(v => v != null) && '手动打分和估值'].filter(Boolean).join('和')
  if (has && !window.confirm(`取消关注「${name}」会删除它的${has}（笔记保留），确定吗？`)) return false
  await api.del(`/api/watch/${w.code}`)
  return true
}

export function useWatch() {
  const { data, reload } = useFetch<WatchItem[]>('/api/watch')
  const map = useMemo(() => new Map((data ?? []).map(w => [w.code, w])), [data])
  const allTags = useMemo(() => [...new Set((data ?? []).flatMap(w => w.tags))].sort(), [data])
  const act = async (f: () => Promise<unknown>) => {
    try { await f(); reload() } catch (e) { window.alert(`保存失败：${(e as Error).message}`) }
  }
  const toggle = (code: string, name: string) => act(() => { const w = map.get(code); return w ? removeWatch(w, name) : saveWatch(code, {}) })
  const setTags = (code: string, tags: string[]) => act(() => saveWatch(code, { tags }))
  return { map, allTags, toggle, setTags }
}

export function StarButton({ on, onClick }: { on: boolean; onClick: () => void }) {
  return (
    <button type="button" title={on ? '取消关注' : '加入关注'} aria-label={on ? '取消关注' : '加入关注'} aria-pressed={on}
      onClick={e => { e.stopPropagation(); onClick() }}
      className={cx('cursor-pointer text-[17px] leading-none', on ? 'text-warn' : 'text-faint hover:text-warn')}>{on ? '★' : '☆'}</button>
  )
}

export function TagEditor({ tags, suggestions, onChange }: { tags: string[]; suggestions: string[]; onChange: (t: string[]) => void }) {
  const [text, setText] = useState('')
  const add = (t: string) => { const v = t.trim(); setText(''); if (v && !tags.includes(v)) onChange([...tags, v]) }
  const rest = suggestions.filter(s => !tags.includes(s) && s.includes(text.trim()))
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {tags.map(t => (
        <button key={t} type="button" title="删除标签" className="cursor-pointer" onClick={() => onChange(tags.filter(x => x !== t))}><Badge tone="accent">{t} ×</Badge></button>
      ))}
      <input className="field h-7 w-40 px-2 text-[12px]" placeholder="+ 标签，回车添加" maxLength={20} value={text}
        onChange={e => setText(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) add(text) }} />
      {rest.slice(0, 8).map(s => (
        <button key={s} type="button" onClick={() => add(s)} className="cursor-pointer rounded-md border border-dashed border-line-strong px-1.5 text-[12px] text-faint hover:text-text">{s}</button>
      ))}
    </div>
  )
}

/** 个股页标题下方：关注按钮 + 标签 */
export function WatchBar({ code, name }: { code: string; name: string }) {
  const w = useWatch()
  const item = w.map.get(code)
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2.5">
      <Button variant="ghost" className="h-7 px-2.5" onClick={() => w.toggle(code, name)}><span className={item ? 'text-warn' : ''}>{item ? '★' : '☆'}</span>{item ? '已关注' : '关注'}</Button>
      {item && <TagEditor tags={item.tags} suggestions={w.allTags} onChange={t => w.setTags(code, t)} />}
    </div>
  )
}
