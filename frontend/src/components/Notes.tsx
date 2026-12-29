import { useState, type ReactNode } from 'react'
import { Button, ErrorBox, Loading } from './ui'
import { api } from '../lib/api'
import { useFetch } from '../lib/hooks'

export interface Note { id: number; code: string; market: 'cn' | 'us' | 'hk'; name: string; tags: string[]; content: string; created_at: string; updated_at: string | null }

/** 标出命中的关键字（空格分隔，不分大小写） */
export function Highlight({ text, q }: { text: string; q: string }) {
  const words = q.split(/\s+/).filter(Boolean).map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  if (!words.length) return <>{text}</>
  return <>{text.split(new RegExp(`(${words.join('|')})`, 'gi')).map((s, i) => (i % 2 ? <mark key={i} className="rounded-sm bg-warn-soft px-0.5 text-warn">{s}</mark> : s))}</>
}

export function NoteForm({ code, onSaved, rows = 3 }: { code: string; onSaved: () => void; rows?: number }) {
  const [text, setText] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const save = async () => {
    if (!text.trim() || busy) return
    setBusy(true); setErr(null)
    try { await api.post('/api/notes', { code, content: text }); setText(''); onSaved() }
    catch (e) { setErr((e as Error).message) }
    finally { setBusy(false) }
  }
  return (
    <div>
      <textarea className="field w-full py-2 leading-relaxed" rows={rows} value={text} placeholder="记录看法、数据、跟踪事项…" onChange={e => setText(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) save() }} />
      <div className="mt-1.5 flex items-center justify-between text-[12px] text-faint">Ctrl + Enter 保存，自动记录时间
        <Button onClick={save} disabled={busy || !text.trim()}>保存笔记</Button></div>
      {err && <div className="mt-2"><ErrorBox error={err} /></div>}
    </div>
  )
}

export function NoteItem({ note, q = '', head, onChanged }: { note: Note; q?: string; head?: ReactNode; onChanged: () => void }) {
  const [edit, setEdit] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const act = async (f: () => Promise<unknown>) => {
    setErr(null)
    try { await f(); setEdit(null); onChanged() } catch (e) { setErr((e as Error).message) }
  }
  return (
    <article className="border-b border-line py-3.5 last:border-0">
      <div className="mb-1.5 flex flex-wrap items-center gap-2.5 text-[12px] text-faint">
        {head}
        <time className="num">{note.created_at.slice(0, 16)}</time>
        {note.updated_at && <span className="num">修改于 {note.updated_at.slice(0, 16)}</span>}
        <span className="ml-auto flex gap-3">
          <button className="cursor-pointer hover:text-text" onClick={() => setEdit(edit == null ? note.content : null)}>{edit == null ? '编辑' : '取消'}</button>
          <button className="cursor-pointer hover:text-up" onClick={() => { if (window.confirm('删除这条笔记？删除后无法恢复。')) act(() => api.del(`/api/notes/${note.id}`)) }}>删除</button>
        </span>
      </div>
      {edit == null ? <p className="text-[14px] leading-relaxed break-words whitespace-pre-wrap"><Highlight text={note.content} q={q} /></p> : (
        <div>
          <textarea className="field w-full py-2 leading-relaxed" rows={5} value={edit} onChange={e => setEdit(e.target.value)} />
          <Button className="mt-1.5" disabled={!edit.trim()} onClick={() => act(() => api.patch(`/api/notes/${note.id}`, { content: edit }))}>保存修改</Button>
        </div>
      )}
      {err && <div className="mt-2"><ErrorBox error={err} /></div>}
    </article>
  )
}

/** 单个公司的笔记：新增 + 关键字查找 + 列表 */
export function NotesPanel({ code, onChanged }: { code: string; onChanged?: () => void }) {
  const [q, setQ] = useState('')
  const { data, error, reload } = useFetch<Note[]>(`/api/notes?code=${encodeURIComponent(code)}`)
  const changed = () => { reload(); onChanged?.() }
  const words = q.toLowerCase().split(/\s+/).filter(Boolean)
  const rows = (data ?? []).filter(n => words.every(w => n.content.toLowerCase().includes(w)))
  return (
    <div>
      <NoteForm code={code} onSaved={changed} />
      {error ? <ErrorBox error={error} /> : !data ? <Loading /> : data.length > 0 && (
        <>
          <input className="field mt-3 w-full" placeholder={`在 ${data.length} 条笔记中查找，空格分隔多个关键字`} value={q} onChange={e => setQ(e.target.value)} />
          {rows.map(n => <NoteItem key={n.id} note={n} q={q} onChanged={changed} />)}
          {!rows.length && <div className="py-6 text-center text-faint">没有匹配的笔记</div>}
        </>
      )}
    </div>
  )
}
