import { useRef, useState } from 'react';
import { Plus } from 'lucide-react';
import type { Api } from '../../api';
import type { ProfileFact, ProfileFactInput, SkillComfort } from '../../types';
import { useAction, useLoad, useWorkspace } from '../../workspace';
import { Empty, Field, LoadState, Modal, Notice, listLines } from '../../components/ui';
import { FactTags, factText, readForm } from './FactFields';

const loadFacts = (api: Api, signal: AbortSignal) => api.facts(signal);
const comfortOptions: Record<SkillComfort, string> = {
  comfortable: 'Comfortable — list it', learning: 'Learning — list with care', do_not_list: 'Do not list — coursework only',
};
const skillName = (fact: ProfileFact) => factText(fact.data_json?.name) || fact.text;
const skillCategory = (fact: ProfileFact) => factText(fact.data_json?.category).trim();
const categoryKey = (name: string) => name.toLowerCase();
const otherSkills = 'Other skills (uncategorised)';
const newCategory = 'new';
const categoryValue = (name: string) => `cat:${name}`;
function skillComfort(fact?: ProfileFact): SkillComfort {
  const value = fact?.data_json?.comfort;
  return value === 'learning' || value === 'do_not_list' ? value : 'comfortable';
}

export function Skills() {
  const { api, dismiss } = useWorkspace();
  const { data: facts, error, setData } = useLoad(loadFacts);
  const { busy, run } = useAction();
  const [editing, setEditing] = useState<{ id?: string }>();
  const [removing, setRemoving] = useState<ProfileFact>();
  const [pendingComfort, setPendingComfort] = useState<{ id: string; comfort: SkillComfort }>();
  const [customCategories, setCustomCategories] = useState<string[]>([]);
  const skills = (facts ?? []).filter(fact => fact.kind === 'skill');
  const categoryNames = new Map<string, string>();
  for (const name of [...skills.map(skillCategory), ...customCategories]) {
    if (name && !categoryNames.has(categoryKey(name))) categoryNames.set(categoryKey(name), name);
  }
  const categories = [...categoryNames.values()].sort((a, b) => a.localeCompare(b));
  const addCategory = (name: string) => {
    const existing = categoryNames.get(categoryKey(name));
    if (existing) return existing;
    setCustomCategories(names => [...names, name]);
    return name;
  };
  const close = () => setEditing(undefined);
  const open = (id?: string) => { dismiss(); setEditing({ id }); };
  const record = (saved: ProfileFact) => setData(current => [...(current ?? []).filter(fact => fact.id !== saved.id), saved]
    .sort((a, b) => a.id.localeCompare(b.id)));
  const save = (body: ProfileFactInput, id?: string) => void run(() => id ? api.updateFact(id, body) : api.addFact(body), saved => {
    record(saved);
    close();
  }, 'Skill saved.');
  const adding = !!editing && !editing.id;
  const editor = { categories, addCategory, busy, save, cancel: close };

  return <section className="stack">
    <header className="card actions justify-between">
      <div><h2 className="section-title">Skills &amp; comfort</h2><p className="mt-1 text-sm text-slate-600">Group your skills and set what you’re comfortable listing in a CV.</p></div>
      <button className="btn" disabled={busy || !facts} aria-expanded={adding} onClick={() => adding ? close() : open()}>
        <Plus size={16} /> Add skill
      </button>
    </header>
    {!facts ? <LoadState error={error} /> : <>
      {error && <Notice kind="error">{error}</Notice>}
      {adding && <div className="card"><SkillEditor {...editor} /></div>}
      {!skills.length && !adding && <Empty>No skills yet. Add a skill to get started.</Empty>}
      {[...categories, ''].map(category => {
        const group = skills.filter(fact => categoryKey(skillCategory(fact)) === categoryKey(category))
          .sort((a, b) => skillName(a).localeCompare(skillName(b)));
        if (!group.length) return null;
        return <section key={category} className="grid gap-2">
          <h3 className="eyebrow">{category || otherSkills}</h3>
          {group.map(fact => {
            const name = skillName(fact);
            const note = factText(fact.data_json?.note);
            const isEditing = editing?.id === fact.id;
            return <article key={fact.id} className="card">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <h4 className="break-words text-sm font-semibold">{name}</h4>
                  {note && <p className="mt-0.5 whitespace-pre-wrap break-words text-sm text-slate-600">{note}</p>}
                </div>
                <div className="actions">
                  <select className="input w-auto max-w-full" aria-label={`Comfort for ${name}`} disabled={busy || isEditing}
                    value={pendingComfort?.id === fact.id ? pendingComfort.comfort : skillComfort(fact)} onChange={event => {
                      const comfort = event.currentTarget.value as SkillComfort;
                      setPendingComfort({ id: fact.id, comfort });
                      void run(() => api.updateFact(fact.id, { kind: fact.kind, text: fact.text, pii: fact.pii, tags: fact.tags,
                        data_json: { ...fact.data_json, comfort } }), record, 'Skill comfort saved.')
                        .finally(() => setPendingComfort(undefined));
                    }}><ComfortOptions /></select>
                  <button className="btn" aria-label={`Edit ${name}`} aria-expanded={isEditing} disabled={busy}
                    onClick={() => isEditing ? close() : open(fact.id)}>Edit</button>
                  <button className="btn" aria-label={`Remove ${name}`} disabled={busy} onClick={() => { dismiss(); setRemoving(fact); }}>Remove</button>
                </div>
              </div>
              {isEditing && <div className="mt-3 rounded-lg bg-slate-50 p-3"><SkillEditor fact={fact} {...editor} /></div>}
            </article>;
          })}
        </section>;
      })}
    </>}
    {removing && <Modal title="Remove this skill?" onClose={busy ? undefined : () => setRemoving(undefined)}>
      <p className="break-words text-sm">{skillName(removing)}</p>
      <button className="btn-danger self-start" disabled={busy} onClick={() => void run(() => api.deleteFact(removing.id), () => {
        setData(current => current?.filter(fact => fact.id !== removing.id));
        if (editing?.id === removing.id) close();
        setRemoving(undefined);
      }, 'Skill removed.')}>Remove skill</button>
    </Modal>}
  </section>;
}

