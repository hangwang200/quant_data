/**
 * 公式编辑器（Lexical）：输入时提示系统因子、自定义因子、原始字段和公式函数，选中后替换掉已输入的前缀。
 *
 * 结构
 *   matchFormulaToken  正则触发器：从光标前的文本里取出正在输入的标识符（核心）
 *   buildOptions       候选词：函数 + 因子 + 字段，按市场 / 用途区分
 *   rankOptions        排序：完全相同 > 前缀 > 下划线分段前缀（ts_rank 里的 rank）> 别名 > 包含 > 中文名
 *   FormulaEditor      LexicalComposer + 纯文本 + 补全菜单 + 受控值同步 + 禁止换行
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { LexicalComposer } from '@lexical/react/LexicalComposer'
import { useLexicalComposerContext } from '@lexical/react/LexicalComposerContext'
import { ContentEditable } from '@lexical/react/LexicalContentEditable'
import { LexicalErrorBoundary } from '@lexical/react/LexicalErrorBoundary'
import { HistoryPlugin } from '@lexical/react/LexicalHistoryPlugin'
import { OnChangePlugin } from '@lexical/react/LexicalOnChangePlugin'
import { PlainTextPlugin } from '@lexical/react/LexicalPlainTextPlugin'
import { LexicalTypeaheadMenuPlugin, MenuOption, type MenuTextMatch } from '@lexical/react/LexicalTypeaheadMenuPlugin'
import {
  $createParagraphNode, $createTextNode, $getRoot, $getSelection, $isRangeSelection, $isTextNode,
  COMMAND_PRIORITY_EDITOR, KEY_ENTER_COMMAND, type EditorState, type TextNode,
} from 'lexical'
import { useMeta } from '../lib/meta'
import { cx } from './ui'

// ---------------- 正则触发器 ----------------
/**
 * 光标前最后一段标识符：以字母、下划线或汉字开头，后面是字母、数字、下划线或汉字。
 * 它前面一个字符不能是字母、数字、下划线或小数点，这样 0.5、1e3、x.y 里的片段不会触发。
 * 汉字用于按中文名搜索（如输入「股息」找到 dividend_yield），选中后会被替换成标识名。
 */
export const TRIGGER_RE = /(^|[^\w.一-龥])([A-Za-z_一-龥][\w一-龥]{0,39})$/
/** 刚好是这些关键字时不弹菜单，免得回车误选（写 and 时不想被替换成 abs） */
const KEYWORDS = new Set(['and', 'or', 'not', 'if', 'else'])

export function matchFormulaToken(textBeforeCursor: string): MenuTextMatch | null {
  const m = TRIGGER_RE.exec(textBeforeCursor)
  if (!m) return null
  const q = m[2]
  if (KEYWORDS.has(q)) return null
  return { leadOffset: m.index + m[1].length, matchingString: q, replaceableString: q }
}

// ---------------- 候选词 ----------------
export type Kind = 'func' | 'custom' | 'factor' | 'field'
const KIND_LABEL: Record<Kind, string> = { func: '函数', custom: '自定义因子', factor: '系统因子', field: '字段' }
const KIND_ORDER: Record<Kind, number> = { func: 0, custom: 1, factor: 2, field: 3 }

