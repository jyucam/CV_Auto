import type { Json, ProfileFact } from '../../types';
import { Field } from '../../components/ui';

export const factText = (value?: Json) => typeof value === 'string' ? value : '';

export function readForm(form: HTMLFormElement) {
  const fields = new FormData(form);
  return (key: string) => String(fields.get(key) ?? '').trim();
}

export function FactTags({ fact }: { fact?: ProfileFact }) {
  return <details className="sm:col-span-2">
    <summary className="text-sm font-medium text-slate-600">Fact ID &amp; tags</summary>
    <div className="mt-2 grid gap-2">
      {fact && <Field label="Fact ID"><input className="input font-mono" readOnly value={fact.id} /></Field>}
      <Field label="Tags" hint="Leave blank to auto-generate on save, or enter one tag per line.">
        <textarea className="input" name="tags" rows={2} defaultValue={fact?.tags?.join('\n')} />
      </Field>
    </div>
  </details>;
}
