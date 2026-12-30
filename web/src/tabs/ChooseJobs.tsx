import { useEffect, useState } from 'react';
import { CalendarDays, Rss } from 'lucide-react';
import { ApiError, errorText } from '../api';
import { useAction, useLoad, useWorkspace } from '../workspace';
import type { Archetypes, DeadlineResult, FitGate, FitSummary, RoleSummary, Variant } from '../types';
import { ArchetypeSelect, loadArchetypes, selectArchetype } from '../components/ArchetypeSelect';
import { RoleFilters, RoleTitle, useRoles } from '../components/roles';
import { SourcesDrawer } from '../components/SourcesDrawer';
import { Badge, Empty, Field, JsonView, LoadState, Modal, Notice, StageBadge } from '../components/ui';

const l2CapCode = 'l2_daily_cap_reached';
const l2CapMessage = 'Daily L2 cap reached. Try again after midnight UTC or adjust the cap in Settings.';
type L2Request = { busy: boolean; error?: string };

export function ChooseJobs({ openCV }: { openCV: (id: string) => void }) {
  const { api, tell, dismiss, refresh } = useWorkspace();
  const { data, error, filters, setFilters } = useRoles('choose_jobs');
  const { data: archetypes, error: archetypeError } = useLoad(loadArchetypes);
  const { busy, run } = useAction();
  const [selected, setSelected] = useState<string[]>([]);
  const [bulkChoice, setBulkChoice] = useState<Variant>('general');
  const [draftChoices, setDraftChoices] = useState(new Map<string, Variant>());
  const bulkVariant = selectArchetype(archetypes, bulkChoice);
  const [showSources, setShowSources] = useState(false);
  const [fitId, setFitId] = useState<string>();
  const [l2Requests, setL2Requests] = useState(new Map<string, L2Request>());
  const [archive, setArchive] = useState<RoleSummary>();
  const [reason, setReason] = useState('');
  const fit = data?.find(role => role.id === fitId);
  const shortlisted = data?.filter(role => role.stage === 'SHORTLIST' && selected.includes(role.id)) ?? [];
  const checked = data?.filter(role => role.ats_url || role.job_url).map(role => role.id) ?? [];
  const l2Pending = [...l2Requests.values()].some(request => request.busy) ||
    data?.some(role => role.fit_l2?.status === 'queued' || role.fit_l2?.status === 'running');

  useEffect(() => {
    const timer = window.setInterval(() => { if (!document.hidden) refresh(); }, l2Pending ? 2500 : 30000);
    return () => window.clearInterval(timer);
  }, [l2Pending, refresh]);

  async function analyzeL2(roleId: string) {
    setL2Requests(requests => new Map(requests).set(roleId, { busy: true }));
    let error = '';
    try {
      await api.runL2Fit(roleId);
    } catch (cause) {
      error = cause instanceof ApiError && cause.status === 429 && cause.code === l2CapCode ? l2CapMessage : errorText(cause);
    } finally {
      setL2Requests(requests => {
        const next = new Map(requests);
        if (error) next.set(roleId, { busy: false, error });
        else next.delete(roleId);
        return next;
      });
      refresh();
    }
  }

  function checkDeadlines() {
    void run(async () => {
      const results: DeadlineResult[] = [];
      for (let offset = 0; offset < checked.length; offset += 100) {
        results.push(...await api.checkDeadlines(checked.slice(offset, offset + 100)));
      }
      return results;
    }, results => {
      const failed = results.flatMap(result => 'error' in result ? [`${result.role_id}: ${result.error}`] : []);
      tell(`Checked ${results.length - failed.length} of ${results.length} deadlines.${failed.length ? ` ${failed.join('; ')}` : ''}`, failed.length > 0);
    });
  }

  return <section className="stack">
    <div className="card flex flex-wrap items-center justify-between gap-3">
      <RoleFilters value={filters} fitLevels onChange={next => { setFilters(next); setSelected([]); }} />
      <div className="actions">
        <button className="btn" disabled={busy || !data} onClick={() => void run(api.rescoreAllL1, rows =>
          tell(`Rescored L1 fit for ${rows.length} ${rows.length === 1 ? 'role' : 'roles'}.`))}>Rescore L1</button>
        <button className="btn" disabled={busy || !checked.length} onClick={checkDeadlines}><CalendarDays size={16} /> Check deadlines</button>
        <button className="btn" aria-haspopup="dialog" onClick={() => { dismiss(); setShowSources(true); }}><Rss size={16} /> Sources</button>
      </div>
    </div>
    {archetypeError && <Notice kind="error">Could not load CV archetypes: {archetypeError}</Notice>}
    {shortlisted.length > 0 && <div className="actions rounded-xl border border-sky-200 bg-sky-50 p-3">
      <span className="mr-auto text-sm font-medium">{shortlisted.length} shortlisted selected</span>
      <ArchetypeSelect archetypes={archetypes} label="Bulk CV archetype" value={bulkVariant} change={setBulkChoice} disabled={busy} />
      <button className="btn-primary" disabled={busy || !archetypes} onClick={() => void run(
        () => api.bulkApprove(shortlisted.map(role => role.id), bulkVariant), result => {
          setSelected([]);
          openCV(result.role_ids[0]);
        }, 'Drafts compiled; independent reviews queued.')}>Bulk Approve Shortlisted</button>
      <button className="btn" onClick={() => setSelected([])}>Clear</button>
    </div>}
    {!data ? <LoadState error={error} /> : <>
      {error && <Notice kind="error">{error}</Notice>}
      {!data.length && <Empty>No jobs match. Sync a source, add a job, or adjust the filters.</Empty>}
      <div className="grid gap-3 md:grid-cols-2 2xl:grid-cols-3">
        {data.map(role => <article key={role.id} className="card stack">
          <div className="flex justify-between gap-3">
            <RoleTitle role={role} />
            {role.stage === 'SHORTLIST' && <input type="checkbox" aria-label={`Select ${role.company} ${role.title}`} checked={selected.includes(role.id)}
              disabled={busy || (shortlisted.length >= 100 && !selected.includes(role.id))}
              onChange={event => setSelected(ids => event.target.checked ? [...ids, role.id] : ids.filter(id => id !== role.id))} />}
          </div>
          <div className="actions"><StageBadge stage={role.stage} />
            <Badge tone={role.deadline_expired ? 'red' : 'slate'}>{role.deadline_at ?? (role.deadline_kind === 'rolling' ? 'Rolling' : 'Deadline unknown')}</Badge>
            {role.deadline_expired && <Badge tone="red">Expired</Badge>}
          </div>
          <div className="actions">
            <FitBadges level="L1" fit={role.fit_l1} /><FitBadges level="L2" fit={role.fit_l2} />
            {role.fit_total != null && <Badge>Imported Fit {role.fit_total}</Badge>}
          </div>
          <div className="actions mt-auto">
            {role.stage === 'INBOX' && <button className="btn-primary" disabled={busy} onClick={() => void run(() => api.shortlist(role.id), undefined, 'Role shortlisted.')}>Shortlist</button>}
            {role.stage === 'SHORTLIST' && <DraftControls role={role} archetypes={archetypes} choice={draftChoices.get(role.id)} busy={busy}
              change={choice => setDraftChoices(choices => new Map(choices).set(role.id, choice))}
              draft={variant => void run(() => api.draft(role.id, variant), () => openCV(role.id), 'CV draft compiled.')} />}
            <button className="btn" aria-haspopup="dialog" onClick={() => { dismiss(); setFitId(role.id); }}>Fit Breakdown</button>
            <button className="btn" disabled={busy} onClick={() => { dismiss(); setReason(''); setArchive(role); }}>Archive</button>
            <AnalyzeL2Button fit={role.fit_l2} request={l2Requests.get(role.id)} onClick={() => void analyzeL2(role.id)} />
          </div>
        </article>)}
      </div>
    </>}
    {showSources && <SourcesDrawer close={() => setShowSources(false)} />}
    {fit && <FitBreakdown role={fit} close={() => setFitId(undefined)} />}
    {archive && <Modal title="Archive role" note={`${archive.company} · ${archive.title}`} onClose={busy ? undefined : () => setArchive(undefined)}>
      <form className="stack" onSubmit={event => {
        event.preventDefault();
        void run(() => api.archive(archive.id, reason.trim()), () => setArchive(undefined), 'Role archived. You can restore it from Archive.');
      }}>
        <Field label="Archive reason"><textarea className="input" rows={3} value={reason} onChange={event => setReason(event.target.value)} required /></Field>
        <button className="btn-danger self-start" disabled={busy || !reason.trim()}>Archive role</button>
      </form>
    </Modal>}
  </section>;
}