interface Fn { sig: string; desc: string; alias?: string[] }
/** 股票公式（截面）可用的函数，与 backend/formula.py 的 _FUNCS 一致 */
const BASE_FUNCS: Record<string, Fn> = {
  abs: { sig: 'abs(x)', desc: '绝对值' },
  log: { sig: 'log(x)', desc: '自然对数' },
  sqrt: { sig: 'sqrt(x)', desc: '平方根' },
  sign: { sig: 'sign(x)', desc: '符号：-1 / 0 / 1' },
  exp: { sig: 'exp(x)', desc: 'e 的 x 次方' },
  min: { sig: 'min(a, b)', desc: '两者取小' },
  max: { sig: 'max(a, b)', desc: '两者取大' },
  clip: { sig: 'clip(x, lo, hi)', desc: '截断到 [lo, hi]' },
  fillna: { sig: 'fillna(x, v)', desc: '缺失值换成 v' },
  where: { sig: 'where(条件, a, b)', desc: '条件为真取 a，否则取 b', alias: ['if', 'iif'] },
  isnull: { sig: 'isnull(x)', desc: '缺失为 1，否则为 0' },
}
const XS_FUNCS: Record<string, Fn> = {
  rank: { sig: 'rank(x)', desc: '截面百分位排名 0–1，越大排名越高', alias: ['cs_rank'] },
  zscore: { sig: 'zscore(x)', desc: '截面去极值（3×MAD）后标准化', alias: ['cs_zscore', 'standardize'] },
  demean: { sig: 'demean(x)', desc: '截面去均值' },
  ind_rank: { sig: 'ind_rank(x)', desc: '行业内百分位排名' },
  ind_zscore: { sig: 'ind_zscore(x)', desc: '行业内标准化', alias: ['neutralize'] },
  top: { sig: 'top(x, n)', desc: 'x 最大的 n 只为 1，其余为 0' },
  bottom: { sig: 'bottom(x, n)', desc: 'x 最小的 n 只为 1，其余为 0' },
}
/** 时间序列函数，只在市场指标融合公式里可用（evaluate_ts），n 为交易日数 */
const TS_FUNCS: Record<string, Fn> = {
  ma: { sig: 'ma(x, n)', desc: 'n 日简单均值', alias: ['ts_mean', 'mean', 'sma'] },
  ema: { sig: 'ema(x, n)', desc: 'n 日指数均值' },
  ts_rank: { sig: 'ts_rank(x, n)', desc: '当前值在过去 n 期中的百分位 0–100' },
  ts_zscore: { sig: 'ts_zscore(x, n)', desc: '相对过去 n 期均值的标准分' },
  ts_max: { sig: 'ts_max(x, n)', desc: '过去 n 期最大值' },
  ts_min: { sig: 'ts_min(x, n)', desc: '过去 n 期最小值' },
  ts_std: { sig: 'ts_std(x, n)', desc: '过去 n 期标准差', alias: ['stddev'] },
  diff: { sig: 'diff(x, n)', desc: '与 n 期前之差', alias: ['delta'] },
  lag: { sig: 'lag(x, n)', desc: 'n 期前的值', alias: ['ref', 'delay', 'shift'] },
  pct_change: { sig: 'pct_change(x, n)', desc: 'n 期变化率 %', alias: ['roc', 'ret'] },
}

export class FormulaOption extends MenuOption {
  name: string
  kind: Kind
  label: string
  detail: string
  alias: string[]
  isFn: boolean
  constructor(name: string, kind: Kind, label: string, detail = '', alias: string[] = []) {
    super(`${kind}:${name}`)
    this.name = name; this.kind = kind; this.label = label; this.detail = detail; this.alias = alias
    this.isFn = kind === 'func'
  }
}

/** mode：stock = 股票因子公式（截面函数）；market = 市场指标融合公式（时间序列函数） */
export type FormulaMode = 'stock' | 'market'

function useFormulaOptions(mode: FormulaMode, names?: Record<string, string>): FormulaOption[] {
  const { meta } = useMeta()
  return useMemo(() => {
    const funcs = { ...BASE_FUNCS, ...(mode === 'stock' ? XS_FUNCS : TS_FUNCS) }
    const out = Object.entries(funcs).map(([k, f]) => new FormulaOption(k, 'func', f.sig, f.desc, f.alias))
    if (names) {   // 调用方给定的词表（如市场指标）
      for (const [k, l] of Object.entries(names)) out.push(new FormulaOption(k, 'factor', l))
      return out
    }
    for (const [k, f] of Object.entries(meta?.factors ?? {})) {
      out.push(new FormulaOption(k, f.group === '自定义' ? 'custom' : 'factor', f.label, [f.group, f.unit].filter(Boolean).join(' · ')))
    }
    for (const [k, l] of Object.entries(meta?.fields ?? {})) if (!meta?.factors[k]) out.push(new FormulaOption(k, 'field', l))
    return out
  }, [meta, mode, names])
}

