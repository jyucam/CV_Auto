import { useState } from 'react';
import { Badge, Field } from './ui';

export const severityTones = { blocker: 'red', high: 'amber', medium: 'blue', low: 'slate' } as const;

export function ReviewRoundBadge({ review }: { review: { prompt_ver: string; round: number } }) {
  const directed = review.prompt_ver === 'prompt_edit.v1' || review.prompt_ver === 'cl_prompt_edit.v1';
  return <Badge tone="blue">{directed ? 'Prompt Edit' : `Round ${review.round}`}</Badge>;
}

export function StrictRedaction({ checked, change, disabled }: { checked: boolean; change: (checked: boolean) => void; disabled: boolean }) {
  return <label className="actions text-sm text-slate-700" title="Also mask organisations from your profile.">
    <input type="checkbox" checked={checked} disabled={disabled} onChange={event => change(event.target.checked)} /> Strict redaction
  </label>;
}

export function DirectedEditForm({ label, placeholder, disabled, propose }: {
  label: string; placeholder: string; disabled: boolean; propose: (instruction: string, saved: () => void) => void;
}) {
  const [instruction, setInstruction] = useState('');
  const text = instruction.trim();
  return <form className="grid gap-2 rounded-lg bg-slate-50 p-3" onSubmit={event => {
    event.preventDefault();
    if (!disabled && text && text.length <= 1000) propose(text, () => setInstruction(''));
  }}>
    <Field label={label} hint="Use 1–1,000 characters and omit personal details. Edits are proposed, not applied.">
      <textarea className="input" rows={3} required minLength={1} maxLength={1000} placeholder={placeholder} value={instruction}
        disabled={disabled} onChange={event => setInstruction(event.target.value)} />
    </Field>
    <button className="btn justify-self-start" disabled={disabled || !text}>Propose Edits</button>
  </form>;
}
