import { Component, type ReactNode } from 'react'
import { HashRouter, NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { ThemeProvider, useTheme } from './lib/theme'
import { MetaProvider, useMeta } from './lib/meta'
import { cx, ErrorBox, Segmented } from './components/ui'
import { byMarket, isCn, isHk, isUs, market, setMarket } from './lib/market'
import Overview from './pages/Overview'
import Stock from './pages/Stock'
import Compare from './pages/Compare'
import Screener from './pages/Screener'
import Backtest from './pages/Backtest'
import Financials from './pages/Financials'
import Analysis from './pages/Analysis'
import Formulas from './pages/Formulas'
import DataAdmin from './pages/DataAdmin'
import StBoard from './pages/StBoard'
import CbBoard from './pages/CbBoard'
import Watch from './pages/Watch'
import Notes from './pages/Notes'
import Ah from './pages/Ah'
import { UpdateNotice } from './components/UpdateNotice'

const NAV = [
  { to: '/', label: '市场总览', icon: 'M3 13h4v8H3zM10 8h4v13h-4zM17 3h4v18h-4z' },
  { to: '/stock', label: '个股看板', icon: 'M3 17l5-6 4 4 9-11M14 4h7v7' },
  { to: '/watch', label: '关注看板', icon: 'M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z' },
  { to: '/notes', label: '公司笔记', icon: 'M5 3h10l4 4v14H5zM8 9h8M8 13h8M8 17h5' },
  { to: '/ah', label: 'AH 溢价', icon: 'M4 18l5-12 5 12M6 14h6M17 6v12M21 6v12M17 12h4' },
  { to: '/compare', label: '公司对比', icon: 'M4 6h7v12H4zM13 10h7v8h-7z' },
  { to: '/screener', label: '选股器', icon: 'M3 5h18l-7 8v6l-4 2v-8z' },
  { to: '/analysis', label: '因子分析', icon: 'M4 20h16M6 16v-4M10 16V8M14 16v-6M18 16V4' },
  { to: '/formulas', label: '公式因子', icon: 'M5 4h6M8 4v16M5 20h6M14 8l6 8M20 8l-6 8' },
  { to: '/backtest', label: '因子回测', icon: 'M4 19V5M4 19h16M8 15l4-4 3 3 5-6' },
  { to: '/financials', label: '财报数据', icon: 'M6 3h9l4 4v14H6zM9 12h7M9 16h7M9 8h3' },
  { to: '/cb', label: '可转债', icon: 'M4 18h16M6 18V9l6-5 6 5v9M10 18v-5h4v5' },
  { to: '/st', label: 'ST 看板', icon: 'M12 3l10 18H2zM12 10v5M12 18v.5' },
  { to: '/data', label: '数据管理', icon: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3' },
]

/** ST、可转债只有 A 股；AH 溢价不适用于美股 */
const nav = NAV.filter(n => (isCn || (n.to !== '/st' && n.to !== '/cb')) && (!isUs || n.to !== '/ah'))

function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 24 24" className="h-[18px] w-[18px]" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round">
      <path d={d} />
    </svg>
  )
}

function MarketSwitch() {
  return <Segmented value={market} onChange={m => setMarket(m)} options={[{ value: 'cn', label: 'A 股' }, { value: 'hk', label: '港股' }, { value: 'us', label: '美股' }]} />
}

function Sidebar() {
  const { meta } = useMeta()
  const { mode, toggle } = useTheme()
  return (
    <aside className="sticky top-0 hidden h-screen w-[232px] shrink-0 flex-col border-r border-line bg-surface px-4 py-5 lg:flex">
      <div className="mb-8 flex items-center gap-2.5 px-2">
        <img src="/favicon.svg" className="h-8 w-8" alt="" />
        <div>
          <div className="text-[15px] font-bold tracking-tight">Factor Lab</div>
          <div className="text-[11px] text-faint">{byMarket({ cn: 'A 股', hk: '港股', us: '美股' })}因子实验室</div>
        </div>
      </div>
      <div className="mb-5 px-2"><MarketSwitch /></div>
      <div className="eyebrow mb-2 px-2">工作台</div>
      <nav className="flex flex-col gap-0.5">
        {nav.map(n => (
          <NavLink key={n.to} to={n.to} end={n.to === '/'}
            className={({ isActive }) => cx('flex items-center gap-2.5 rounded-lg px-3 py-2 text-[14px] transition',
              isActive ? 'bg-accent-soft font-semibold text-accent-text' : 'text-muted hover:bg-surface-2 hover:text-text')}>
            <Icon d={n.icon} />{n.label}
          </NavLink>
        ))}
      </nav>
      <div className="mt-auto space-y-3">
        <button onClick={toggle} className="flex w-full cursor-pointer items-center justify-between rounded-lg border border-line px-3 py-2 text-[13px] text-muted hover:bg-surface-2">
          <span>{mode === 'light' ? '浅色模式' : '深色模式'}</span><span>{mode === 'light' ? '☀' : '☾'}</span>
        </button>
        <div className="rounded-lg bg-surface-2 px-3 py-2.5 text-[12px] leading-relaxed text-muted">
          <div className="flex items-center gap-1.5">
            <span className={cx('h-1.5 w-1.5 rounded-full', meta?.ready ? 'bg-down' : 'bg-warn')} />
            {meta?.ready ? '本地数据已就绪' : '等待数据'}
          </div>
          {meta?.ready && <div className="num text-faint">{meta.n_stocks} 只 · 截至 {meta.end}</div>}
        </div>
      </div>
    </aside>
  )
}