function ComfortOptions() {
  return <>{Object.entries(comfortOptions).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</>;
}

function SkillEditor({ fact, categories, addCategory, busy, save, cancel }: {
  fact?: ProfileFact; categories: string[]; addCategory: (name: string) => string; busy: boolean;
  save: (body: ProfileFactInput, id?: string) => void; cancel: () => void;
}) {
  const [category, setCategory] = useState(() => categories.find(name => fact && categoryKey(name) === categoryKey(skillCategory(fact))) ?? '');
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState('');
  const categorySelect = useRef<HTMLSelectElement>(null);
  const closeCategory = () => { setAdding(false); setDraft(''); categorySelect.current?.focus(); };
  const commitCategory = () => {
    const name = draft.trim();
    if (!name) return;
    const selected = addCategory(name);
    setCategory(selected);
    closeCategory();
    return selected;
  };
  return <form className="grid gap-3" onSubmit={event => {
    event.preventDefault();
    const field = readForm(event.currentTarget);
    const name = field('name');
    if (!name) return;
    const selected = adding ? commitCategory() : category;
    if (selected === undefined) return;
    save({ kind: 'skill', text: name, pii: fact?.pii, tags: listLines(field('tags')),
      data_json: { ...fact?.data_json, name, category: selected, comfort: field('comfort'), note: field('note') } }, fact?.id);
  }}>
    <fieldset disabled={busy} className="grid items-start gap-3 sm:grid-cols-2">
      <Field label="Skill name"><input className="input" name="name" defaultValue={fact && skillName(fact)} required pattern=".*\S.*" /></Field>
      <Field label="Category"><select ref={categorySelect} className="input"
        value={adding ? newCategory : category ? categoryValue(category) : ''} onChange={event => {
          const value = event.currentTarget.value;
          if (value === newCategory) setAdding(true);
          else { setCategory(value.slice('cat:'.length)); closeCategory(); }
        }}>
        <option value="">{otherSkills}</option>
        {categories.map(name => <option key={name} value={categoryValue(name)}>{name}</option>)}
        <option value={newCategory}>+ Add new category…</option>
      </select></Field>
      {adding && <div className="flex flex-wrap items-end gap-2 sm:col-span-2">
        <Field label="New category"><input className="input" autoFocus required pattern=".*\S.*" value={draft} onChange={event => setDraft(event.target.value)}
          onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); commitCategory(); } }} /></Field>
        <button className="btn" type="button" disabled={!draft.trim()} onClick={commitCategory}>Add</button>
        <button className="btn" type="button" onClick={closeCategory}>Cancel</button>
      </div>}
      <Field label="Comfort"><select className="input" name="comfort" defaultValue={skillComfort(fact)}><ComfortOptions /></select></Field>
      <Field label="Note (optional)"><textarea className="input" name="note" rows={2} defaultValue={factText(fact?.data_json?.note)} /></Field>
      <FactTags fact={fact} />
    </fieldset>
    <div className="actions">
      <button className="btn-primary" disabled={busy}>Save skill</button>
      <button className="btn" type="button" disabled={busy} onClick={cancel}>Cancel</button>
    </div>
  </form>;
}
