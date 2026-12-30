import type { AutofixResult, CVDocument } from '../types';
import { PatchBoard } from './PatchBoard';
import { Notice } from './ui';

export interface AutofixRun { reviewId: number; before: CVDocument; result: AutofixResult }

type HoldReason = AutofixResult['held'][number]['reason'];
const holdLabels: Record<HoldReason, string> = {
  unsupported_op: 'Only replacements can be auto-fixed',
  not_pending: 'Already decided',
  needs_user_input: 'Needs your input',
  structural: 'Structural change',
  rejected: 'Rejected by evidence checks',
  question_blocked: 'Blocked by an info question',
  needs_fact: 'Needs supporting facts',
  verb_inflation: 'Introduces an unsupported leadership claim',
  bullet_conflict: 'Conflicting edits to the same bullet',
  overflow_or_ats: 'Exceeds one page or fails the ATS text check',
};

export function AutofixSummary({ run: { result, before } }: { run: AutofixRun }) {
  const held = new Map<HoldReason, number[]>();
  for (const { patch_id, reason } of result.held) {
    const ids = held.get(reason);
    if (ids) ids.push(patch_id); else held.set(reason, [patch_id]);
  }
  return <section className="stack" aria-label="Auto-Fix results">
    <Notice kind={result.applied.length ? 'success' : 'info'}>
      <div role="status"><strong>Auto-Fix: {result.applied.length} applied · {result.held.length} held.</strong>
        {result.applied.length === 0 && <p>No new CV version was created.</p>}</div>
      {held.size > 0 && <ul className="mt-1 list-disc pl-5">{[...held].map(([reason, ids]) =>
        <li key={reason}>{holdLabels[reason]} ({ids.map(id => `#${id}`).join(', ')})</li>)}</ul>}
    </Notice>
    {result.applied.length > 0 && <PatchBoard title="Applied changes" patches={result.applied} document={before} />}
  </section>;
}
