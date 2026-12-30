import { useState } from 'react';
import type { Application, Outcome, RoleDetail } from '../types';
import { useAction, useWorkspace } from '../workspace';
import { Badge, Empty, Field, LoadState, Notice, StageBadge, listLines, nullable } from '../components/ui';
import { RoleTitle, useRoleDetail, useRoles } from '../components/roles';

const outcomes: Outcome[] = ['pending', 'oa', 'interview', 'offer', 'rejected', 'withdrawn'];

export function Submitted({ preferred }: { preferred?: string }) {
  const { data, error } = useRoles('submitted');
  const [open, setOpen] = useState<string | undefined>(preferred);
  if (!data) return <LoadState error={error} />;
  return <section className="stack">
    {error && <Notice kind="error">{error}</Notice>}
    {!data.length && <Empty>Verified submissions and imported tracking records will appear here.</Empty>}
    {data.map(role => <article className="card stack" key={role.id}>
      <div className="flex flex-wrap justify-between gap-3">
        <RoleTitle role={role} />
        <div className="actions self-start"><StageBadge stage={role.stage} />{role.outcome && <Badge>Outcome: {role.outcome}</Badge>}</div>
      </div>
      <dl className="grid gap-2 text-sm sm:grid-cols-2">
        <div><dt className="eyebrow">Confirmation reference</dt><dd className="mt-1 break-all">{role.confirmation_ref ?? 'Not recorded'}</dd></div>
        <div><dt className="eyebrow">Submitted at</dt><dd className="mt-1">{role.submitted_at ?? 'Not recorded'}</dd></div>
      </dl>
      {role.assessment_deadline && <p className="text-sm">Assessment due: {role.assessment_deadline}</p>}
      {role.followup_due && <p className="text-sm">Follow-up due: {role.followup_due}</p>}
      <button className="btn self-start" aria-expanded={open === role.id} onClick={() => setOpen(open === role.id ? undefined : role.id)}>
        {open === role.id ? 'Hide tracking' : 'Edit tracking'}
      </button>
      {open === role.id && <TrackingDetail id={role.id} />}
    </article>)}
  </section>;
}

function TrackingDetail({ id }: { id: string }) {
  const { data, error } = useRoleDetail(id);
  if (!data) return <LoadState error={error} />;
  return <div className="stack border-t border-slate-200 pt-4">
    {error && <Notice kind="error">{error}</Notice>}
    {data.application ? <TrackingForm key={data.application.id} app={data.application} role={data} />
      : <Notice>No application details were stored for this role.</Notice>}
  </div>;
}

function TrackingForm({ app, role }: { app: Application; role: RoleDetail }) {
  const { api } = useWorkspace();
  const { busy, run } = useAction();
  const [outcome, setOutcome] = useState(app.outcome ?? 'pending');
  const finalOutcome = outcome === 'offer' || outcome === 'rejected' || outcome === 'withdrawn';
  return <form className="stack" onSubmit={event => {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const field = (name: string) => String(fields.get(name) ?? '');
    const dates = listLines(field('interview_dates_json'));
    void run(() => api.track(app.id, { outcome, assessment_type: nullable(field('assessment_type')),
      assessment_deadline: nullable(field('assessment_deadline')), assessment_status: nullable(field('assessment_status')),
      interview_stage: nullable(field('interview_stage')), interview_dates_json: dates.length ? dates : null,
      followup_due: nullable(field('followup_due')), notes: nullable(field('notes')), close: fields.has('close') }), undefined, 'Tracking details saved.');
  }}>
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      <Field label="Outcome"><select className="input" value={outcome} onChange={event => setOutcome(event.target.value as Outcome)}>
        {outcomes.map(value => <option key={value}>{value}</option>)}
      </select></Field>
      <Field label="Assessment type"><input className="input" name="assessment_type" defaultValue={app.assessment_type ?? ''} /></Field>
      <Field label="Assessment deadline"><input className="input" name="assessment_deadline" defaultValue={app.assessment_deadline ?? ''} placeholder="YYYY-MM-DD" /></Field>
      <Field label="Assessment status"><input className="input" name="assessment_status" defaultValue={app.assessment_status ?? ''} /></Field>
      <Field label="Interview stage"><input className="input" name="interview_stage" defaultValue={app.interview_stage ?? ''} /></Field>
      <Field label="Follow-up due"><input className="input" name="followup_due" defaultValue={app.followup_due ?? ''} placeholder="YYYY-MM-DD" /></Field>
      <Field label="Interview dates" hint="One date per line"><textarea className="input" name="interview_dates_json" rows={3} defaultValue={app.interview_dates_json?.join('\n') ?? ''} /></Field>
      <div className="lg:col-span-2"><Field label="Tracking notes"><textarea className="input" name="notes" rows={3} defaultValue={app.notes ?? ''} /></Field></div>
    </div>
    <div className="actions">
      <button className="btn-primary" disabled={busy}>Save tracking</button>
      {role.stage !== 'CLOSED' && <label className="actions text-sm"><input type="checkbox" name="close" disabled={!finalOutcome || busy} /> Close role
        {!finalOutcome && <span className="text-xs text-slate-600">(requires a final outcome)</span>}
      </label>}
    </div>
  </form>;
}

export function Archive() {
  const { api } = useWorkspace();
  const { data, error } = useRoles('archive');
  const { busy, run } = useAction();
  if (!data) return <LoadState error={error} />;
  return <section className="stack">
    {error && <Notice kind="error">{error}</Notice>}
    {!data.length && <Empty>No archived roles.</Empty>}
    <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{data.map(role => <article key={role.id} className="card stack">
      <RoleTitle role={role} />
      <div className="actions"><StageBadge stage={role.stage} />{role.archived_from && <Badge>From {role.archived_from}</Badge>}</div>
      <p className="whitespace-pre-wrap break-words text-sm text-slate-700">{role.archive_reason ?? 'No archive reason recorded.'}</p>
      <button className="btn self-start" disabled={busy} onClick={() => void run(() => api.restore(role.id), undefined, 'Role restored to its prior stage.')}>Restore</button>
    </article>)}</div>
  </section>;
}
