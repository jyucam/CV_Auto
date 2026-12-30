import { useCallback, useEffect, useState } from 'react';
import { FileCheck2, FilePenLine } from 'lucide-react';
import type { AccountPolicy, AuthStrategy, CP1, CP1Preview, CVVersion, InfoQuestion, Patch, PatchDecision, PII, ReviewResult, RoleDetail, Variant } from '../types';
import { useAction, useLoad, usePdf, useWorkspace } from '../workspace';
import { ApiError, type Api } from '../api';
import { ArchetypeSelect, loadArchetypes, selectArchetype } from '../components/ArchetypeSelect';
import { AutofixSummary, type AutofixRun } from '../components/AutofixSummary';
import { CoverLetterWorkspace } from '../components/CoverLetterWorkspace';
import { CVEditor } from '../components/CVEditor';
import { DocumentPreview, documentLabels, LayoutMeter } from '../components/DocumentPreview';
import { FixClassBadge, PatchBoard } from '../components/PatchBoard';
import { DirectedEditForm, ReviewRoundBadge, severityTones, StrictRedaction } from '../components/ReviewTools';
import { CvBadges, RoleFilters, RoleRail, RoleTitle, useRoleDetail, useRoles } from '../components/roles';
import { Badge, DownloadPdf, Empty, Field, JsonView, LoadState, Modal, Notice, StageBadge, nullable } from '../components/ui';

type ReviewActions = { openApplication: (id: string) => void; rememberAutofix: (id: string, run: AutofixRun) => void };

export function ReviewCV({ preferred, autofixes, ...actions }: ReviewActions & { preferred?: string; autofixes: ReadonlyMap<string, AutofixRun> }) {
  const [selected, select] = useState(preferred);
  const [tick, setTick] = useState(0);
  const { data, error, filters, setFilters } = useRoles('review_cv', tick);
  const active = data?.find(role => role.id === selected) ?? data?.[0];
  const queued = data?.some(role => role.review_status === 'queued' || role.review_status === 'running');
  useEffect(() => {
    if (!queued) return;
    const timer = window.setInterval(() => setTick(n => n + 1), 2500);
    return () => window.clearInterval(timer);
  }, [queued]);
  return <section className="grid min-w-0 gap-4 xl:grid-cols-[17.5rem_minmax(0,1fr)]">
    <RoleRail rows={data} error={error} selected={active?.id} select={select} label="CV review queue" renderMeta={role => <CvBadges role={role} />}>
      <div className="card"><RoleFilters value={filters} onChange={setFilters} /></div>
    </RoleRail>
    {active ? <CvDetail key={active.id} id={active.id} tick={tick} autofix={autofixes.get(active.id)} {...actions} />
      : <Empty>Select a role to review its CV.</Empty>}
  </section>;
}

type RoleActions = ReviewActions & { autofix?: AutofixRun };

function CvDetail({ id, tick, ...actions }: RoleActions & { id: string; tick: number }) {
  const { data, error } = useRoleDetail(id, tick);
  return data ? <div className="stack">
    {error && <Notice kind="error">{error}</Notice>}
    <CvWorkspace role={data} {...actions} />
  </div> : <LoadState error={error} />;
}