function DraftControls({ role, archetypes, choice, busy, change, draft }: {
  role: RoleSummary; archetypes?: Archetypes; choice?: Variant; busy: boolean;
  change: (variant: Variant) => void; draft: (variant: Variant) => void;
}) {
  const variant = selectArchetype(archetypes, choice, role.fit_l2?.recommended_variant, role.fit_l1?.recommended_variant);
  return <>
    <ArchetypeSelect archetypes={archetypes} label={`CV archetype for ${role.title} at ${role.company}`} value={variant} change={change} disabled={busy} />
    <button className="btn-primary" disabled={busy || !archetypes} onClick={() => draft(variant)}>Draft CV</button>
  </>;
}

function AnalyzeL2Button({ fit, request, onClick }: { fit: RoleSummary['fit_l2']; request?: L2Request; onClick: () => void }) {
  const busy = request?.busy || (fit?.status === 'running' && !fit.stale);
  return <>
    <button className="btn" disabled={busy} onClick={onClick}>{busy ? 'Analyzing L2…' : 'Analyze L2'}</button>
    {request?.error && <div className="basis-full"><Notice kind="error">{request.error}</Notice></div>}
  </>;
}

function FitBadges({ level, fit }: { level: 'L1' | 'L2'; fit: FitSummary<'l1' | 'l2'> | null }) {
  const status = fit?.status;
  return <>
    <Badge tone={fit?.stale ? 'amber' : fit?.score == null ? 'slate' : level === 'L1' ? 'blue' : 'emerald'}>
      {level} Fit {fit?.score == null ? '—' : `${fit.score}/100`}{fit?.stale && ' · Stale'}
    </Badge>
    {status && status !== 'done' && <Badge tone={status === 'failed' || status === 'invalid' ? 'red' : status === 'queued' ? 'amber' : 'blue'}>
      {level} <span className="capitalize">{status}</span>
    </Badge>}
  </>;
}

