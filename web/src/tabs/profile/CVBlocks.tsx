import { useState } from 'react';
import { Plus } from 'lucide-react';
import type { Api } from '../../api';
import type { Archetypes, Json, JsonObject, ProfileFact, ProfileFactInput } from '../../types';
import { useAction, useLoad, useWorkspace } from '../../workspace';
import { loadArchetypes } from '../../components/ArchetypeSelect';
import { Badge, Field, LoadState, Modal, Notice, listLines } from '../../components/ui';
import { FactTags, factText, readForm } from './FactFields';

const loadFacts = (api: Api, signal: AbortSignal) => api.facts(signal);
const loadNotes = (api: Api, signal: AbortSignal) => api.masterNotes(signal);
const DEFAULT = ''; // Distinct from every slug, including a custom archetype named "default".
const additionalExperience = 'Additional Experience';
interface EntrySection {
  heading: string;
  add: string;
  kind: 'experience' | 'bullet' | 'education' | 'award';
  additional?: true;
  supportsVariants?: true;
  fields: readonly (readonly [key: string, label: string, ...aliases: string[]])[];
  body: string;
}
const workFields = [['role', 'Role', 'title'], ['org', 'Organisation'], ['dates', 'Dates']] as const;
const sections: EntrySection[] = [
  { heading: 'Experience', add: 'experience', kind: 'experience', supportsVariants: true,
    fields: [...workFields, ['location', 'Location']], body: 'Description or bullets' },
  { heading: 'Projects', add: 'project', kind: 'bullet', supportsVariants: true,
    fields: [['title', 'Title'], ['context', 'Context', 'org'], ['dates', 'Dates']], body: 'Description or bullets' },
  { heading: 'Additional experience', add: 'additional experience', kind: 'experience', additional: true, supportsVariants: true,
    fields: workFields, body: 'Description or bullets' },
  { heading: 'Education', add: 'education', kind: 'education',
    fields: [['degree', 'Degree', 'title'], ['university', 'University', 'org', 'institution'], ['dates', 'Dates'], ['grade', 'Grade']], body: 'Highlights' },
  { heading: 'Achievements', add: 'achievement', kind: 'award',
    fields: [['title', 'Title'], ['issuer', 'Issuer', 'org'], ['date', 'Date', 'dates']], body: 'Details' },
];

function entryFields(fact: ProfileFact, section: EntrySection) {
  return section.fields.map(([key, , ...aliases]) => factText(fact.data_json?.[key] ?? aliases.map(alias => fact.data_json?.[alias]).find(Boolean)));
}
function bulletText(value?: Json) {
  return listLines(Array.isArray(value) ? value.map(factText).join('\n') : factText(value)).join('\n');
}
function entryVariants(fact?: ProfileFact): Record<string, string> {
  const variants = fact?.data_json?.variant_bullets;
  return variants && typeof variants === 'object' && !Array.isArray(variants)
    ? Object.fromEntries(Object.entries(variants).map(([slug, bullets]) => [slug, bulletText(bullets)])) : {};
}
function entryBody(fact: ProfileFact, headings: string[]) {
  const bullets = fact.data_json?.bullets;
  const body = bulletText(bullets) || factText(fact.data_json?.description);
  if (body || headings.includes(fact.text) || (Array.isArray(bullets) && fact.data_json?.variant_bullets)) return body;
  return fact.text;
}
const override = (variants: Record<string, string>, slug: string) => Object.hasOwn(variants, slug) ? variants[slug] : '';
function jobTypes(archetypes: Archetypes, variants: Record<string, string> = {}) {
  const types = new Map([[DEFAULT, 'Default'], ...Object.entries(archetypes).map(([slug, { label }]) => [slug, label] as const)]);
  for (const slug of Object.keys(variants)) if (!types.has(slug)) types.set(slug, slug);
  return types;
}