function CvWorkspace({ role, openApplication, autofix, rememberAutofix }: RoleActions & { role: RoleDetail }) {
  const { api, dismiss, tell } = useWorkspace();
  const action = useAction();
  const { busy, run } = action;
  const { data: archetypes, error: archetypeError } = useLoad(loadArchetypes);
  const { cv, review } = role;
  const pdf = usePdf(role.id, cv?.pdf_path ? cv.id : undefined);
  const [choice, setChoice] = useState<Variant>();
  const [edit, setEdit] = useState(false);
  const [view, setView] = useState<'cv' | 'cover_letter'>('cv');
  const [strict, setStrict] = useState(false);
  const [cp1, setCP1] = useState<CVVersion>();
  const variant = selectArchetype(archetypes, choice, cv?.variant, role.fit_l2?.recommended_variant, role.fit_l1?.recommended_variant);
  const result = review?.result_json;
  const annotations = result?.schema_version === 'cv_review.v2' || result?.schema_version === 'cv_review.v1' ? result : null;
  const directed = result?.schema_version === 'prompt_edit.v1' ? result : null;
  const queued = role.review_status === 'queued' || role.review_status === 'running';
  const canReview = !!cv && !cv.approved_at && role.stage === 'CV_REVIEW' && !busy && !queued;
  const canAutofix = canReview && !!annotations && review?.status === 'done' && !review.autofix_applied && autofix?.reviewId !== review.id;
  const canApprove = role.stage === 'CV_REVIEW' && cv?.pages === 1 && cv.ats_text_ok === 1 && !!pdf?.url;
  const currentAutofix = autofix && autofix.result.cv_version.id === cv?.id &&
    (autofix.result.applied.length > 0 || autofix.reviewId === review?.id) ? autofix : undefined;

  function decide(patch: Patch, decision: PatchDecision, text?: string, onSaved?: () => void) {
    void run(() => api.decidePatch(patch.id, decision, text), onSaved);
  }

  const answer: SubmitAnswer = (id, text, pii, saved, rejected) => void run(async () => {
    try {
      await api.answerQuestion(role.id, id, text, pii);
      saved();
      tell('Answer saved as a profile fact.');
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 422 && cause.code === 'answer_contains_pii') rejected();
      else throw cause;
    }
  });

  return <div className="stack">
    <header className="card flex flex-wrap items-center justify-between gap-3">
      <RoleTitle role={role} /><div className="actions"><StageBadge stage={role.stage} /><CvBadges role={role} /></div>
    </header>
    <div className="card actions justify-between">
      <nav className="actions" aria-label="Review documents">
        <button className={view === 'cv' ? 'btn-primary' : 'btn'} aria-pressed={view === 'cv'} disabled={busy}
          onClick={() => { dismiss(); setView('cv'); }}>CV</button>
        <button className={view === 'cover_letter' ? 'btn-primary' : 'btn'} aria-pressed={view === 'cover_letter'} disabled={busy}
          onClick={() => { dismiss(); setView('cover_letter'); }}>Cover Letter (Opt-in)</button>
        {role.fit_l2?.breakdown_json?.cover_letter_recommended && <Badge tone="blue">Cover letter recommended by L2</Badge>}
      </nav>
      <div className="grid gap-1">
        <button className="btn-primary justify-self-start" disabled={busy || !canApprove} onClick={() => { dismiss(); if (cv) setCP1(cv); }}>
          <FileCheck2 size={16} /> CP1: Approve Documents & Queue Apply
        </button>
        {!canApprove && <p className="text-xs text-slate-600">CP1 requires a local, ATS-readable CV that is exactly one page.</p>}
      </div>
    </div>
    {view === 'cover_letter' ? <CoverLetterWorkspace role={role} variant={cv?.variant ?? variant} strict={strict} changeStrict={setStrict} action={action} /> :
    <div className="grid min-w-0 items-start gap-3 lg:grid-cols-2">
      <div className="card stack">
        <div><div className="eyebrow">Exact artifact</div><h2 className="section-title">PDF & editor</h2></div>
        <div className="actions">
          <ArchetypeSelect archetypes={archetypes} label="CV archetype" value={variant} change={setChoice} disabled={busy || queued} />
          <button className="btn" disabled={busy || queued || !archetypes} onClick={() => void run(() => api.draft(role.id, variant), () => setEdit(false), 'New CV variant compiled.')}>
            {cv ? 'Redraft Variant' : 'Draft CV'}
          </button>
          {cv && <button className="btn" aria-expanded={edit} disabled={busy || queued} onClick={() => setEdit(value => !value)}><FilePenLine size={16} />{edit ? 'Hide editor' : 'Edit CV'}</button>}
          <button className="btn" disabled={busy || queued || cv?.parent_id == null || !!cv.approved_at}
            onClick={() => void run(() => api.revertCV(role.id), () => { setEdit(false); setChoice(undefined); }, 'Previous CV restored as a new version.')}>Revert Version</button>
          <DownloadPdf url={pdf?.url} filename={cv?.filename ?? null} />
        </div>
        {archetypeError && <Notice kind="error">Could not load CV archetypes: {archetypeError}</Notice>}
        {cv && <LayoutMeter version={cv} kind="cv" />}
        {cv && edit && <CVEditor key={cv.id} initial={cv.doc_json} busy={busy} save={doc => void run(
          () => api.editCV(role.id, { doc_json: doc, parent_id: cv.id }), () => setEdit(false), 'CV saved and recompiled.')} />}
        <DocumentPreview kind="cv" pdf={pdf} empty={cv?.pdf_path ? undefined : 'No local PDF. Compile a CV to preview and approve it.'} />
      </div>
      <div className="card stack">
        <div className="actions justify-between">
          <div><div className="eyebrow">Independent review</div><h2 className="section-title">Review & patches</h2></div>
          <div className="actions">
            {review && <ReviewRoundBadge review={review} />}
            {!!review?.strict && <Badge tone="blue">Strict redaction used</Badge>}
          </div>
        </div>
        <div className="actions">
          <button className="btn" disabled={!canReview}
            onClick={() => void run(() => api.requestReview(role.id, strict), undefined, 'CV review complete.')}>
            {annotations || cv?.origin === 'autofix' ? 'Re-annotate CV' : 'Run CV Review'}
          </button>
          <StrictRedaction checked={strict} change={setStrict} disabled={!canReview} />
        </div>
        <DirectedEditForm label="Direct an LLM edit" placeholder="e.g. Integrate my answer about parser performance and tighten the first bullet."
          disabled={!canReview} propose={(instruction, saved) => void run(() => api.promptEditCV(role.id, instruction, strict),
            saved, 'CV edit proposals ready. Review them before applying.')} />
        <div className="actions">
          <button className="btn" disabled={!canAutofix} onClick={() => {
            if (!cv || !review) return;
            void run(() => api.autofixCV(role.id), result => {
              rememberAutofix(role.id, { reviewId: review.id, before: cv.doc_json, result });
              if (result.applied.length) setEdit(false);
            });
          }}>Run Auto-Fix</button>
          <button className="btn" disabled={!canReview || !role.staged_count} onClick={() => void run(
            () => api.applyStaged(role.id), () => setEdit(false), 'Staged patches compiled into a new version.')}>Apply Staged ({role.staged_count})</button>
          {!!review?.autofix_applied && <Badge>Auto-Fix already run</Badge>}
        </div>
        {role.staged_count > 0 && <Notice kind="warning">
          Apply staged patches before running another review or edit request if you want to keep them.
          {canAutofix && ' Auto-Fix also leaves staged patches behind if it creates a new version.'}
        </Notice>}
        {currentAutofix && <AutofixSummary run={currentAutofix} />}
        {role.latest_review?.error_code && <Notice kind="error">Latest review: {role.latest_review.error_code}</Notice>}
        {queued && <Notice>Review is {role.review_status}. This view updates automatically.</Notice>}
        {annotations ? <ReviewFindings result={annotations} /> : directed ? <p className="text-sm text-slate-700">{directed.summary}</p> :
          result?.schema_version === 'irq_import.v1' ?
          <details className="text-sm"><summary className="font-semibold">Imported review notes</summary>
            <JsonView value={result.weak_points} /><JsonView value={result.info_questions} /></details> :
          <Empty>{cv?.origin === 'autofix' ? 'Run a new CV review to annotate this version and stage further patches.' :
            'Run a CV review to annotate this version.'}</Empty>}
        {cv && <OpenQuestions key={`${cv.id}:${review?.id}`} questions={role.open_questions} busy={!canReview} answer={answer} />}
        {cv && (annotations || directed) && <PatchBoard key={`patches-${review?.id}`} patches={role.patches} document={cv.doc_json} busy={!canReview} decide={decide} />}
      </div>
    </div>}
    {cp1 && <ApproveCV cv={cp1} busy={busy} close={() => setCP1(undefined)} approve={payload => void run(
      () => api.approveCP1(role.id, payload), () => openApplication(role.id), 'CP1 approved. Continue in Review application.')} />}
  </div>;
}

