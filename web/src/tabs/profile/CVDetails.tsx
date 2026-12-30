import { useId, useState } from 'react';
import { Plus } from 'lucide-react';
import type { Api } from '../../api';
import type { Json, JsonObject, MasterNotes, ProfileFact, ProfileFactInput, SkillComfort } from '../../types';
import { useAction, useLoad, useWorkspace } from '../../workspace';
import { Badge, Field, LoadState, Modal, Notice, listLines } from '../../components/ui';

const loadFacts = (api: Api, signal: AbortSignal) => api.facts(signal);
const loadNotes = (api: Api, signal: AbortSignal) => api.masterNotes(signal);
const noteFields = [
  ['positioning', 'POSITIONING SUMMARY'], ['targetDirection', 'TARGET DIRECTION'],
  ['tailoringAngles', 'TAILORING ANGLES'], ['guardrails', 'GUARDRAILS'],
] as const;
const comfortOptions: Record<SkillComfort, string> = {
  comfortable: 'Comfortable — list it', learning: 'Learning — list with care',
  do_not_list: 'Do not list — coursework only',
};

interface EntrySection {
  heading: string;
  add: string;
  kind: 'experience' | 'bullet' | 'education' | 'award';
  additional?: boolean;
  fields: readonly (readonly [key: string, label: string, ...aliases: string[]])[];
  body: string;
}
const workFields = [['role', 'Role', 'title'], ['org', 'Organisation'], ['dates', 'Dates']] as const;
const sections: EntrySection[] = [
  { heading: 'Experience', add: 'experience', kind: 'experience', fields: [...workFields, ['location', 'Location']], body: 'Description or bullets' },
  { heading: 'Projects', add: 'project', kind: 'bullet', fields: [['title', 'Title'], ['context', 'Context', 'org'], ['dates', 'Dates']], body: 'Description or bullets' },
  { heading: 'Additional experience', add: 'additional experience', kind: 'experience', additional: true, fields: workFields, body: 'Description or bullets' },
  { heading: 'Education', add: 'education', kind: 'education', fields: [['degree', 'Degree', 'title'], ['university', 'Institution', 'org', 'institution'], ['dates', 'Dates'], ['grade', 'Grade']], body: 'Highlights' },
  { heading: 'Achievements', add: 'achievement', kind: 'award', fields: [['title', 'Title'], ['issuer', 'Issuer', 'org'], ['date', 'Date', 'dates']], body: 'Details' },
];
type Editing = { section: 'skills' | EntrySection; id?: string };
const text = (value: Json | undefined) => typeof value === 'string' ? value : '';
const skillName = (fact: ProfileFact) => text(fact.data_json?.name) || fact.text;
const skillCategory = (fact: ProfileFact) => text(fact.data_json?.category) || 'Other skills';
const skillComfort = (fact?: ProfileFact): SkillComfort => {
  const value = fact?.data_json?.comfort;
  return value === 'learning' || value === 'do_not_list' ? value : 'comfortable';
};