const gateLabels: Record<FitGate, string> = {
  expired_deadline: 'Deadline', avoided_company: 'Company preferences', avoided_industry: 'Industry preferences',
  right_to_work: 'Right to work', no_sponsorship: 'Visa sponsorship', seniority_mismatch: 'Seniority',
};

function FitList({ label, items }: { label: string; items: string[] }) {
  return <div className="break-words text-sm">
    <h4 className="font-medium">{label}</h4>
    {items.length ? <ul className="list-disc pl-5 text-slate-700">{items.map((item, index) => <li key={index}>{item}</li>)}</ul>
      : <p className="text-slate-500">None</p>}
  </div>;
}

function FitBreakdown({ role, close }: { role: RoleSummary; close: () => void }) {
  const l1 = role.fit_l1?.breakdown_json;
  const l2 = role.fit_l2?.breakdown_json;
  const l2Error = role.fit_l2?.error_code;
  return <Modal title="Fit Breakdown" note={`${role.company} · ${role.title}`} onClose={close} drawer>
    {(role.fit_l1?.stale || role.fit_l2?.stale) && <Notice kind="warning">A stale score was calculated before the job description or profile changed.</Notice>}
    <section className="stack">
      <div className="actions"><h3 className="section-title">Level 1 · Eligibility & Skills</h3><FitBadges level="L1" fit={role.fit_l1} /></div>
      {l1 ? <>
        <div>
          <h4 className="text-sm font-medium">Eligibility gates</h4>
          <dl className="mt-1 grid gap-2 sm:grid-cols-2">
            {(Object.keys(gateLabels) as FitGate[]).map(gate => {
              const status = l1.eligibility[gate];
              return <div key={gate} className="flex items-center justify-between gap-2 text-sm">
                <dt>{gateLabels[gate]}</dt><dd><Badge tone={status === 'pass' ? 'emerald' : status === 'warn' ? 'amber' : 'red'}>
                  <span className="capitalize">{status}</span>
                </Badge></dd>
              </div>;
            })}
          </dl>
        </div>
        <FitList label="Hard blockers" items={l1.hard_blockers.map(gate => gateLabels[gate])} />
        <div className="grid gap-3 sm:grid-cols-2">
          <FitList label="Matched skills" items={l1.matched_skills} />
          <FitList label="Learning skills" items={l1.learning_skills} />
          <FitList label="Missing skills" items={l1.missing_skills} />
          <FitList label="Required skills marked Do Not List" items={l1.required_do_not_list} />
        </div>
        <p className="break-words text-sm"><strong>Recommended CV archetype:</strong> {role.fit_l1?.recommended_variant ?? '—'}</p>
      </> : <p className="text-sm text-slate-600">No L1 score yet. Use Rescore L1 to run it.</p>}
    </section>
    <section className="stack border-t border-slate-200 pt-4">
      <div className="actions"><h3 className="section-title">Level 2 · Analysis</h3><FitBadges level="L2" fit={role.fit_l2} /></div>
      {l2Error && <Notice kind="error">{l2Error === l2CapCode ? l2CapMessage : `L2 analysis failed (${l2Error}).`}</Notice>}
      {l2 ? <>
        <dl className="grid gap-2 text-sm sm:grid-cols-2">
          <div><dt className="font-medium">Apply priority</dt><dd className="capitalize">{l2.apply_priority.replaceAll('_', ' ')}</dd></div>
          <div><dt className="font-medium">Seniority check</dt><dd className="capitalize">{l2.seniority_check}</dd></div>
          <div><dt className="font-medium">Cover letter recommended</dt><dd>{l2.cover_letter_recommended ? 'Yes' : 'No'}</dd></div>
          <div><dt className="font-medium">Recommended CV archetype</dt><dd className="break-words">{l2.recommended_variant}</dd></div>
        </dl>
        <p className="whitespace-pre-wrap break-words text-sm text-slate-700">{l2.summary}</p>
        <FitList label="Top strengths" items={l2.top_strengths} />
        <FitList label="Key gaps" items={l2.key_gaps} />
        <FitList label="Red flags" items={l2.red_flags} />
      </> : !role.fit_l2 && <p className="text-sm text-slate-600">No L2 analysis yet. Use Analyze L2 to run it.</p>}
    </section>
    <ImportedFit role={role} />
    <div><h3 className="section-title">Job description</h3><p className="whitespace-pre-wrap text-sm text-slate-700">{role.jd_text || role.job_summary || 'No description saved.'}</p></div>
  </Modal>;
}