function ReviewFindings({ result }: { result: ReviewResult }) {
  return <div className="stack">
    <section className="grid gap-2">
      <h3 className="section-title">Match Map</h3>
      {!result.match_map.length && <p className="text-sm text-slate-600">No mapped requirements.</p>}
      {result.match_map.map(match => <div key={match.req_id} className="rounded-lg bg-slate-50 p-2.5 text-sm">
        <div className="actions"><Badge tone={match.coverage === 'full' ? 'emerald' : match.coverage === 'partial' ? 'amber' : 'red'}>{match.coverage}</Badge>
          <span className="text-xs text-slate-600">{match.importance === 'must' ? 'Must-have' : 'Nice-to-have'}</span></div>
        <p className="mt-1">{match.requirement}</p><div className="mono text-slate-600">{match.bullet_ids.join(', ')}</div>
      </div>)}
    </section>
    {result.schema_version === 'cv_review.v2' && <section className="grid gap-2">
      <h3 className="section-title">Strengths</h3>
      {!result.strengths.length && <p className="text-sm text-slate-600">No strengths noted.</p>}
      {result.strengths.map(strength => <article key={strength.id} className="break-words rounded-lg bg-emerald-50 p-2.5 text-sm">
        <h4 className="font-semibold">{strength.point}</h4>
        <p className="mt-1">{strength.explanation}</p>
        {strength.bullet_id && <div className="mono text-slate-600">Bullet: {strength.bullet_id}</div>}
      </article>)}
    </section>}
    <section className="grid gap-2">
      <h3 className="section-title">Weak Points</h3>
      {!result.weak_points.length && <p className="text-sm text-slate-600">No weak points flagged.</p>}
      {result.weak_points.map(point => <article key={point.id} className="grid gap-1 break-words rounded-lg bg-slate-50 p-2.5 text-sm">
        <div className="actions"><Badge tone={severityTones[point.severity]}>{point.severity}</Badge>
          {'fix_class' in point && <FixClassBadge value={point.fix_class} />}</div>
        <h4 className="font-semibold">{point.id} · {point.issue}</h4><p>{point.explanation}</p>
        {point.bullet_id && <div className="mono text-slate-600">Bullet: {point.bullet_id}</div>}
      </article>)}
    </section>
  </div>;
}

