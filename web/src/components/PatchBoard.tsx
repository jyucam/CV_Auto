import { useEffect, useState } from 'react';
import { diffWords } from 'diff';
import type { CLPatch, CoverLetterDocument, CVDocument, FixClass, Patch, PatchDecision } from '../types';
import { Badge, Empty, Field, Modal } from './ui';

export function FixClassBadge({ value }: { value: FixClass }) {
  return <Badge tone={value === 'auto_fixable' ? 'emerald' : value === 'needs_user_input' ? 'amber' : 'blue'}>{value.replaceAll('_', ' ')}</Badge>;
}

export function PatchBoard<P extends Patch | CLPatch>({ patches, document: doc, busy, decide, title = 'Patch proposals' }: {
  patches: P[]; document: CVDocument | CoverLetterDocument; busy?: boolean; title?: string;
  decide?: (patch: P, decision: PatchDecision, text?: string, onSaved?: () => void) => void;
}) {
  const [selected, setSelected] = useState<number>();
  const [editing, setEditing] = useState<P>();
  const [text, setText] = useState('');
  const active = decide ? patches.find(patch => patch.id === selected) ?? patches.find(patch => patch.decision === 'pending') ?? patches[0] : undefined;
  const fields = 'paragraphs' in doc ? doc.paragraphs : doc.sections.flatMap(section => section.bullets);
  const originals = new Map(fields.map(({ id, text }) => [id, text]));
  const canEdit = (patch: P) => patch.op !== 'delete' && patch.grounding !== 'rejected';
  function edit(patch: P) {
    setSelected(patch.id);
    setEditing(patch);
    setText(patch.final_text ?? patch.new_text ?? '');
  }

  useEffect(() => {
    function keydown(event: KeyboardEvent) {
      if (!decide || !active || active.decision === 'autofixed' || busy || editing || event.repeat || event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey ||
        document.querySelector('dialog[open]') || (event.target instanceof Element && event.target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])'))) return;
      const key = event.key.toLowerCase();
      if (key === 'a' && active.grounding === 'grounded' && active.decision !== 'staged') decide(active, 'staged');
      else if (key === 'r' && active.decision !== 'rejected') decide(active, 'rejected');
      else if (key === 'e' && canEdit(active)) edit(active);
      else return;
      event.preventDefault();
    }
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [active, busy, decide, editing]);

  return <section className="stack">
    <div><h3 className="section-title">{title}</h3>{decide && <p className="text-xs text-slate-600">Select a card for shortcuts: <kbd>a</kbd> accept · <kbd>r</kbd> reject · <kbd>e</kbd> edit.</p>}</div>
    {!patches.length && <Empty>No patches for this version.</Empty>}
    {patches.map(patch => {
      const target = 'target_paragraph' in patch ? patch.target_paragraph : patch.target_bullet;
      const current = originals.get(target ?? '') ?? '';
      const replacement = patch.op === 'delete' ? '' : patch.final_text ?? patch.new_text ?? '';
      // Insertions leave the target unchanged; only the inserted text belongs in the diff.
      const changes = diffWords(patch.op === 'insert_after' ? '' : current, replacement);
      const label = `#${patch.id} · ${patch.op.replaceAll('_', ' ')}`;
      return <article key={patch.id} className={`grid gap-2.5 rounded-xl border p-3 ${active?.id === patch.id ? 'border-slate-500 bg-slate-50' : 'border-slate-200'}`}>
        <div className="actions">
          {decide && patch.decision !== 'autofixed' ? <button className="mr-auto text-left text-sm font-semibold underline-offset-2 hover:underline"
            type="button" aria-pressed={active?.id === patch.id} onClick={() => setSelected(patch.id)}>{label}</button> :
            <span className="mr-auto text-sm font-semibold">{label}</span>}
          <FixClassBadge value={patch.fix_class} />
          <Badge tone={patch.grounding === 'grounded' ? 'emerald' : patch.grounding === 'needs_fact' ? 'amber' : 'red'}>{patch.grounding}</Badge>
          {patch.decision !== 'pending' && <Badge tone={patch.decision === 'autofixed' ? 'emerald' : 'slate'}>{patch.decision === 'autofixed' ? 'auto-fixed' : patch.decision}</Badge>}
          <Badge tone={patch.line_delta != null && patch.line_delta > 0 ? 'amber' : 'slate'}>
            {patch.line_delta == null ? 'No line estimate' : `${patch.line_delta > 0 ? '+' : ''}${patch.line_delta} lines`}
          </Badge>
        </div>
        {target && <div className="mono text-slate-600">{target}</div>}
        {patch.op === 'insert_after' && <p className="text-xs text-slate-600">After: {current}</p>}
        {patch.grounding === 'rejected' && !patch.new_text && patch.op !== 'delete' ? <p className="text-sm text-slate-600">Proposal withheld by local validation.</p> :
          <p className="whitespace-pre-wrap break-words text-sm leading-relaxed" aria-label="Word-level diff">{changes.map((change, index) => change.added ?
            <ins key={index} className="rounded bg-emerald-100 text-emerald-950 no-underline">{change.value}</ins> : change.removed ?
              <del key={index} className="rounded bg-red-100 text-red-900">{change.value}</del> : <span key={index}>{change.value}</span>)}</p>}
        {patch.fixes_json.length > 0 && <p className="text-xs text-slate-600">Fixes: {patch.fixes_json.join(', ')}</p>}
        {decide && patch.decision !== 'autofixed' && <div className="actions">
          <button className="btn" disabled={busy || patch.grounding !== 'grounded' || patch.decision === 'staged'} onClick={() => { setSelected(patch.id); decide(patch, 'staged'); }}>Accept <kbd>a</kbd></button>
          <button className="btn" disabled={busy || patch.decision === 'rejected'} onClick={() => { setSelected(patch.id); decide(patch, 'rejected'); }}>Reject <kbd>r</kbd></button>
          <button className="btn" disabled={busy || !canEdit(patch)} onClick={() => edit(patch)}>Edit <kbd>e</kbd></button>
        </div>}
      </article>;
    })}
    {editing && decide && <Modal title="Edit patch proposal" onClose={busy ? undefined : () => setEditing(undefined)}
      note="The server checks the replacement against its evidence and recalculates the line delta before staging it.">
      <form className="stack" onSubmit={event => { event.preventDefault(); decide(editing, 'edited', text.trim(), () => setEditing(undefined)); }}>
        <Field label="Replacement text"><textarea className="input" value={text} required rows={4} onChange={event => setText(event.target.value)} /></Field>
        <button className="btn-primary self-start" disabled={busy || !text.trim()}>Stage edited patch</button>
      </form>
    </Modal>}
  </section>;
}