function ImportedFit({ role }: { role: RoleSummary }) {
  const metrics = { Total: role.fit_total, Skills: role.fit_skills, Eligibility: role.fit_eligibility, Evidence: role.fit_evidence, Official: role.fit_official, Forum: role.fit_forum };
  if (![...Object.values(metrics), role.fit_note, role.why, role.caveat, role.gaps_json, role.signals_json].some(value => value != null)) return null;
  return <details className="border-t border-slate-200 pt-4">
    <summary className="section-title cursor-pointer">Imported role fit</summary>
    <div className="stack pt-3">
      <dl className="grid grid-cols-3 gap-2">{Object.entries(metrics).map(([label, value]) => <div key={label} className="rounded-lg bg-slate-100 p-2">
        <dt className="text-xs text-slate-600">{label}</dt><dd className="font-semibold tabular-nums">{value ?? '—'}</dd>
      </div>)}</dl>
      {role.fit_note && <p className="text-sm">{role.fit_note}</p>}
      {role.why && <div><h3 className="section-title">Why</h3><p className="whitespace-pre-wrap text-sm">{role.why}</p></div>}
      {role.caveat && <Notice kind="warning">{role.caveat}</Notice>}
      {role.gaps_json != null && <div><h3 className="section-title">Gaps</h3><JsonView value={role.gaps_json} /></div>}
      {role.signals_json != null && <div><h3 className="section-title">Signals</h3><JsonView value={role.signals_json} /></div>}
    </div>
  </details>;
}