type SubmitAnswer = (id: string, text: string, pii: PII, saved: () => void, rejected: () => void) => void;

function OpenQuestions({ questions, busy, answer }: { questions: InfoQuestion[]; busy: boolean; answer: SubmitAnswer }) {
  const [saved, setSaved] = useState<string[]>([]);
  const open = questions.filter(question => !saved.includes(question.id));
  return <section className="grid gap-2">
    <h3 className="section-title">Open Questions Queue</h3>
    {!open.length && <p className="text-sm text-slate-600">No open questions.</p>}
    {open.map(question => <QuestionForm key={question.id} question={question} busy={busy} answer={answer}
      saved={() => setSaved(ids => [...ids, question.id])} />)}
  </section>;
}

function QuestionForm({ question, busy, answer, saved }: { question: InfoQuestion; busy: boolean; answer: SubmitAnswer; saved: () => void }) {
  const [text, setText] = useState('');
  const [pii, setPII] = useState<PII>('none');
  const [piiRejected, setPIIRejected] = useState(false);
  return <form className="grid gap-2 rounded-lg bg-slate-50 p-2.5" onSubmit={event => {
    event.preventDefault();
    answer(question.id, text.trim(), pii, saved, () => setPIIRejected(true));
  }}>
    <Field label={question.question} hint={question.unblocks.length ? `Unblocks: ${question.unblocks.join(', ')}` : undefined}>
      <textarea className="input" required rows={2} value={text} disabled={busy}
        onChange={event => { setText(event.target.value); setPIIRejected(false); }} />
    </Field>
    <Field label="PII classification">
      <select className="input" value={pii} disabled={busy} onChange={event => { setPII(event.target.value as PII); setPIIRejected(false); }}>
        <option value="none">None — no identifying details</option>
        <option value="quasi">Quasi — indirectly identifying details</option>
        <option value="direct">Direct — name or contact details (not used as patch evidence)</option>
      </select>
    </Field>
    {piiRejected && <Notice kind="error">This answer was not saved because it contains identifying information. Remove it or choose the correct PII classification, then try again.</Notice>}
    <button className="btn justify-self-start" disabled={busy || !text.trim()}>Save fact</button>
  </form>;
}