export function CVDetails() {
  const { api } = useWorkspace();
  const { data: facts, error, setData } = useLoad(loadFacts);
  const { notes, loadingError, changes, change, submit, busy: saving } = useNotes();
  const { busy, run } = useAction();
  const [editing, setEditing] = useState<Editing>();
  const [removing, setRemoving] = useState<{ fact: ProfileFact; label: string }>();
  const [pendingComfort, setPendingComfort] = useState<{ id: string; comfort: SkillComfort }>();
  const categoryList = useId();
  const skills = (facts ?? []).filter(fact => fact.kind === 'skill');
  const categories = [...new Set(skills.map(skillCategory))].sort((a, b) => a.localeCompare(b));
  const close = () => setEditing(undefined);

  const persist = (body: ProfileFactInput, id?: string) => id ? api.updateFact(id, body) : api.addFact(body);
  const record = (saved: ProfileFact) => setData(current => [...(current ?? []).filter(fact => fact.id !== saved.id), saved]
    .sort((a, b) => a.id.localeCompare(b.id)));
  const save = (body: ProfileFactInput, id?: string) => void run(() => persist(body, id), saved => {
    record(saved);
    close();
  }, 'CV details saved.');

  return <div className="stack">
    <header>
      <h2 className="text-lg font-semibold">What tailoring draws on — edit anything</h2>
      <p className="mt-1 text-sm text-slate-600">Your CV details drive local Typst drafts. M365 Copilot reviews the redacted CV with your tailoring preferences.</p>
    </header>
    <>
      <form className="card stack" onSubmit={event => { event.preventDefault(); submit(['toVerify']); }}>
        <div className="actions justify-between">
          <h3 className="section-title" id="still-to-confirm">Still to confirm</h3>
          {notes && <Badge>{listLines(changes.toVerify ?? notes.toVerify).length} to confirm</Badge>}
        </div>
        {loadingError && notes && <Notice kind="error">{loadingError}</Notice>}
        {notes ? <>
          <textarea className="input" aria-labelledby="still-to-confirm" rows={3} disabled={saving}
            placeholder="One thing to check per line" value={changes.toVerify ?? notes.toVerify}
            onChange={event => change('toVerify', event.target.value)} />
          <button className="btn-primary self-start" disabled={saving || changes.toVerify === undefined || changes.toVerify === notes.toVerify}>Save</button>
        </> : <LoadState error={loadingError} />}
      </form>
      {!facts ? <LoadState error={error} /> : <>
        {error && <Notice kind="error">{error}</Notice>}
        <section className="card stack">
          <div className="actions justify-between">
            <h3 className="section-title">Skills &amp; comfort</h3>
            <button className="btn" disabled={busy} aria-expanded={editing?.section === 'skills' && !editing.id}
              onClick={() => editing?.section === 'skills' && !editing.id ? close() : setEditing({ section: 'skills' })}><Plus size={15} /> Add skill</button>
          </div>
          <datalist id={categoryList}>{categories.map(category => <option key={category} value={category} />)}</datalist>
          {editing?.section === 'skills' && !editing.id && <SkillEditor categoryList={categoryList} busy={busy} save={save} cancel={close} />}
          {!skills.length && <p className="text-sm text-slate-600">No skills yet.</p>}
          {categories.map(category => <div key={category} className="grid gap-2">
            <h4 className="eyebrow">{category}</h4>
            {skills.filter(fact => skillCategory(fact) === category).sort((a, b) => skillName(a).localeCompare(skillName(b))).map(fact => {
              const name = skillName(fact);
              const note = text(fact.data_json?.note);
              const isEditing = editing?.id === fact.id;
              return <article key={fact.id} className="rounded-lg border border-slate-200 p-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="min-w-0">
                    <h5 className="break-words text-sm font-semibold">{name}</h5>
                    {note && <p className="mt-0.5 whitespace-pre-wrap break-words text-sm text-slate-600">{note}</p>}
                  </div>
                  <div className="actions">
                    <ComfortSelect label={`Comfort for ${name}`} value={pendingComfort?.id === fact.id ? pendingComfort.comfort : skillComfort(fact)}
                      disabled={busy || isEditing} change={comfort => {
                        setPendingComfort({ id: fact.id, comfort });
                        void run(() => persist({ kind: fact.kind, text: fact.text, pii: fact.pii, tags: fact.tags,
                          data_json: { ...fact.data_json, comfort } }, fact.id), record, 'Skill comfort saved.')
                          .finally(() => setPendingComfort(undefined));
                      }} />
                    <button className="btn" aria-label={`Edit ${name}`} aria-expanded={isEditing} disabled={busy}
                      onClick={() => isEditing ? close() : setEditing({ section: 'skills', id: fact.id })}>Edit</button>
                    <button className="btn" aria-label={`Remove ${name}`} disabled={busy} onClick={() => setRemoving({ fact, label: name })}>Remove</button>
                  </div>
                </div>
                {isEditing && <SkillEditor fact={fact} categoryList={categoryList} busy={busy} save={save} cancel={close} />}
              </article>;
            })}
          </div>)}
        </section>
        {sections.map(section => <section key={section.heading} className="card stack">
          <div className="actions justify-between">
            <h3 className="section-title">{section.heading}</h3>
            <button className="btn" disabled={busy} aria-expanded={editing?.section === section && !editing.id}
              onClick={() => editing?.section === section && !editing.id ? close() : setEditing({ section })}><Plus size={15} /> Add {section.add}</button>
          </div>
          {editing?.section === section && !editing.id && <EntryEditor section={section} busy={busy} save={save} cancel={close} />}
          <EntryList section={section} facts={facts} editing={editing} busy={busy} save={save} cancel={close}
            edit={id => setEditing({ section, id })} remove={(fact, label) => setRemoving({ fact, label })} />
        </section>)}
      </>}
      <form className="card stack" onSubmit={event => { event.preventDefault(); submit(noteFields.map(([key]) => key)); }}>
        <h3 className="section-title">Positioning, targets &amp; guardrails</h3>
        {notes ? <>
          <div className="grid gap-4 md:grid-cols-2">{noteFields.map(([key, label]) => <Field key={key} label={label}>
            <textarea className="input" rows={3} disabled={saving} value={changes[key] ?? notes[key]}
              onChange={event => change(key, event.target.value)} />
          </Field>)}</div>
          <button className="btn-primary self-start" disabled={saving || !noteFields.some(([key]) => changes[key] !== undefined && changes[key] !== notes[key])}>Save</button>
        </> : <LoadState error={loadingError} />}
      </form>
    </>
    {removing && <Modal title="Remove this CV entry?" onClose={busy ? undefined : () => setRemoving(undefined)}>
      <p className="break-words text-sm">{removing.label}</p>
      <button className="btn-danger self-start" disabled={busy} onClick={() => void run(() => api.deleteFact(removing.fact.id), () => {
        setData(current => current?.filter(fact => fact.id !== removing.fact.id));
        if (editing?.id === removing.fact.id) close();
        setRemoving(undefined);
      }, 'CV entry removed.')}>Remove entry</button>
    </Modal>}
  </div>;
}