export function CVBlocks() {
  const { api, dismiss } = useWorkspace();
  const { data: facts, error, setData } = useLoad(loadFacts);
  const { data: archetypes, error: archetypeError } = useLoad(loadArchetypes);
  const { busy, run } = useAction();
  const [editing, setEditing] = useState<{ section: EntrySection; id?: string }>();
  const [removing, setRemoving] = useState<{ fact: ProfileFact; label: string }>();
  const [preview, setPreview] = useState(DEFAULT);
  const [viewed, setViewed] = useState<Record<string, string>>({});
  const close = () => setEditing(undefined);
  const open = (section: EntrySection, id?: string) => { dismiss(); setEditing({ section, id }); };
  const save = (body: ProfileFactInput, id?: string) => void run(() => id ? api.updateFact(id, body) : api.addFact(body), saved => {
    setData(current => [...(current ?? []).filter(fact => fact.id !== saved.id), saved].sort((a, b) => a.id.localeCompare(b.id)));
    close();
  }, 'CV block saved.');
  const loadError = error || archetypeError;

  return <section className="stack">
    <header className="card actions justify-between">
      <div><h2 className="section-title">CV Blocks</h2><p className="mt-1 text-sm text-slate-600">Edit the evidence used in CV drafts and preview how it reads for each job type.</p></div>
      <Field label="View job type"><select className="input" disabled={!archetypes} value={preview} onChange={event => {
        setPreview(event.target.value);
        setViewed({});
      }}>
        {[...jobTypes(archetypes ?? {})].map(([slug, label]) => <option key={slug} value={slug}>{label}</option>)}
      </select></Field>
    </header>
    <StillToConfirm />
    {!facts || !archetypes ? <LoadState error={loadError} /> : <>
      {loadError && <Notice kind="error">{loadError}</Notice>}
      {sections.map(section => {
        const adding = editing?.section === section && !editing.id;
        const entries = facts.filter(fact => fact.kind === section.kind && !fact.data_json?.review_answer &&
          Boolean(section.additional) === (fact.kind === 'experience' && fact.data_json?.section === additionalExperience));
        const editor = { section, archetypes, busy, save, cancel: close };
        return <section key={section.heading} className="card stack">
          <div className="actions justify-between">
            <h3 className="section-title">{section.heading}</h3>
            <button className="btn" disabled={busy} aria-expanded={adding} onClick={() => adding ? close() : open(section)}>
              <Plus size={15} /> Add {section.add}
            </button>
          </div>
          {adding && <EntryEditor {...editor} initialVariant={preview} />}
          {!entries.length && !adding && <p className="text-sm text-slate-600">Nothing added yet.</p>}
          <div className="grid gap-2">{entries.map(fact => {
            const headings = entryFields(fact, section);
            const [title, ...meta] = headings.filter(Boolean);
            const label = title || listLines(fact.text)[0];
            const variants = entryVariants(fact);
            const types = jobTypes(archetypes, variants);
            const selected = types.has(viewed[fact.id]) ? viewed[fact.id] : preview;
            const tailored = section.supportsVariants ? override(variants, selected) : '';
            const body = tailored || entryBody(fact, headings);
            const isEditing = editing?.id === fact.id;
            return <article className="rounded-lg border border-slate-200 p-3" key={fact.id}>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1 basis-64">
                  {title && <h4 className="break-words text-sm font-semibold">{title}</h4>}
                  {!!meta.length && <p className="mt-0.5 break-words text-sm text-slate-600">{meta.join(' · ')}</p>}
                  {section.supportsVariants && <div className="mt-2">
                    <VariantSwitcher label={`Job type for ${label}`} {...{ types, variants }} value={selected}
                      change={slug => setViewed(current => ({ ...current, [fact.id]: slug }))} />
                  </div>}
                  {body && <p className="mt-2 whitespace-pre-wrap break-words text-sm text-slate-700">{body}</p>}
                  {section.supportsVariants && selected !== DEFAULT && !tailored &&
                    <p className="mt-1 text-xs text-slate-500">Using default bullets — edit to tailor for {types.get(selected)}</p>}
                  {!!fact.tags?.length && <div className="actions mt-2">{fact.tags.map((tag, index) => <Badge key={`${tag}-${index}`}>{tag}</Badge>)}</div>}
                </div>
                <div className="actions">
                  <button className="btn" aria-label={`Edit ${label}`} aria-expanded={isEditing} disabled={busy} onClick={() => isEditing ? close() : open(section, fact.id)}>Edit</button>
                  <button className="btn" aria-label={`Remove ${label}`} disabled={busy} onClick={() => { dismiss(); setRemoving({ fact, label }); }}>Remove</button>
                </div>
              </div>
              {isEditing && <div className="mt-3"><EntryEditor {...editor} fact={fact} initialVariant={selected} /></div>}
            </article>;
          })}</div>
        </section>;
      })}
    </>}
    {removing && <Modal title="Remove this CV entry?" onClose={busy ? undefined : () => setRemoving(undefined)}>
      <p className="break-words text-sm">{removing.label}</p>
      <button className="btn-danger self-start" disabled={busy} onClick={() => void run(() => api.deleteFact(removing.fact.id), () => {
        setData(current => current?.filter(fact => fact.id !== removing.fact.id));
        if (editing?.id === removing.fact.id) close();
        setRemoving(undefined);
      }, 'CV entry removed.')}>Remove entry</button>
    </Modal>}
  </section>;
}