/** 越小越靠前；不匹配返回 null */
function scoreOf(o: FormulaOption, q: string): number | null {
  const n = o.name.toLowerCase()
  if (n === q) return 0
  if (n.startsWith(q)) return 1
  if (n.split('_').some(p => p.startsWith(q))) return 2   // rank → ind_rank、ts_rank
  if (o.alias.some(a => a.startsWith(q))) return 3        // ts_mean → ma
  if (n.includes(q)) return 4
  if (o.label.toLowerCase().includes(q)) return 5          // 按中文名搜
  return null
}

export function rankOptions(all: FormulaOption[], query: string, limit = 12): FormulaOption[] {
  const q = query.toLowerCase()
  return all
    .map(o => [o, scoreOf(o, q)] as const)
    .filter((x): x is readonly [FormulaOption, number] => x[1] != null)
    .sort((a, b) => a[1] - b[1] || KIND_ORDER[a[0].kind] - KIND_ORDER[b[0].kind] || a[0].name.length - b[0].name.length)
    .slice(0, limit)
    .map(x => x[0])
}

// ---------------- 插件 ----------------
/** 选中后：用候选词替换已输入的前缀。函数补成 name()，光标放进括号；后面已有括号时只补名字 */
function $insertOption(opt: FormulaOption, nodeToReplace: TextNode | null) {
  const next = nodeToReplace?.getNextSibling()
  const hasParen = opt.isFn && $isTextNode(next) && next.getTextContent().startsWith('(')
  const text = opt.isFn && !hasParen ? `${opt.name}()` : opt.name
  const node = $createTextNode(text)
  if (nodeToReplace) nodeToReplace.replace(node)
  else {
    const sel = $getSelection()
    if ($isRangeSelection(sel)) sel.insertNodes([node])
  }
  if (hasParen && $isTextNode(next)) next.select(1, 1)
  else node.select(opt.isFn ? text.length - 1 : text.length, opt.isFn ? text.length - 1 : text.length)
}

function AutocompletePlugin({ options }: { options: FormulaOption[] }) {
  const [editor] = useLexicalComposerContext()
  const [query, setQuery] = useState<string | null>(null)
  const shown = useMemo(() => (query ? rankOptions(options, query) : []), [options, query])
  return (
    <LexicalTypeaheadMenuPlugin<FormulaOption>
      triggerFn={text => matchFormulaToken(text)}
      onQueryChange={setQuery}
      options={shown}
      onSelectOption={(opt, nodeToReplace, close) => {
        editor.update(() => $insertOption(opt, nodeToReplace))
        close()
      }}
      menuRenderFn={(anchorRef, { selectedIndex, selectOptionAndCleanUp, setHighlightedIndex, options: opts }) =>
        anchorRef.current && opts.length ? createPortal(
          <ul role="listbox" className="absolute top-6 left-0 z-50 max-h-72 w-[380px] overflow-auto rounded-lg border border-line-strong bg-surface py-1 text-[12.5px] shadow-xl">
            {opts.map((o, i) => (
              <li key={o.key} ref={el => o.setRefElement(el)} role="option" aria-selected={selectedIndex === i}
                onMouseEnter={() => setHighlightedIndex(i)} onMouseDown={e => e.preventDefault()} onClick={() => selectOptionAndCleanUp(o)}
                className={cx('flex cursor-pointer items-baseline gap-2 px-3 py-1.5', selectedIndex === i && 'bg-accent-soft')}>
                <span className="font-mono font-medium"><Highlight text={o.isFn ? o.label : o.name} q={query ?? ''} /></span>
                <span className="min-w-0 flex-1 truncate text-muted">{o.isFn ? o.detail : o.label}</span>
                <span className={cx('shrink-0 rounded px-1 text-[10.5px]', o.kind === 'func' ? 'bg-accent-soft text-accent-text' : o.kind === 'custom' ? 'bg-warn/15 text-warn' : 'bg-surface-2 text-faint')}>
                  {KIND_LABEL[o.kind]}
                </span>
              </li>
            ))}
            <li className="border-t border-line px-3 pt-1 text-[11px] text-faint">↑↓ 选择 · 回车或 Tab 插入 · Esc 关闭</li>
          </ul>, anchorRef.current) : null}
    />
  )
}