function MobileNav() {
  return (
    <nav className="sticky top-0 z-40 flex gap-1 overflow-x-auto border-b border-line bg-surface px-3 py-2 lg:hidden">
      <div className="shrink-0"><MarketSwitch /></div>
      {nav.map(n => (
        <NavLink key={n.to} to={n.to} end={n.to === '/'}
          className={({ isActive }) => cx('shrink-0 rounded-md px-3 py-1.5 text-[13px]', isActive ? 'bg-accent-soft text-accent-text' : 'text-muted')}>
          {n.label}
        </NavLink>
      ))}
    </nav>
  )
}

/** 单个页面渲染出错时只影响该页面，并显示错误信息，而不是整个应用白屏 */
class PageBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) { return { error } }
  render() {
    return this.state.error ? <ErrorBox error={`页面渲染出错：${this.state.error.message}`} /> : this.props.children
  }
}

function Shell() {
  const loc = useLocation()
  const { meta, error } = useMeta()
  return (
    <div className="flex min-h-full">
      <Sidebar />
      <main className="min-w-0 flex-1">
        <MobileNav />
        <div className="mx-auto max-w-[1360px] px-4 py-7 sm:px-8">
          <UpdateNotice />
          {error && <div className="mb-4"><ErrorBox error={`无法连接后端：${error}`} /></div>}
          {meta && !meta.ready && <div className="mb-4"><ErrorBox error={`数据尚未就绪，请先运行：python -m backend.cli ${byMarket({ cn: 'etl', hk: 'hk', us: 'us' })}`} /></div>}
          {isUs && (
            <div className="mb-4 rounded-xl border border-line bg-surface-2 px-4 py-2.5 text-[12px] leading-relaxed text-muted">
              美股（标普500 + 纳斯达克100）：金额为美元（非美国公司财报按汇率折算）；财报按自然年累计（财季归到最近的季末）。
              部分退市公司缺行情或财报，估值、质量类回测结果偏乐观；基准为价格指数，不含股息。
            </div>
          )}
          {isHk && (
            <div className="mb-4 rounded-xl border border-line bg-surface-2 px-4 py-2.5 text-[12px] leading-relaxed text-muted">
              港股：中证港股通综合成分 + 全部 A+H 公司（恒生综合指数的完整名单不公开，以此代替）。金额为港元；市值含 A 股股本。
              只有当前名单，没有历史成分和已退市公司，<b>回测结果偏乐观</b>；财报按最迟披露日起可用。
            </div>
          )}
          {meta?.partial && (
            <div className="mb-4 rounded-xl border border-warn/40 bg-warn-soft px-4 py-2.5 text-[12px] leading-relaxed text-warn">
              {meta.partial.date} 只更新了 {meta.partial.n} 只股票（通常约 {meta.partial.full} 只），选股、排名等最新截面不完整；最近一个完整交易日是 {meta.partial.full_date}。运行全量更新后恢复。
            </div>
          )}
          <PageBoundary key={loc.pathname}>
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/stock" element={<Stock />} />
            <Route path="/stock/:code" element={<Stock />} />
            <Route path="/watch" element={<Watch />} />
            <Route path="/ah" element={<Ah />} />
            <Route path="/notes" element={<Notes />} />
            <Route path="/compare" element={<Compare />} />
            <Route path="/screener" element={<Screener />} />
            <Route path="/backtest" element={<Backtest />} />
            <Route path="/financials" element={<Financials />} />
            <Route path="/analysis" element={<Analysis />} />
            <Route path="/formulas" element={<Formulas />} />
            <Route path="/st" element={<StBoard />} />
            <Route path="/cb" element={<CbBoard />} />
            <Route path="/data" element={<DataAdmin />} />
          </Routes>
          </PageBoundary>
        </div>
      </main>
    </div>
  )
}

export default function App() {
  return (
    <ThemeProvider>
      <MetaProvider>
        <HashRouter>
          <Shell />
        </HashRouter>
      </MetaProvider>
    </ThemeProvider>
  )
}
