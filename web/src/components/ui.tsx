import { useEffect, useRef, type ReactNode } from 'react';
import { X } from 'lucide-react';
import type { Json, JsonObject, Stage } from '../types';
import { useWorkspaceFeedback } from '../workspace';

export const listLines = (text: string) => text.split('\n').map(line => line.trim()).filter(Boolean);
export const nullable = (text: string) => text.trim() || null;

export function parseObject(text: string, label: string): JsonObject {
  let value: unknown;
  try { value = JSON.parse(text.replace(/^\uFEFF/, '')); }
  catch { throw new Error(`${label} must be valid JSON.`); }
  if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new Error(`${label} must be a JSON object.`);
  return value as JsonObject;
}

export function Badge({ children, tone = 'slate' }: { children: ReactNode; tone?: 'slate' | 'amber' | 'emerald' | 'red' | 'blue' }) {
  const tones = {
    slate: 'bg-slate-100 text-slate-700', amber: 'bg-amber-100 text-amber-900', emerald: 'bg-emerald-100 text-emerald-900',
    red: 'bg-red-100 text-red-800', blue: 'bg-sky-100 text-sky-900',
  };
  return <span className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-semibold ${tones[tone]}`}>{children}</span>;
}

export function StageBadge({ stage }: { stage: Stage }) {
  const tone = stage === 'APPLY_BLOCKED' || stage === 'OUTCOME_UNKNOWN' ? 'amber' :
    stage === 'SUBMITTED' || stage === 'CLOSED' || stage === 'TRACKING' ? 'emerald' :
      stage === 'INBOX' || stage === 'ARCHIVED' ? 'slate' : 'blue';
  return <Badge tone={tone}>{stage}</Badge>;
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return <label className="grid gap-1.5 text-sm font-medium text-slate-700">
    <span>{label}</span>{children}{hint && <span className="text-xs font-normal text-slate-500">{hint}</span>}
  </label>;
}

export function Notice({ children, kind = 'info' }: { children: ReactNode; kind?: 'info' | 'error' | 'warning' | 'success' }) {
  const styles = { info: 'bg-slate-100 text-slate-700', error: 'bg-red-50 text-red-900 border-red-200',
    warning: 'bg-amber-50 text-amber-950 border-amber-200', success: 'bg-emerald-50 text-emerald-950 border-emerald-200' };
  return <div role={kind === 'error' ? 'alert' : undefined} className={`break-words rounded-lg border border-transparent px-3.5 py-3 text-sm ${styles[kind]}`}>{children}</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-600">{children}</div>;
}

export function LoadState({ error }: { error: string }) {
  return error ? <Notice kind="error">{error}</Notice> : <div role="status" className="text-sm text-slate-500">Loading…</div>;
}

export function Modal({ title, note, children, onClose, wide, drawer }: {
  title: string; note?: string; children: ReactNode; onClose?: () => void; wide?: boolean; drawer?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const feedback = useWorkspaceFeedback();
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={ref} aria-label={title} onCancel={event => { event.preventDefault(); onClose?.(); }}
    className={`max-h-[90dvh] w-[calc(100%-2rem)] overflow-y-auto rounded-2xl border border-slate-200 bg-white p-0 text-slate-900 shadow-2xl backdrop:bg-slate-950/55 ${wide ? 'max-w-3xl' : 'max-w-lg'} ${drawer ? 'mr-0 h-dvh max-h-none rounded-r-none' : ''}`}>
    <div className="flex items-start justify-between gap-3 border-b border-slate-200 p-5">
      <div><h2 className="text-lg font-semibold">{title}</h2>{note && <p className="mt-1 text-sm text-slate-600">{note}</p>}</div>
      {onClose && <button type="button" className="btn-icon" onClick={onClose} aria-label="Close dialog"><X size={18} /></button>}
    </div>
    <div className="stack p-5">
      {feedback && <Notice kind={feedback.error ? 'error' : 'success'}><span role={feedback.error ? undefined : 'status'}>{feedback.text}</span></Notice>}
      {children}
    </div>
  </dialog>;
}

export function JsonView({ value }: { value: Json }) {
  return <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-100 p-3 text-xs text-slate-700">{JSON.stringify(value, null, 2)}</pre>;
}

export function DownloadPdf({ url, filename, label = 'Download Exact PDF' }: { url?: string; filename: string | null; label?: string }) {
  return url && filename ? <a className="btn" href={url} download={filename}>{label}</a>
    : <button type="button" className="btn" disabled>{label}</button>;
}
