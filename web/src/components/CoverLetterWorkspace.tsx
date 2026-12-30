import { useState } from 'react';
import type { CLReviewResult, CoverLetterDocument, RoleDetail, Variant } from '../types';
import { type useAction, usePdf, useWorkspace } from '../workspace';
import { DocumentPreview, LayoutMeter } from './DocumentPreview';
import { FixClassBadge, PatchBoard } from './PatchBoard';
import { DirectedEditForm, ReviewRoundBadge, severityTones, StrictRedaction } from './ReviewTools';
import { Badge, DownloadPdf, Empty, Field, Notice } from './ui';

export function CoverLetterWorkspace({ role, variant, strict, changeStrict, action: { busy, run } }: {
  role: RoleDetail; variant: Variant; strict: boolean; changeStrict: (strict: boolean) => void; action: ReturnType<typeof useAction>;
}) {
  const { api } = useWorkspace();
  const [edit, setEdit] = useState(false);
  const letter = role.cover_letter;
  const pdf = usePdf(role.id, letter?.pdf_path ? letter.id : undefined, 'cover_letter');
  const reviews = role.cl_reviews.filter(review => review.cover_letter_id === letter?.id);
  const latest = reviews[0];
  const review = reviews.find(review => review.status === 'done');
  const result = review?.result_json;
  const inProgress = latest?.status === 'queued' || latest?.status === 'running';
  const canReview = !letter?.approved_at && !inProgress && !busy;
  const staged = role.cl_patches.filter(patch => patch.grounding === 'grounded' && (patch.decision === 'staged' || patch.decision === 'edited')).length;

  if (!letter) return <section className="card stack">
    <h2 className="section-title">Cover Letter Workspace</h2>
    <p className="text-sm text-slate-600">A cover letter is optional. Start with reusable blocks and profile evidence, or ask the review provider to tailor the draft to this role.</p>
    <div className="actions">
      <button className="btn-primary" disabled={busy} onClick={() => void run(() => api.draftCoverLetter(role.id, variant, false, strict),
        undefined, 'Cover letter drafted and compiled.')}>Draft Cover Letter (0 tokens)</button>
      <button className="btn" disabled={busy} onClick={() => void run(() => api.draftCoverLetter(role.id, variant, true, strict),
        undefined, 'Tailored cover letter drafted and compiled.')}>Draft + Tailor with LLM</button>
      <StrictRedaction checked={strict} change={changeStrict} disabled={busy} />
    </div>
  </section>;

  return <div className="grid min-w-0 items-start gap-3 lg:grid-cols-2">
    <section className="card stack">
      <div className="actions justify-between">
        <div><div className="eyebrow">Exact artifact</div><h2 className="section-title">Cover Letter PDF & editor</h2></div>
        <Badge>Version {letter.id}{letter.approved_at ? ' · approved' : ''}</Badge>
      </div>
      <div className="actions">
        <button className="btn" aria-expanded={edit} disabled={busy} onClick={() => setEdit(open => !open)}>{edit ? 'Hide editor' : 'Edit paragraphs'}</button>
        <button className="btn" disabled={busy || letter.parent_id == null || !!letter.approved_at}
          onClick={() => void run(() => api.revertCoverLetter(role.id), () => setEdit(false), 'Previous cover letter restored as a new version.')}>Revert Version</button>
        <DownloadPdf url={pdf?.url} filename={letter.filename} />
      </div>
      <LayoutMeter version={letter} kind="cover_letter" />
      {edit && <ParagraphEditor key={letter.id} initial={letter.doc_json} busy={busy} save={doc => void run(
        () => api.editCoverLetter(role.id, doc, letter.variant, letter.id), () => setEdit(false), 'Cover letter saved and recompiled.')} />}
      <DocumentPreview kind="cover_letter" pdf={pdf} empty={letter.pdf_path ? undefined : 'No local cover letter PDF.'} />
    </section>
    <section className="card stack">
      <div className="actions justify-between">
        <div><div className="eyebrow">Independent review</div><h2 className="section-title">Cover Letter review & patches</h2></div>
        <div className="actions">
          {review && <ReviewRoundBadge review={review} />}
          {review?.cl_fit_score != null && <Badge tone="emerald">CL Fit {review.cl_fit_score}/100</Badge>}
          {!!review?.strict && <Badge tone="blue">Strict redaction used</Badge>}
        </div>
      </div>
      <div className="actions">
        <button className="btn" disabled={!canReview} onClick={() => void run(() => api.requestCLReview(role.id, strict), undefined, 'Cover letter review complete.')}>Harsh CL Review</button>
        <StrictRedaction checked={strict} change={changeStrict} disabled={!canReview} />
      </div>
      <DirectedEditForm label="Direct a CL Edit" placeholder="e.g. Tighten the opener without changing the evidence." disabled={!canReview}
        propose={(instruction, saved) => void run(() => api.promptEditCL(role.id, instruction, strict), saved, 'Cover letter edit proposals ready.')} />
      {staged > 0 && <Notice kind="warning">Apply staged patches before running another review or edit request if you want to keep them.</Notice>}
      {latest?.error_code && <Notice kind="error">Latest cover letter review: {latest.error_code}</Notice>}
      {inProgress && <Notice>Cover letter review is {latest.status}. Use Refresh Data to check for the result.</Notice>}
      {result ? <>
        <CLFindings result={result} />
        <PatchBoard key={review?.id} patches={role.cl_patches} document={letter.doc_json} busy={!canReview}
          decide={(patch, decision, text, saved) => void run(() => api.decideCLPatch(patch.id, decision, text), saved)} />
        <button className="btn-primary self-start" disabled={!canReview || !staged} onClick={() => void run(() => api.applyStagedCL(role.id),
          () => setEdit(false), 'Staged cover letter patches compiled into a new version.')}>Apply Staged ({staged})</button>
      </> : <Empty>Run a cover letter review or propose an edit to annotate this version.</Empty>}
    </section>
  </div>;
}

