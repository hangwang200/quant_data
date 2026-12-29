import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader } from '../components/ui'
import { Highlight, NoteForm, NoteItem, type Note } from '../components/Notes'
import { StockSearch } from '../components/StockSearch'
import { useFetch } from '../lib/hooks'
import { byMarket } from '../lib/market'
import { shortCode } from '../lib/format'
import type { Row } from '../lib/api'

export default function Notes() {
  const [text, setText] = useState('')
  const [q, setQ] = useState('')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [all, setAll] = useState(false)
  const [target, setTarget] = useState<Row | null>(null)
  useEffect(() => { const t = setTimeout(() => setQ(text.trim()), 200); return () => clearTimeout(t) }, [text])
  const p = new URLSearchParams({ q, ...(start && { start }), ...(end && { end }), ...(all && { all_markets: 'true' }) })
  const { data, error, reload } = useFetch<Note[]>(`/api/notes?${p}`)
  const filtered = !!(q || start || end)
  return (
    <>
      <PageHeader eyebrow="Notes" title="公司笔记" desc="按关键字查找全部笔记：正文、公司名、代码和标签都会匹配" />
      <Card className="mb-4" title="写笔记" extra={<StockSearch placeholder="选择公司…" onSelect={setTarget} />}>
        {target ? (
          <>
            <div className="mb-2 text-[13px]"><b>{target.name}</b> <span className="num text-faint">{shortCode(target.code)}</span></div>
            <NoteForm key={target.code} code={target.code} onSaved={reload} />
          </>
        ) : <div className="py-3 text-[13px] text-faint">先在右侧搜索并选择公司；个股看板和关注看板里也可以直接记笔记。</div>}
      </Card>
      <Card title={data ? `${filtered ? '查找结果' : '全部笔记'} · ${data.length} 条` : '笔记'}>
        <div className="flex flex-wrap items-center gap-2.5 text-[12px] text-muted">
          <input className="field min-w-56 flex-1 text-[13px]" placeholder="关键字，空格分隔表示同时包含" value={text} onChange={e => setText(e.target.value)} />
          <label className="flex items-center gap-1.5">记录日期<input type="date" className="field num" value={start} onChange={e => setStart(e.target.value)} /></label>
          <label className="flex items-center gap-1.5">至<input type="date" className="field num" value={end} onChange={e => setEnd(e.target.value)} /></label>
          <label className="flex cursor-pointer items-center gap-1.5"><input type="checkbox" checked={all} onChange={e => setAll(e.target.checked)} />同时查{byMarket({ cn: '港股、美股', hk: ' A 股、美股', us: ' A 股、港股' })}</label>
        </div>
        {error ? <div className="mt-3"><ErrorBox error={error} /></div> : !data ? <Loading /> : !data.length ? <Empty text={filtered ? '没有匹配的笔记' : '还没有笔记'} /> :
          data.map(n => (
            <NoteItem key={n.id} note={n} q={q} onChanged={reload} head={(
              <>
                <Link to={`/stock/${n.code}`} className="text-[13px] font-semibold text-accent-text hover:underline"><Highlight text={n.name} q={q} /></Link>
                <span className="num"><Highlight text={shortCode(n.code)} q={q} /></span>
                {n.tags.map(t => <Badge key={t} tone="accent">{t}</Badge>)}
              </>
            )} />
          ))}
      </Card>
    </>
  )
}