function ApproveCV({ cv, busy, close, approve }: { cv: CVVersion; busy: boolean; close: () => void; approve: (body: CP1) => void }) {
  const [coverLetterId, setCoverLetterId] = useState<number>();
  const load = useCallback((api: Api, signal: AbortSignal) => api.cp1Preview(cv.role_id, coverLetterId, signal), [cv.role_id, coverLetterId]);
  const { data, error } = useLoad(load);
  const latest = data?.latest_cover_letter;
  const available = latest?.pages === 1 && latest.ats_text_ok === 1 && latest.filename && latest.pdf_sha256 ? latest.id : undefined;
  const hasCV = data?.documents.some(doc => doc.doc_type === 'cv' && doc.version_id === cv.id);
  const selected = data?.documents.find(doc => doc.doc_type === 'cover_letter');
  const ready = !error && selected?.version_id === coverLetterId;
  return <Modal title="CP1: Approve documents and disclosure" onClose={busy ? undefined : close} wide
    note="This queues the approved documents for Muse. It does not submit an application.">
    {available !== undefined || coverLetterId !== undefined ? <label className="actions text-sm font-semibold">
      <input type="checkbox" checked={coverLetterId !== undefined} disabled={busy}
        onChange={event => setCoverLetterId(event.target.checked ? available : undefined)} /> Include Cover Letter in CP1 &amp; Muse bundle
    </label> : latest && <p className="text-sm text-slate-600">The current cover letter needs a one-page, ATS-readable PDF to be included.</p>}
    {(!data || !ready) && <LoadState error={error} />}
    {data && (hasCV ? <CP1Form cv={cv} preview={data} ready={ready} busy={busy} approve={approve} /> :
      <Notice kind="warning">The CV changed. Reopen CP1 to review the current version.</Notice>)}
  </Modal>;
}