function useNotes() {
  const { api } = useWorkspace();
  const { data: notes, error: loadingError, setData } = useLoad(loadNotes);
  const [changes, setChanges] = useState<Partial<MasterNotes>>({});
  const { busy, run } = useAction();
  const change = (key: keyof MasterNotes, value: string) => setChanges(current => ({ ...current, [key]: value }));
  function submit(keys: (keyof MasterNotes)[]) {
    if (!notes) return;
    const body = { ...notes };
    for (const key of keys) body[key] = changes[key] ?? notes[key];
    void run(() => api.saveMasterNotes(body), saved => {
      setData(saved);
      setChanges(current => {
        const remaining = { ...current };
        for (const key of keys) delete remaining[key];
        return remaining;
      });
    }, 'Notes saved.');
  }
  return { notes, loadingError, changes, busy, change, submit };
}

function ComfortSelect({ label, value, change, disabled }: { label: string; value: SkillComfort; change?: (value: SkillComfort) => void; disabled?: boolean }) {
  return <select className={`input ${change ? 'w-auto max-w-full' : ''}`} name="comfort" aria-label={label} disabled={disabled}
    {...(change ? { value, onChange: event => change(event.currentTarget.value as SkillComfort) } : { defaultValue: value })}>
    {Object.entries(comfortOptions).map(([key, copy]) => <option key={key} value={key}>{copy}</option>)}
  </select>;
}

interface EditorProps {
  fact?: ProfileFact;
  busy: boolean;
  save: (body: ProfileFactInput, id?: string) => void;
  cancel: () => void;
}
const readForm = (form: HTMLFormElement) => {
  const fields = new FormData(form);
  return (key: string) => String(fields.get(key) ?? '').trim();
};
function SkillEditor({ fact, categoryList, busy, save, cancel }: EditorProps & { categoryList: string }) {
  return <form className="mt-3 grid gap-3 rounded-lg bg-slate-50 p-3" onSubmit={event => {
    event.preventDefault();
    const field = readForm(event.currentTarget);
    const name = field('name');
    save({ kind: 'skill', text: name, pii: fact?.pii, tags: listLines(field('tags')),
      data_json: { ...fact?.data_json, name, category: field('category'), comfort: field('comfort'), note: field('note') } }, fact?.id);
  }}>
    <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2">
      <Field label="Skill name"><input className="input" name="name" defaultValue={fact && skillName(fact)} required /></Field>
      <Field label="Category"><input className="input" name="category" list={categoryList} defaultValue={text(fact?.data_json?.category)} /></Field>
      <Field label="Comfort"><ComfortSelect label="Comfort" value={skillComfort(fact)} /></Field>
      <Field label="Note (optional)"><textarea className="input" name="note" rows={2} defaultValue={text(fact?.data_json?.note)} /></Field>
      <FactTags fact={fact} />
    </fieldset>
    <EditorActions busy={busy} cancel={cancel} />
  </form>;
}

