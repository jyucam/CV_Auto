import { useState } from 'react';
import { Plus } from 'lucide-react';
import type { Archetypes, Variant } from '../../types';
import { useAction, useLoad, useWorkspace } from '../../workspace';
import { loadArchetypes } from '../../components/ArchetypeSelect';
import { Badge, Field, LoadState, Modal, Notice } from '../../components/ui';

export function CVArchetypes() {
  const { dismiss } = useWorkspace();
  const { data, error, setData } = useLoad(loadArchetypes);
  const [editing, setEditing] = useState<{ slug?: Variant }>();
  const open = (slug?: Variant) => { dismiss(); setEditing({ slug }); };
  return <section className="stack">
    <header className="card actions justify-between">
      <div><h2 className="section-title">CV Archetypes</h2><p className="mt-1 text-sm text-slate-600">Set how local drafts rank and limit evidence for each role family.</p></div>
      <button className="btn" disabled={!data} onClick={() => open()}><Plus size={16} /> Add archetype</button>
    </header>
    {!data ? <LoadState error={error} /> : <>
      {error && <Notice kind="error">{error}</Notice>}
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {Object.entries(data).map(([slug, archetype]) => <article key={slug} className="card flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0"><h3 className="section-title break-words">{archetype.label}</h3><Badge>{slug}</Badge></div>
          <button className="btn" aria-label={`Edit ${archetype.label}`} onClick={() => open(slug)}>Edit</button>
        </article>)}
      </div>
      {editing && <ArchetypeEditor archetypes={data} slug={editing.slug} close={() => setEditing(undefined)} saved={setData} />}
    </>}
  </section>;
}

function ArchetypeEditor({ archetypes, slug, close, saved }: {
  archetypes: Archetypes; slug?: Variant; close: () => void; saved: (archetypes: Archetypes) => void;
}) {
  const { api } = useWorkspace();
  const { busy, run } = useAction();
  const [slugError, setSlugError] = useState('');
  const [heading, setHeading] = useState('');
  const [customHeadings, setCustomHeadings] = useState<string[]>([]);
  const archetype = slug ? archetypes[slug] : undefined;
  const limits = new Map(Object.entries(archetype?.section_limits ?? {}));
  const headings = [...new Set([...Object.keys(archetypes.general.section_limits), ...limits.keys(), ...customHeadings])];
  const newHeading = heading.trim();
  return <Modal title={slug ? `Edit ${archetype?.label}` : 'Add CV archetype'} wide onClose={busy ? undefined : close}>
    <form className="stack" onSubmit={event => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      const field = (name: string) => String(data.get(name) ?? '').trim();
      const key = slug ?? field('slug');
      if (!slug && Object.hasOwn(archetypes, key)) { setSlugError('An archetype with this slug already exists.'); return; }
      const label = field('label');
      if (!label) return;
      const keywords = field('keywords').split(/[,\s]+/).filter(Boolean);
      const pinned_fact_ids = field('pins').split(/[,\n]/).map(id => id.trim()).filter(Boolean);
      const section_limits = Object.fromEntries(headings.flatMap(heading => {
        const limit = field(`limit.${heading}`);
        return limit === '' ? [] : [[heading, Number(limit)]];
      }));
      // PUT replaces the profile section, so keep every archetype that wasn't edited.
      void run(() => api.updateArchetypes({ ...archetypes, [key]: { label, keywords, section_limits, pinned_fact_ids } }), updated => {
        saved(updated);
        close();
      }, 'CV archetype saved.');
    }}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Slug" hint={slug ? 'The slug is used in saved drafts and fit recommendations.' : 'Up to 40 lowercase letters, digits, hyphens or underscores.'}>
          <input className="input font-mono" name="slug" required readOnly={!!slug} defaultValue={slug} maxLength={40}
            pattern="[a-z0-9][a-z0-9_\-]{0,39}" onChange={() => setSlugError('')} />
        </Field>
        <Field label="Label"><input className="input" name="label" required pattern=".*\S.*" defaultValue={archetype?.label} /></Field>
      </div>
      {slugError && <Notice kind="error">{slugError}</Notice>}
      <Field label="Keywords" hint="Separate keywords with commas or spaces.">
        <textarea className="input" name="keywords" rows={2} defaultValue={archetype?.keywords.join(', ')} />
      </Field>
      <fieldset className="grid gap-2">
        <legend className="section-title">Section limits</legend>
        <p className="text-xs text-slate-600">Maximum bullets per section. Leave blank for the built-in limit, or set to zero to omit the section.</p>
        <div className="grid gap-3 sm:grid-cols-3">
          {headings.map(heading => <Field key={heading} label={heading}>
            <input className="input" name={`limit.${heading}`} type="number" min={0} step={1} defaultValue={limits.get(heading)} />
          </Field>)}
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Custom section heading"><input className="input" value={heading} onChange={event => setHeading(event.target.value)} /></Field>
          <button type="button" className="btn" disabled={busy || !newHeading || headings.includes(newHeading)}
            onClick={() => { setCustomHeadings(items => [...items, newHeading]); setHeading(''); }}><Plus size={15} /> Add section limit</button>
        </div>
      </fieldset>
      <Field label="Pinned fact IDs" hint="Enter existing CV fact IDs, one per line or comma-separated. Pins take priority over keyword and archetype matches.">
        <textarea className="input font-mono" name="pins" rows={3} defaultValue={archetype?.pinned_fact_ids.join('\n')} />
      </Field>
      <button className="btn-primary self-start" disabled={busy}>Save archetype</button>
    </form>
  </Modal>;
}