/** 把匹配到的前缀加粗 */
function Highlight({ text, q }: { text: string; q: string }): ReactNode {
  const i = q ? text.toLowerCase().indexOf(q.toLowerCase()) : -1
  if (i < 0) return text
  return <>{text.slice(0, i)}<b className="text-accent-text">{text.slice(i, i + q.length)}</b>{text.slice(i + q.length)}</>
}

/** 公式是一行：回车不换行（补全菜单打开时回车由菜单先处理，用于选中） */
function SingleLinePlugin() {
  const [editor] = useLexicalComposerContext()
  useEffect(() => editor.registerCommand(KEY_ENTER_COMMAND, e => { e?.preventDefault(); return true }, COMMAND_PRIORITY_EDITOR), [editor])
  return null
}

const $setText = (value: string) => {
  const root = $getRoot()
  root.clear()
  root.append($createParagraphNode().append($createTextNode(value)))
}

/** 受控：外部改了 value（如点了「例子」）时重写编辑器内容；自己输入引起的变化不回写，避免光标跳动 */
function ValuePlugin({ value, last }: { value: string; last: React.RefObject<string> }) {
  const [editor] = useLexicalComposerContext()
  useEffect(() => {
    if (value === last.current) return
    last.current = value
    editor.update(() => $setText(value))
  }, [editor, value, last])
  return null
}

// ---------------- 组件 ----------------
export function FormulaEditor({ value, onChange, placeholder, rows = 2, mode = 'stock', names, className }: {
  value: string; onChange: (v: string) => void; placeholder?: string; rows?: number
  mode?: FormulaMode; names?: Record<string, string>; className?: string
}) {
  const options = useFormulaOptions(mode, names)
  const last = useRef(value)
  const initialConfig = useMemo(() => ({
    namespace: 'formula',
    onError: (e: Error) => console.error(e),
    theme: { paragraph: 'm-0' },
    editorState: () => $setText(value),
  }), [])  // eslint-disable-line react-hooks/exhaustive-deps
  const emit = (state: EditorState) => state.read(() => {
    const v = $getRoot().getTextContent().replace(/\s*\n+\s*/g, ' ')   // 粘贴进来的换行变成空格
    if (v === last.current) return
    last.current = v
    onChange(v)
  })
  return (
    <LexicalComposer initialConfig={initialConfig}>
      <div className={cx('relative', className)}>
        <PlainTextPlugin
          contentEditable={<ContentEditable spellCheck={false} aria-label="公式"
            className="field num !h-auto w-full py-2 font-mono text-[12.5px] leading-relaxed break-all whitespace-pre-wrap"
            style={{ minHeight: `${rows * 1.625 + 1}em` }} />}
          placeholder={<div className="pointer-events-none absolute top-2 left-[11px] font-mono text-[12.5px] text-faint">{placeholder}</div>}
          ErrorBoundary={LexicalErrorBoundary} />
        <HistoryPlugin />
        <OnChangePlugin onChange={emit} ignoreSelectionChange />
        <ValuePlugin value={value} last={last} />
        <SingleLinePlugin />
        <AutocompletePlugin options={options} />
      </div>
    </LexicalComposer>
  )
}