function ParagraphEditor({ initial, busy, save }: { initial: CoverLetterDocument; busy: boolean; save: (doc: CoverLetterDocument) => void }) {
  const [paragraphs, setParagraphs] = useState(initial.paragraphs);
  return <form className="stack rounded-lg border border-slate-200 p-3" onSubmit={event => {
    event.preventDefault();
    save({ ...initial, paragraphs: paragraphs.map(paragraph => ({ ...paragraph, text: paragraph.text.trim() })) });
  }}>
    <p className="text-xs text-slate-600">Saving compiles a new PDF version. Review patches stay with their original version.</p>
    {paragraphs.map((paragraph, index) => <Field key={paragraph.id} label={`Paragraph ${index + 1} · ${paragraph.role}`}
      hint={paragraph.fact_ids.length ? `Facts: ${paragraph.fact_ids.join(', ')}` : undefined}>
      <textarea className="input" required rows={3} value={paragraph.text} disabled={busy} onChange={event => {
        const text = event.target.value;
        setParagraphs(items => items.map(item => item.id === paragraph.id ? { ...item, text } : item));
      }} />
    </Field>)}
    <button className="btn-primary self-start" disabled={busy || paragraphs.some(paragraph => !paragraph.text.trim())}>Save & recompile PDF</button>
  </form>;
}

function CLFindings({ result }: { result: CLReviewResult }) {
  return <div className="stack">
    <p className="text-sm text-slate-700">{result.summary}</p>
    {result.schema_version === 'cl_review.v1' && <>
      <section className="grid gap-2">
        <h3 className="section-title">Strengths</h3>
        {!result.strengths.length && <p className="text-sm text-slate-600">No strengths noted.</p>}
        {result.strengths.map(point => <article key={point.id} className="rounded-lg bg-emerald-50 p-2.5 text-sm">
          <h4 className="font-semibold">{point.point}</h4><p>{point.explanation}</p>
          {point.paragraph_id && <div className="mono text-slate-600">Paragraph: {point.paragraph_id}</div>}
        </article>)}
      </section>
      <section className="grid gap-2">
        <h3 className="section-title">Weak Points</h3>
        {!result.weak_points.length && <p className="text-sm text-slate-600">No weak points flagged.</p>}
        {result.weak_points.map(point => <article key={point.id} className="grid gap-1 rounded-lg bg-slate-50 p-2.5 text-sm">
          <div className="actions"><Badge tone={severityTones[point.severity]}>{point.severity}</Badge><FixClassBadge value={point.fix_class} /></div>
          <h4 className="font-semibold">{point.id} · {point.issue}</h4><p>{point.explanation}</p>
          {point.paragraph_id && <div className="mono text-slate-600">Paragraph: {point.paragraph_id}</div>}
        </article>)}
      </section>
    </>}
    {result.info_questions.length > 0 && <section className="grid gap-2">
      <h3 className="section-title">Cover letter evidence questions</h3>
      <ul className="list-disc space-y-1 pl-5 text-sm">{result.info_questions.map(question => <li key={question.id}>{question.question}</li>)}</ul>
    </section>}
  </div>;
}