function CP1Form({ cv, preview, ready, busy, approve }: { cv: CVVersion; preview: CP1Preview; ready: boolean; busy: boolean; approve: (body: CP1) => void }) {
  const [policy, setPolicy] = useState<AccountPolicy>('none');
  const [strategy, setStrategy] = useState<AuthStrategy>('none');
  const [email, setEmail] = useState('');
  const [hint, setHint] = useState('');
  const [outbound, setOutbound] = useState(() => new Set(preview.default_outbound_fields));
  const coverLetterId = ready ? preview.documents.find(doc => doc.doc_type === 'cover_letter')?.version_id : undefined;
  const cvPdf = usePdf(cv.role_id, cv.id);
  const letterPdf = usePdf(cv.role_id, coverLetterId, 'cover_letter');
  const canApprove = !busy && ready && !!cvPdf?.url && (coverLetterId === undefined || !!letterPdf?.url);
  return <form className="stack" onSubmit={event => {
    event.preventDefault();
    if (!canApprove) return;
    approve({ cv_version_id: cv.id, cover_letter_id: coverLetterId, preview_sha: preview.preview_sha, account_policy: policy, auth_strategy: strategy,
      account_domain: preview.ats_domain,
      account_email: policy === 'none' ? null : nullable(email), vault_item_hint: policy === 'none' ? null : nullable(hint),
      outbound_fields: Object.keys(preview.outbound_fields).filter(key => outbound.has(key)) });
  }}>
    {ready && <div className={`grid gap-3 ${coverLetterId !== undefined ? 'sm:grid-cols-2' : ''}`}>
      {preview.documents.map(doc => <div key={doc.doc_type} className="grid min-w-0 gap-1 rounded-lg bg-slate-100 p-3">
        <h3 className="text-sm font-semibold">{documentLabels[doc.doc_type]} · version {doc.version_id}</h3>
        <p className="break-all text-sm">{doc.filename}</p><code className="mono">SHA-256 {doc.sha256}</code>
        <DocumentPreview kind={doc.doc_type} pdf={doc.doc_type === 'cv' ? cvPdf : letterPdf} compact />
      </div>)}
    </div>}
    <p className="text-sm text-slate-700">ATS domain: <strong>{preview.ats_domain ?? 'Not set'}</strong></p>
    <Field label="ATS account policy"><select className="input" value={policy} onChange={event => {
      const next = event.target.value as AccountPolicy;
      setPolicy(next);
      setStrategy(next === 'none' ? 'none' : 'human_password_manager');
    }}>
      <option value="none">Do not sign in or create an account</option>
      <option value="existing">Use an existing account</option>
      <option value="create_allowed">Allow account creation</option>
    </select></Field>
    {preview.ats_accounts.length > 0 && <Field label="Reuse a known account"><select className="input" value="" onChange={event => {
      const account = preview.ats_accounts.find(item => String(item.id) === event.target.value);
      if (!account) return;
      setPolicy('existing');
      setStrategy(account.auth_strategy);
      setEmail(account.email_alias);
      setHint(account.vault_item_hint ?? '');
    }}>
      <option value="">Choose an email alias</option>
      {preview.ats_accounts.map(account => <option key={account.id} value={account.id}>{account.email_alias} ({account.state})</option>)}
    </select></Field>}
    <Field label="Authentication strategy"><select className="input" value={strategy} disabled={policy === 'none'}
      onChange={event => setStrategy(event.target.value as AuthStrategy)}>
      <option value="none">No authentication</option>
      <option value="human_password_manager">Human authentication with Bitwarden</option>
      <option value="human_passwordless">Human passwordless authentication</option>
      <option value="muse_secure_store">Muse secure credential store</option>
    </select></Field>
    {policy !== 'none' && <>
      <Field label="Account email alias" hint="Required only if you save a vault item hint.">
        <input className="input" type="email" required={!!hint.trim()} value={email} onChange={event => setEmail(event.target.value)} />
      </Field>
      <Field label="Bitwarden vault item hint (optional)" hint="Enter an item name or label only, never a password or code.">
        <input className="input" maxLength={200} value={hint} onChange={event => setHint(event.target.value)} />
      </Field>
    </>}
    <fieldset className="grid gap-1">
      <legend className="text-sm font-semibold">Outbound form fields</legend>
      <p className="text-xs text-slate-600">Only checked values go in the START packet. The approved PDFs and eligible Answer Bank entries are separate.</p>
      <div className="max-h-48 overflow-auto rounded-lg border border-slate-200 p-2">
        {Object.entries(preview.outbound_fields).map(([key, value]) => <label key={key} className="flex items-start gap-2 py-1 text-xs">
          <input type="checkbox" checked={outbound.has(key)} onChange={event => {
            const next = new Set(outbound);
            if (event.target.checked) next.add(key); else next.delete(key);
            setOutbound(next);
          }} />
          <span className="min-w-0 break-words"><strong>{key}:</strong> {String(value)}</span>
        </label>)}
        {!Object.keys(preview.outbound_fields).length && <p className="text-xs text-slate-600">No candidate form fields.</p>}
      </div>
    </fieldset>
    <button className="btn-primary self-start" disabled={!canApprove}>Approve documents & queue</button>
  </form>;
}