function StillToConfirm() {
  const { api } = useWorkspace();
  const { data: notes, error, setData } = useLoad(loadNotes);
  const { busy, run } = useAction();
  const [change, setChange] = useState<string>();
  const value = change ?? notes?.toVerify ?? '';
  return <form className="card grid gap-2" onSubmit={event => {
    event.preventDefault();
    if (notes) void run(() => api.saveMasterNotes({ ...notes, toVerify: value }), saved => {
      setData(saved);
      setChange(undefined);
    }, 'Notes saved.');
  }}>
    <div className="actions justify-between">
      <h3 className="section-title" id="still-to-confirm">Still to confirm</h3>
      {notes && <Badge>{listLines(value).length} to confirm</Badge>}
    </div>
    {notes ? <>
      {error && <Notice kind="error">{error}</Notice>}
      <textarea className="input" aria-labelledby="still-to-confirm" rows={2} disabled={busy}
        placeholder="One thing to check per line" value={value} onChange={event => setChange(event.target.value)} />
      <button className="btn-primary justify-self-start" disabled={busy || value === notes.toVerify}>Save notes</button>
    </> : <LoadState error={error} />}
  </form>;
}

function VariantSwitcher({ label, types, variants, value, change }: {
  label: string; types: Map<string, string>; variants: Record<string, string>; value: string; change: (slug: string) => void;
}) {
  return <div className="actions" role="group" aria-label={label}>
    {[...types].map(([slug, label]) => <button type="button" key={slug} aria-pressed={value === slug} onClick={() => change(slug)}
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${value === slug
        ? 'border-slate-900 bg-slate-900 text-white' : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-100'}`}>
      {label}{override(variants, slug).trim() && <><span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
        <span className="sr-only"> (custom bullets)</span></>}
    </button>)}
  </div>;
}

function EntryEditor({ section, fact, archetypes, initialVariant, busy, save, cancel }: {
  section: EntrySection; fact?: ProfileFact; archetypes: Archetypes; initialVariant: string; busy: boolean;
  save: (body: ProfileFactInput, id?: string) => void; cancel: () => void;
}) {
  const initial = fact ? entryFields(fact, section) : [];
  const [defaultBullets, setDefaultBullets] = useState(() => fact ? entryBody(fact, initial) : '');
  const [variantBullets, setVariantBullets] = useState(() => entryVariants(fact));
  const [activeVariant, setActiveVariant] = useState(section.supportsVariants ? initialVariant : DEFAULT);
  const [error, setError] = useState('');
  const types = jobTypes(archetypes, variantBullets);
  const isDefault = activeVariant === DEFAULT;
  const bullets = isDefault ? defaultBullets : override(variantBullets, activeVariant);
  const updateBullets = (value: string) => {
    setError('');
    if (isDefault) setDefaultBullets(value);
    else setVariantBullets(current => ({ ...current, [activeVariant]: value }));
  };
  return <form className="grid gap-3 rounded-lg bg-slate-50 p-3" onChange={() => setError('')} onSubmit={event => {
    event.preventDefault();
    const field = readForm(event.currentTarget);
    const headings = section.fields.map(([key]) => [key, field(key)] as const);
    const defaults = listLines(defaultBullets);
    const data: JsonObject = { ...fact?.data_json, ...Object.fromEntries(headings), bullets: defaults };
    if (section.additional) data.section = additionalExperience;
    delete data.description;
    const variants = section.supportsVariants
      ? Object.entries(variantBullets).map(([slug, value]) => [slug, listLines(value)] as const).filter(([, lines]) => lines.length) : [];
    if (section.supportsVariants) {
      if (variants.length) data.variant_bullets = Object.fromEntries(variants);
      else delete data.variant_bullets;
    }
    const text = defaults.join('\n') || headings.find(([, value]) => value)?.[1] || variants[0]?.[1].join('\n');
    if (!text) { setError('Enter a heading or some details.'); return; }
    save({ kind: section.kind, text, data_json: data, tags: listLines(field('tags')), pii: fact?.pii }, fact?.id);
  }}>
    <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2">
      {section.fields.map(([key, label], index) => <Field key={key} label={label}>
        <input className="input" name={key} defaultValue={initial[index]} />
      </Field>)}
      <div className="grid gap-2 sm:col-span-2">
        {section.supportsVariants && <VariantSwitcher label="Job type to edit" types={types} variants={variantBullets} value={activeVariant} change={setActiveVariant} />}
        <Field label={section.body} hint={isDefault ? 'Use one line per bullet.' : `${types.get(activeVariant)} only. Leave empty to use Default.`}>
          <textarea className="input" rows={3} value={bullets} onChange={event => updateBullets(event.target.value)} />
        </Field>
        {!isDefault && <div className="actions">
          {bullets.trim() ? <button type="button" className="btn" onClick={() => updateBullets('')}>Clear override</button>
            : <button type="button" className="btn" disabled={!defaultBullets.trim()} onClick={() => updateBullets(defaultBullets)}>Copy from Default</button>}
        </div>}
      </div>
      <FactTags fact={fact} />
    </fieldset>
    {error && <Notice kind="error">{error}</Notice>}
    <div className="actions">
      <button className="btn-primary" disabled={busy}>Save</button>
      <button className="btn" type="button" disabled={busy} onClick={cancel}>Cancel</button>
    </div>
  </form>;
}