function entryFields(fact: ProfileFact, section: EntrySection) {
  return section.fields.map(([key, , ...aliases]) => text(fact.data_json?.[key] ?? aliases.map(alias => fact.data_json?.[alias]).find(value => value)));
}
function entryBody(fact: ProfileFact, headings: string[]) {
  const bullets = fact.data_json?.bullets;
  if (Array.isArray(bullets) && bullets.length) return bullets.map(text).filter(Boolean).join('\n');
  return text(bullets) || text(fact.data_json?.description) || (headings.includes(fact.text) ? '' : fact.text);
}
function EntryList({ section, facts, editing, busy, save, cancel, edit, remove }: EditorProps & {
  section: EntrySection; facts: ProfileFact[]; editing?: Editing;
  edit: (id: string) => void; remove: (fact: ProfileFact, label: string) => void;
}) {
  const entries = facts.filter(fact => fact.kind === section.kind && !fact.data_json?.review_answer &&
    Boolean(section.additional) === (fact.kind === 'experience' && fact.data_json?.section === 'Additional Experience'));
  if (!entries.length) return <p className="text-sm text-slate-600">Nothing added yet.</p>;
  return <div className="grid gap-2">{entries.map(fact => {
    const headings = entryFields(fact, section).filter(Boolean);
    const body = entryBody(fact, headings);
    const [title, ...meta] = headings;
    const label = title || listLines(fact.text)[0] || fact.text;
    const isEditing = editing?.id === fact.id;
    return <article className="rounded-lg border border-slate-200 p-3" key={fact.id}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 basis-64">
          {title && <h4 className="break-words text-sm font-semibold">{title}</h4>}
          {!!meta.length && <p className="mt-0.5 break-words text-sm text-slate-600">{meta.join(' · ')}</p>}
          {body && <p className="mt-1 whitespace-pre-wrap break-words text-sm text-slate-700">{body}</p>}
          {!!fact.tags?.length && <div className="actions mt-2">{fact.tags.map((tag, index) => <Badge key={`${tag}-${index}`}>{tag}</Badge>)}</div>}
        </div>
        <div className="actions">
          <button className="btn" aria-label={`Edit ${label}`} aria-expanded={isEditing} disabled={busy} onClick={() => isEditing ? cancel() : edit(fact.id)}>Edit</button>
          <button className="btn" aria-label={`Remove ${label}`} disabled={busy} onClick={() => remove(fact, label)}>Remove</button>
        </div>
      </div>
      {isEditing && <EntryEditor section={section} fact={fact} busy={busy} save={save} cancel={cancel} />}
    </article>;
  })}</div>;
}

function EntryEditor({ section, fact, busy, save, cancel }: EditorProps & { section: EntrySection }) {
  const initial = fact ? entryFields(fact, section) : [];
  const [error, setError] = useState('');
  return <form className="mt-3 grid gap-3 rounded-lg bg-slate-50 p-3" onChange={() => setError('')} onSubmit={event => {
    event.preventDefault();
    const field = readForm(event.currentTarget);
    const headings = section.fields.map(([key]) => [key, field(key)] as const);
    const bullets = listLines(field('bullets'));
    const data: JsonObject = { ...fact?.data_json, ...Object.fromEntries(headings), bullets };
    if (section.additional) data.section = 'Additional Experience';
    delete data.description;
    const text = bullets.join('\n') || headings.find(([, value]) => value)?.[1];
    if (!text) { setError('Enter a heading or some details.'); return; }
    save({ kind: section.kind, text, data_json: data, tags: listLines(field('tags')), pii: fact?.pii }, fact?.id);
  }}>
    <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2">
      {section.fields.map(([key, label], index) => <Field key={key} label={label}>
        <input className="input" name={key} defaultValue={initial[index]} required={!fact && index === 0} />
      </Field>)}
      <div className="sm:col-span-2"><Field label={section.body} hint="Use one line per bullet.">
        <textarea className="input" name="bullets" rows={3} defaultValue={fact && entryBody(fact, initial)} />
      </Field></div>
      <FactTags fact={fact} />
    </fieldset>
    {error && <Notice kind="error">{error}</Notice>}
    <EditorActions busy={busy} cancel={cancel} />
  </form>;
}

function FactTags({ fact }: { fact?: ProfileFact }) {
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

function EditorActions({ busy, cancel }: { busy: boolean; cancel: () => void }) {
  return <div className="actions">
    <button className="btn-primary" disabled={busy}>Save</button>
    <button className="btn" type="button" disabled={busy} onClick={cancel}>Cancel</button>
  </div>;
}
