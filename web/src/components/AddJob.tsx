import { useState } from 'react';
import type { Region } from '../types';
import { useAction, useWorkspace } from '../workspace';
import { regions } from './roles';
import { Field, Modal, nullable } from './ui';

export function AddJob({ close, added }: { close: () => void; added: () => void }) {
  const { api, dismiss } = useWorkspace();
  const { busy, run } = useAction();
  const [manual, setManual] = useState(false);
  return <Modal title="Add Job by Link" onClose={busy ? undefined : close} note="Fetch a public job description, or enter a role yourself.">
    <div className="actions" aria-label="Add method">
      <button className={!manual ? 'btn-primary' : 'btn'} aria-pressed={!manual} disabled={busy} onClick={() => { dismiss(); setManual(false); }}>By link</button>
      <button className={manual ? 'btn-primary' : 'btn'} aria-pressed={manual} disabled={busy} onClick={() => { dismiss(); setManual(true); }}>Manual entry</button>
    </div>
    <form key={String(manual)} className="stack" onSubmit={event => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      const text = (name: string) => String(fields.get(name) ?? '').trim();
      const region = text('region') as Region;
      const location = nullable(text('location'));
      const company = text('company');
      const title = text('title');
      void run(() => manual ? api.addRole({ company, title, region, location, job_url: nullable(text('url')),
        ats_url: nullable(text('ats_url')), deadline_at: nullable(text('deadline_at')),
        deadline_kind: text('deadline_at') ? 'fixed' : text('rolling') ? 'rolling' : 'unknown',
        jd_text: nullable(text('jd_text')) }) : api.addByLink({ url: text('url'), company: nullable(company), title: nullable(title), region, location }),
      added, 'Job added to Choose jobs.');
    }}>
      <Field label={manual ? 'Job link (optional)' : 'Public job link'}>
        <input className="input" name="url" type="url" placeholder="https://…" required={!manual} />
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label={manual ? 'Company' : 'Company override (optional)'}><input className="input" name="company" required={manual} /></Field>
        <Field label={manual ? 'Role title' : 'Title override (optional)'}><input className="input" name="title" required={manual} /></Field>
        <Field label="Region"><select className="input" name="region" defaultValue="OTHER">{regions.map(region => <option key={region}>{region}</option>)}</select></Field>
        <Field label="Location"><input className="input" name="location" /></Field>
      </div>
      {manual && <>
        <Field label="ATS link (optional)"><input className="input" type="url" name="ats_url" placeholder="https://…" /></Field>
        <div className="actions">
          <Field label="Deadline"><input className="input" type="date" name="deadline_at" /></Field>
          <label className="actions self-end pb-2 text-sm"><input type="checkbox" name="rolling" /> Rolling</label>
        </div>
        <Field label="Job description"><textarea className="input" name="jd_text" rows={5} /></Field>
      </>}
      <button className="btn-primary self-start" disabled={busy}>{busy ? 'Adding…' : 'Add job'}</button>
    </form>
  </Modal>;
}
