import type { CoverLetterVersion, CVVersion, DocumentType } from '../types';
import { Badge, Empty, Notice } from './ui';

export const documentLabels = { cv: 'CV', cover_letter: 'Cover Letter' } as const;

export function DocumentPreview({ kind, pdf, empty = 'Loading authenticated PDF…', compact }: {
  kind: DocumentType; pdf?: { url?: string; error?: string }; empty?: string; compact?: boolean;
}) {
  return pdf?.url ? <iframe className={`${compact ? 'h-96' : 'h-[min(72dvh,58rem)] min-h-96'} w-full rounded-lg border border-slate-200 bg-slate-100`}
    src={pdf.url} title={`Exact ${documentLabels[kind]} PDF preview`} /> : pdf?.error ? <Notice kind="error">{pdf.error}</Notice> : <Empty>{empty}</Empty>;
}

export function LayoutMeter({ version, kind }: { version: CVVersion | CoverLetterVersion; kind: DocumentType }) {
  const { pages, overflow_lines, slack_lines, ats_text_ok, pdf_sha256 } = version;
  const overflow = (pages ?? 0) > 1 || (overflow_lines ?? 0) > 0;
  // Usable height divided by line pitch in the two Typst templates.
  const capacity = kind === 'cv' ? 766 / 12 : 738 / 15;
  const used = overflow ? 100 : slack_lines == null ? 0 : Math.max(0, (1 - slack_lines / capacity) * 100);
  return <div className="grid gap-2 rounded-lg bg-slate-50 p-3">
    <div className="flex flex-wrap items-center justify-between gap-1"><h3 className="text-sm font-semibold">Exact 1-page layout</h3>
      <Badge tone={overflow ? 'red' : pages === 1 ? 'emerald' : 'slate'}>{pages == null ? 'Not measured' : `${pages} ${pages === 1 ? 'page' : 'pages'}`}</Badge>
    </div>
    <div className="grid grid-cols-2 gap-1.5 text-xs text-slate-700">
      <span>Slack: <b>{slack_lines ?? '—'}</b> lines</span><span>Overflow: <b>{overflow_lines ?? '—'}</b> lines</span>
    </div>
    {pages != null && <div className="h-1.5 overflow-hidden rounded-full bg-slate-200" role="meter" aria-label="First page usage"
      aria-valuemin={0} aria-valuemax={100} aria-valuenow={used} aria-valuetext={overflow ? `${overflow_lines ?? 'Unknown'} lines overflow` : `${slack_lines ?? 'Unknown'} lines slack`}>
      <div className={`h-full ${overflow ? 'bg-red-500' : 'bg-emerald-500'}`} style={{ width: `${used}%` }} />
    </div>}
    <div className="actions text-xs"><Badge tone={ats_text_ok === 1 ? 'emerald' : ats_text_ok === 0 ? 'red' : 'slate'}>
      ATS text: {ats_text_ok === 1 ? 'OK' : ats_text_ok === 0 ? 'failed' : 'unknown'}</Badge>
      <span className="mono">SHA-256 {pdf_sha256 ? `${pdf_sha256.slice(0, 12)}…` : '—'}</span>
    </div>
  </div>;
}
