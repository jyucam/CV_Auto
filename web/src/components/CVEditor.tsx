import { useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import type { Bullet, CVDocument } from '../types';
import { Field, Notice } from './ui';

type Section = CVDocument['sections'][number];

export function CVEditor({ initial, busy, save }: { initial: CVDocument; busy: boolean; save: (doc: CVDocument) => void }) {
  const [contact, setContact] = useState(() => Object.entries(initial.contact).map(([name, value]) => ({ id: crypto.randomUUID(), name, value })));
  const [sections, setSections] = useState(() => initial.sections.map(section => ({ ...section, id: crypto.randomUUID() })));
  const [error, setError] = useState('');
  const updateSection = (id: string, update: (section: Section) => Section) => {
    setSections(rows => rows.map(row => row.id === id ? { ...update(row), id } : row));
  };
  function setBullet(sectionId: string, bulletId: string, update: (bullet: Bullet) => Bullet) {
    updateSection(sectionId, section => ({ ...section, bullets: section.bullets.map(bullet => bullet.id === bulletId ? update(bullet) : bullet) }));
  }

  return <form className="stack rounded-xl border border-slate-200 p-3" onSubmit={event => {
    event.preventDefault();
    const entries = contact.filter(row => row.value.trim()).map(row => [row.name.trim(), row.value.trim()] as const);
    if (entries.some(([name]) => !name) || new Set(entries.map(([name]) => name)).size !== entries.length) {
      setError('Name each contact field with a value, and use each field name only once.');
      return;
    }
    setError('');
    save({ contact: Object.fromEntries(entries), sections: sections.map(({ heading, bullets }) => ({ heading, bullets })) });
  }}>
    <div><h3 className="section-title">Contact & sections</h3><p className="text-xs text-slate-600">Saving compiles a new PDF version. Review patches stay with the original version.</p></div>
    {error && <Notice kind="error">{error}</Notice>}
    <fieldset className="stack" disabled={busy}>
      <legend className="mb-2 text-sm font-semibold">Contact fields</legend>
      {contact.map(row => <div className="grid grid-cols-[1fr_2fr_auto] items-center gap-2" key={row.id}>
        <input className="input" aria-label="Contact field name" value={row.name} placeholder="e.g. email"
          onChange={event => setContact(items => items.map(item => item.id === row.id ? { ...item, name: event.target.value } : item))} />
        <input className="input" aria-label={row.name || 'Contact field value'} value={row.value}
          onChange={event => setContact(items => items.map(item => item.id === row.id ? { ...item, value: event.target.value } : item))} />
        <button type="button" className="btn-icon" aria-label={`Remove ${row.name || 'contact field'}`} onClick={() => setContact(items => items.filter(item => item.id !== row.id))}><Trash2 size={15} /></button>
      </div>)}
      <button type="button" className="btn self-start" onClick={() => setContact(items => [...items, { id: crypto.randomUUID(), name: '', value: '' }])}><Plus size={15} /> Add contact field</button>
    </fieldset>
    {sections.map(section => <fieldset key={section.id} className="stack rounded-lg bg-slate-50 p-3" disabled={busy}>
      <div className="grid grid-cols-[1fr_auto] items-end gap-2">
        <Field label="Section heading"><input className="input" required value={section.heading} onChange={event => updateSection(section.id, current => ({ ...current, heading: event.target.value }))} /></Field>
        <button type="button" className="btn-icon" aria-label="Remove section" onClick={() => setSections(items => items.filter(item => item.id !== section.id))}><Trash2 size={15} /></button>
      </div>
      {section.bullets.map((bullet, index) => <div key={bullet.id} className="grid grid-cols-[1fr_auto] gap-2">
        <Field label={`Bullet ${index + 1}`} hint={bullet.fact_ids.length ? `Facts: ${bullet.fact_ids.join(', ')}` : undefined}>
          <textarea className="input" rows={3} required value={bullet.text} onChange={event => setBullet(section.id, bullet.id, current => ({ ...current, text: event.target.value }))} />
        </Field>
        <button type="button" className="btn-icon mt-5" aria-label={`Remove bullet ${index + 1}`} onClick={() => updateSection(section.id,
          current => ({ ...current, bullets: current.bullets.filter(item => item.id !== bullet.id) }))}><Trash2 size={15} /></button>
      </div>)}
      <button type="button" className="btn self-start" onClick={() => updateSection(section.id, current => ({ ...current,
        bullets: [...current.bullets, { id: `manual.${crypto.randomUUID()}`, text: '', fact_ids: [] }] }))}><Plus size={15} /> Add bullet</button>
    </fieldset>)}
    <div className="actions">
      <button type="button" className="btn" disabled={busy} onClick={() => setSections(items => [...items, { id: crypto.randomUUID(), heading: '', bullets: [] }])}><Plus size={15} /> Add section</button>
      <button className="btn-primary" disabled={busy}>{busy ? 'Compiling…' : 'Save & recompile PDF'}</button>
    </div>
  </form>;
}
