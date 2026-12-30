import { useState } from 'react';
import { Plus } from 'lucide-react';
import type { Api } from '../../api';
import type { Archetypes, CLBlock, ProfileFact } from '../../types';
import { useAction, useLoad, useWorkspace } from '../../workspace';
import { loadArchetypes } from '../../components/ArchetypeSelect';
import { Badge, Empty, Field, LoadState, Modal, Notice } from '../../components/ui';

const loadBlocks = (api: Api, signal: AbortSignal) => api.clBlocks(signal);
const loadFacts = (api: Api, signal: AbortSignal) => api.facts(signal);
const roles: CLBlock['role'][] = ['opener', 'body', 'closer'];

export function CoverLetterBlocks() {
  const { api, dismiss } = useWorkspace();
  const { data: blocks, error, setData } = useLoad(loadBlocks);
  const { data: archetypes, error: archetypeError } = useLoad(loadArchetypes);
  const { data: facts, error: factsError } = useLoad(loadFacts);
  const { busy, run } = useAction();
  const [editing, setEditing] = useState<{ block?: CLBlock }>();
  const [deleting, setDeleting] = useState<CLBlock>();
  const open = (block?: CLBlock) => { dismiss(); setEditing({ block }); };
  const loadError = error || archetypeError || factsError;
  return <section className="stack">
    <header className="card actions justify-between">
      <div><h2 className="section-title">Cover Letter Blocks</h2><p className="mt-1 text-sm text-slate-600">Save reusable paragraphs for an archetype and link them to supporting profile facts.</p></div>
      <button className="btn" disabled={busy || !blocks || !archetypes || !facts} onClick={() => open()}><Plus size={16} /> Add block</button>
    </header>
    {!blocks || !archetypes || !facts ? <LoadState error={loadError} /> : <>
      {loadError && <Notice kind="error">{loadError}</Notice>}
      {!blocks.length && <Empty>No cover letter blocks. Drafts use profile evidence and default opening and closing paragraphs until you add blocks.</Empty>}
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{blocks.map(block => <article key={block.id} className="card grid content-start gap-2">
        <div className="actions"><Badge>{block.role}</Badge><Badge tone="blue">{archetypes[block.variant]?.label ?? block.variant}</Badge></div>
        <p className="line-clamp-4 whitespace-pre-wrap break-words text-sm text-slate-700">{block.text}</p>
        <p className="mono text-slate-600">{block.fact_ids.length ? `Facts: ${block.fact_ids.join(', ')}` : 'No linked facts'}</p>
        <div className="actions">
          <button className="btn" disabled={busy} onClick={() => open(block)}>Edit</button>
          <button className="btn" disabled={busy} onClick={() => { dismiss(); setDeleting(block); }}>Delete</button>
        </div>
      </article>)}</div>
      {editing && <BlockEditor block={editing.block} archetypes={archetypes} facts={facts} busy={busy} close={() => setEditing(undefined)} save={block => {
        const updated = editing.block ? blocks.map(item => item.id === block.id ? block : item) : [...blocks, block];
        void run(() => api.updateCLBlocks(updated), saved => { setData(saved); setEditing(undefined); }, 'Cover letter block saved.');
      }} />}
      {deleting && <Modal title="Delete this cover letter block?" onClose={busy ? undefined : () => setDeleting(undefined)}>
        <p className="break-words text-sm">{deleting.text}</p>
        <button className="btn-danger self-start" disabled={busy} onClick={() => void run(
          () => api.updateCLBlocks(blocks.filter(block => block.id !== deleting.id)), saved => { setData(saved); setDeleting(undefined); },
          'Cover letter block deleted.')}>Delete block</button>
      </Modal>}
    </>}
  </section>;
}

function BlockEditor({ block, archetypes, facts, busy, close, save }: {
  block?: CLBlock; archetypes: Archetypes; facts: ProfileFact[]; busy: boolean; close: () => void; save: (block: CLBlock) => void;
}) {
  const [text, setText] = useState(block?.text ?? '');
  const eligible = facts.filter(fact => fact.pii !== 'direct' && fact.kind !== 'contact' && fact.kind !== 'eligibility');
  return <Modal title={block ? 'Edit cover letter block' : 'Add cover letter block'} wide onClose={busy ? undefined : close}>
    <form className="stack" onSubmit={event => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      if (!text.trim()) return;
      save({ id: block?.id ?? `cl.${crypto.randomUUID()}`, role: fields.get('role') as CLBlock['role'],
        variant: String(fields.get('variant')), text: text.trim(), fact_ids: fields.getAll('fact_ids').map(String) });
    }}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Block type"><select name="role" className="input" defaultValue={block?.role ?? 'body'}>
          {roles.map(role => <option key={role} value={role}>{role}</option>)}
        </select></Field>
        <Field label="Archetype"><select name="variant" className="input" defaultValue={block?.variant ?? 'general'}>
          {block && !Object.hasOwn(archetypes, block.variant) && <option value={block.variant}>{block.variant}</option>}
          {Object.entries(archetypes).map(([slug, archetype]) => <option key={slug} value={slug}>{archetype.label}</option>)}
        </select></Field>
      </div>
      <Field label="Paragraph text"><textarea className="input" required rows={4} value={text} onChange={event => setText(event.target.value)} /></Field>
      <fieldset className="grid gap-1">
        <legend className="text-sm font-semibold">Supporting facts</legend>
        {eligible.length ? <div className="max-h-48 overflow-auto rounded-lg border border-slate-200 p-2">
          {eligible.map(fact => <label key={fact.id} className="flex items-start gap-2 rounded px-1 py-1 text-sm hover:bg-slate-50">
            <input type="checkbox" className="mt-0.5" name="fact_ids" value={fact.id} defaultChecked={block?.fact_ids.includes(fact.id)} />
            <span className="min-w-0 break-words"><strong className="font-mono text-xs">{fact.id}</strong> · {fact.text}</span>
          </label>)}
        </div> : <p className="text-xs text-slate-600">No eligible profile facts. Contact, eligibility and directly identifying facts can’t be linked.</p>}
      </fieldset>
      <button className="btn-primary self-start" disabled={busy || !text.trim()}>Save block</button>
    </form>
  </Modal>;
}
