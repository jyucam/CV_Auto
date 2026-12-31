import { useState, type ReactNode } from 'react';
import { Plus } from 'lucide-react';
import type { Api } from '../api';
import type { Answer, AnswerInput, AnswerKind, Health } from '../types';
import { useAction, useLoad, useWorkspace } from '../workspace';
import { Badge, Empty, Field, LoadState, Modal, Notice, listLines } from '../components/ui';
import { ApplicationDetails } from './profile/ApplicationDetails';
import { CVArchetypes } from './profile/CVArchetypes';
import { CVBlocks } from './profile/CVBlocks';
import { CoverLetterBlocks } from './profile/CoverLetterBlocks';
import { Skills } from './profile/Skills';

const answerKinds: AnswerKind[] = ['factual', 'motivational', 'behavioral', 'eligibility', 'eeo'];
const loadAnswers = (api: Api, signal: AbortSignal) => api.answers(signal);
const views = ['CV Blocks', 'Skills', 'CV Archetypes', 'Cover Letter Blocks', 'Application details', 'Answer bank'] as const;

export function Profile({ review }: { review: Health['review'] }) {
  const { dismiss } = useWorkspace();
  const [view, setView] = useState<(typeof views)[number]>('CV Blocks');
  return <section className="stack">
    <nav className="card actions" aria-label="Profile views">
      {views.map(label => <button key={label} className={view === label ? 'btn-primary' : 'btn'} aria-pressed={view === label}
        onClick={() => { dismiss(); setView(label); }}>{label}</button>)}
    </nav>
    {view === 'CV Blocks' && <CVBlocks />}
    {view === 'Skills' && <Skills />}
    {view === 'CV Archetypes' && <CVArchetypes review={review} />}
    {view === 'Cover Letter Blocks' && <CoverLetterBlocks />}
    <div hidden={view !== 'Application details'}><ApplicationDetails /></div>
    {view === 'Answer bank' && <AnswerBank />}
  </section>;
}

function AnswerBank() {
  const { api, dismiss } = useWorkspace();
  const { data: answers, error } = useLoad(loadAnswers);
  const [editing, setEditing] = useState<{ answer?: Answer }>();
  const [deleting, setDeleting] = useState<Answer>();
  const { busy, run } = useAction();
  const open = (answer?: Answer) => { dismiss(); setEditing({ answer }); };
  return <section className="stack">
    <header className="card actions justify-between">
      <div><h2 className="section-title">Answer bank</h2><p className="mt-1 text-sm text-slate-600">Review and approve answers you want to reuse.</p></div>
      <button className="btn" onClick={() => open()}><Plus size={16} /> Add answer</button>
    </header>
    {answers ? <>
      {error && <Notice kind="error">{error}</Notice>}
      {!answers.length && <Empty>No saved answers. Add one here or save one during CP2 review.</Empty>}
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{answers.map(answer => <RecordCard key={answer.id} title={answer.canonical_q} text={answer.answer}
        badges={<><Badge>{answer.kind} · {answer.region}</Badge><Badge tone={answer.approved_at ? 'emerald' : 'amber'}>{answer.approved_at ? 'approved' : 'not approved'}</Badge>
          {!!answer.sensitive && <Badge tone="red">sensitive</Badge>}</>}
        edit={() => open(answer)} remove={() => { dismiss(); setDeleting(answer); }} />)}</div>
    </> : <LoadState error={error} />}
    {editing && <AnswerEditor answer={editing.answer} close={() => setEditing(undefined)} />}
    {deleting && <Modal title="Delete this answer?" onClose={busy ? undefined : () => setDeleting(undefined)}>
      <p className="break-words text-sm">{deleting.canonical_q}</p>
      <button className="btn-danger self-start" disabled={busy} onClick={() => void run(() => api.deleteAnswer(deleting.id),
        () => setDeleting(undefined), 'Answer deleted.')}>Delete answer</button>
    </Modal>}
  </section>;
}

function RecordCard({ title, text, badges, edit, remove }: { title: string; text: string; badges: ReactNode; edit: () => void; remove: () => void }) {
  return <article className="card grid content-start gap-2">
    <h3 className="section-title break-words">{title}</h3><div className="actions">{badges}</div>
    <p className="line-clamp-4 whitespace-pre-wrap break-words text-sm text-slate-700">{text}</p>
    <div className="actions"><button className="btn" onClick={edit}>Edit</button><button className="btn" onClick={remove}>Delete</button></div>
  </article>;
}

function AnswerEditor({ answer, close }: { answer?: Answer; close: () => void }) {
  const { api } = useWorkspace();
  const { busy, run } = useAction();
  return <Modal title={answer ? 'Edit answer' : 'Add answer'} onClose={busy ? undefined : close} wide>
    <form className="stack" onSubmit={event => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      const field = (name: string) => String(fields.get(name) ?? '').trim();
      const body: AnswerInput = { canonical_q: field('canonical_q'), answer: field('answer'), kind: field('kind') as AnswerKind,
        region: field('region') as AnswerInput['region'], variants_json: listLines(field('variants_json')),
        fact_ids_json: listLines(field('fact_ids_json')), sensitive: fields.has('sensitive'), approved: fields.has('approved') };
      void run(() => answer ? api.updateAnswer(answer.id, body) : api.addAnswer(body), close, 'Answer saved.');
    }}>
      <Field label="Canonical question"><input className="input" name="canonical_q" required defaultValue={answer?.canonical_q} /></Field>
      <Field label="Answer"><textarea className="input" name="answer" required rows={4} defaultValue={answer?.answer} /></Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Answer kind"><select className="input" name="kind" defaultValue={answer?.kind ?? 'factual'}>{answerKinds.map(kind => <option key={kind}>{kind}</option>)}</select></Field>
        <Field label="Region"><select className="input" name="region" defaultValue={answer?.region ?? 'ANY'}><option>ANY</option><option>UK</option><option>HK</option></select></Field>
        <Field label="Question variants" hint="One variation per line"><textarea className="input" name="variants_json" rows={3} defaultValue={answer?.variants_json?.join('\n')} /></Field>
        <Field label="Supporting fact IDs" hint="One existing fact ID per line"><textarea className="input font-mono" name="fact_ids_json" rows={3} defaultValue={answer?.fact_ids_json?.join('\n')} /></Field>
      </div>
      <div className="actions text-sm">
        <label className="actions"><input type="checkbox" name="sensitive" defaultChecked={!!answer?.sensitive} /> Sensitive</label>
        <label className="actions"><input type="checkbox" name="approved" defaultChecked={!!answer?.approved_at} /> Approve for reuse</label>
      </div>
      <p className="text-xs text-slate-600">Muse packets only use matching, approved answers that are not marked sensitive or EEO.</p>
      <button className="btn-primary self-start" disabled={busy}>Save answer</button>
    </form>
  </Modal>;
}
