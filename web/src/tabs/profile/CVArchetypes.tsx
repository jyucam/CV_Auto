import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Plus } from 'lucide-react';
import { errorText } from '../../api';
import type { Archetype, ArchetypeAssistResult, ArchetypePromptInput, Archetypes, Health, Variant } from '../../types';
import { useAction, useLoad, useWorkspace } from '../../workspace';
import { loadArchetypes } from '../../components/ArchetypeSelect';
import { StrictRedaction } from '../../components/ReviewTools';
import { Badge, Field, LoadState, Notice, listLines } from '../../components/ui';

const strategyFields = [
  ['positioning', 'Positioning summary'], ['target_direction', 'Target direction'],
  ['tailoring_angles', 'Tailoring angles'], ['guardrails', 'Guardrails'],
] as const;
const quickPrompts = [
  ['Draft positioning', 'Draft a positioning summary and target direction for this role family using my strongest relevant evidence.'],
  ['Sharpen tailoring angles', 'Suggest specific evidence and outcomes to lead with, and how to frame them without overstating my role.'],
  ['Keywords & guardrails', 'Suggest evidence-backed keywords and guardrails for claims to avoid or qualify.'],
] as const;
const slugPattern = '[a-z0-9][a-z0-9_\\-]{0,39}';
const validSlug = new RegExp(`^${slugPattern}$`);
const editorId = 'archetype-workspace';
type ReviewHealth = Health['review'];
type SuggestionField = (typeof strategyFields)[number][0] | 'keywords';

export function CVArchetypes({ review }: { review: ReviewHealth }) {
  const { api, dismiss } = useWorkspace();
  const { data, error, setData } = useLoad(loadArchetypes);
  const { busy, run } = useAction();
  const [editing, setEditing] = useState<{ slug?: Variant }>();
  const open = (slug?: Variant) => { dismiss(); setEditing({ slug }); };
  const close = () => setEditing(undefined);
  const adding = !!editing && !editing.slug;
  return <section className="stack">
    <header className="card actions justify-between">
      <div><h2 className="section-title">CV Archetypes</h2>
        <p className="mt-1 text-sm text-slate-600">Define your positioning for each role family and refine it with Copilot.</p></div>
      <button className={adding ? 'btn-primary' : 'btn'} disabled={busy || !data} aria-expanded={adding}
        aria-controls={adding ? editorId : undefined} onClick={() => adding ? close() : open()}><Plus size={16} /> Add archetype</button>
    </header>
    {!data ? <LoadState error={error} /> : <>
      {error && <Notice kind="error">{error}</Notice>}
      {editing && <ArchetypeEditor key={editing.slug ?? ''} archetypes={data} slug={editing.slug} review={review} close={close} busy={busy}
        save={(slug, current) => void run(() => api.updateArchetypes({ ...data, [slug]: current }), updated => {
          setData(updated);
          close();
        }, 'CV archetype saved.')} />}
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {Object.entries(data).map(([slug, archetype]) => {
          const active = editing?.slug === slug;
          const extraKeywords = archetype.keywords.length - 6;
          return <article key={slug} className={`card flex flex-col gap-2 ${active ? 'ring-2 ring-sky-400' : ''}`}>
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0"><h3 className="section-title break-words">{archetype.label}</h3><Badge>{slug}</Badge></div>
              <button className={active ? 'btn-primary' : 'btn'} aria-label={`Edit ${archetype.label}`} aria-expanded={active}
                aria-controls={active ? editorId : undefined} disabled={busy} onClick={() => active ? close() : open(slug)}>Edit</button>
            </div>
            {archetype.positioning ? <p className="line-clamp-3 whitespace-pre-line break-words text-sm text-slate-700">{archetype.positioning}</p>
              : <p className="text-sm text-slate-500">No positioning strategy yet</p>}
            {archetype.target_direction && <p className="line-clamp-2 break-words text-xs text-slate-600"><strong>Target:</strong> {archetype.target_direction}</p>}
            {!!archetype.keywords.length && <div className="actions mt-auto pt-1">
              {archetype.keywords.slice(0, 6).map((keyword, index) => <Badge key={index}><span className="break-all">{keyword}</span></Badge>)}
              {extraKeywords > 0 && <Badge>+{extraKeywords}</Badge>}
            </div>}
          </article>;
        })}
      </div>
    </>}
  </section>;
}

function ArchetypeEditor({ archetypes, slug, review, busy, close, save }: {
  archetypes: Archetypes; slug?: Variant; review: ReviewHealth; busy: boolean; close: () => void;
  save: (slug: Variant, current: Archetype) => void;
}) {
  const archetype = slug ? archetypes[slug] : undefined;
  const [key, setKey] = useState(slug ?? '');
  const [label, setLabel] = useState(archetype?.label ?? '');
  const [strategy, setStrategy] = useState({ positioning: archetype?.positioning ?? '', target_direction: archetype?.target_direction ?? '',
    tailoring_angles: archetype?.tailoring_angles ?? '', guardrails: archetype?.guardrails ?? '', keywords: archetype?.keywords.join('\n') ?? '' });
  const [pins, setPins] = useState(archetype?.pinned_fact_ids.join('\n') ?? '');
  const [limits, setLimits] = useState(() => Object.fromEntries(
    [...new Set([...Object.keys(archetypes.general.section_limits), ...Object.keys(archetype?.section_limits ?? {})])]
      .map(heading => [heading, archetype && Object.hasOwn(archetype.section_limits, heading) ? String(archetype.section_limits[heading]) : '']),
  ));
  const [heading, setHeading] = useState('');
  const workspace = useRef<HTMLDivElement>(null);
  const firstField = useRef<HTMLInputElement>(null);
  useEffect(() => {
    workspace.current?.scrollIntoView({ block: 'start' });
    firstField.current?.focus({ preventScroll: true });
  }, []);

  const duplicate = !slug && Object.hasOwn(archetypes, key);
  const hasIdentity = validSlug.test(key) && !duplicate && !!label.trim();
  const newHeading = heading.trim();
  const addHeading = () => {
    if (!newHeading || Object.hasOwn(limits, newHeading)) return;
    setLimits(current => ({ ...current, [newHeading]: '' }));
    setHeading('');
  };
  const limitEntries = Object.entries(limits).filter(([, value]) => value !== '');
  const limitsValid = limitEntries.every(([, value]) => Number.isSafeInteger(Number(value)) && Number(value) >= 0);
  const current: Archetype = {
    label: label.trim(), positioning: strategy.positioning.trim(), target_direction: strategy.target_direction.trim(),
    tailoring_angles: strategy.tailoring_angles.trim(), guardrails: strategy.guardrails.trim(), keywords: listLines(strategy.keywords),
    section_limits: Object.fromEntries(limitEntries.map(([heading, value]) => [heading, Number(value)])),
    pinned_fact_ids: listLines(pins.replaceAll(',', '\n')),
  };

  return <div id={editorId} ref={workspace} className="grid scroll-mt-4 items-start gap-4 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
    <form className="card stack" onSubmit={event => { event.preventDefault(); if (hasIdentity && limitsValid) save(key, current); }}>
      <h3 className="section-title">{slug ? `Positioning strategy · ${archetype?.label}` : 'New archetype · Positioning strategy'}</h3>
      <fieldset disabled={busy} className="stack">
        <div className="grid items-start gap-3 sm:grid-cols-2">
          <Field label="Slug" hint={slug ? 'Used in saved drafts and fit recommendations.' : 'Up to 40 lowercase letters, digits, hyphens or underscores.'}>
            <input ref={slug ? undefined : firstField} className="input font-mono" required readOnly={!!slug} value={key} maxLength={40}
              pattern={slugPattern} aria-invalid={duplicate} onChange={event => setKey(event.target.value)} />
          </Field>
          <Field label="Label"><input ref={slug ? firstField : undefined} className="input" required pattern=".*\S.*" value={label}
            onChange={event => setLabel(event.target.value)} /></Field>
        </div>
        {duplicate && <Notice kind="error">An archetype with this slug already exists.</Notice>}
        {strategyFields.map(([field, label]) => <Field key={field} label={label}>
          <textarea className="input" rows={3} value={strategy[field]} onChange={event => setStrategy(draft => ({ ...draft, [field]: event.target.value }))} />
        </Field>)}
        <Field label="Keywords" hint="One keyword or phrase per line.">
          <textarea className="input" rows={3} value={strategy.keywords} onChange={event => setStrategy(draft => ({ ...draft, keywords: event.target.value }))} />
        </Field>
        <details className="rounded-lg border border-slate-200 bg-slate-50 p-3">
          <summary className="text-sm font-semibold text-slate-700">Advanced draft settings (section limits &amp; pinned facts)</summary>
          <div className="mt-3 stack">
            <div className="grid gap-2">
              <h4 className="eyebrow">Section limits</h4>
              <p className="text-xs text-slate-600">Maximum bullets per section. Leave blank for the built-in limit, or set to zero to omit the section.</p>
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{Object.entries(limits).map(([heading, value]) => <Field key={heading} label={heading}>
                <input className="input" type="number" min={0} step={1} value={value}
                  onChange={event => setLimits(current => ({ ...current, [heading]: event.target.value }))} />
              </Field>)}</div>
            </div>
            <div className="flex flex-wrap items-end gap-2">
              <Field label="Custom section heading"><input className="input" value={heading} onChange={event => setHeading(event.target.value)}
                onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); addHeading(); } }} /></Field>
              <button type="button" className="btn" disabled={!newHeading || Object.hasOwn(limits, newHeading)} onClick={addHeading}>
                <Plus size={15} /> Add section limit
              </button>
            </div>
            <Field label="Pinned fact IDs" hint="One existing fact ID per line or comma-separated. Pins rank ahead of keyword matches.">
              <textarea className="input font-mono" rows={3} value={pins} onChange={event => setPins(event.target.value)} />
            </Field>
          </div>
        </details>
        <div className="actions">
          <button className="btn-primary" disabled={!hasIdentity || !limitsValid || busy}>Save archetype</button>
          <button className="btn" type="button" onClick={close}>Cancel</button>
        </div>
      </fieldset>
    </form>
    <ArchetypeCopilot review={review} blocked={busy} draft={{ slug: key, label: current.label, current }}
      missing={hasIdentity ? (limitsValid ? '' : 'Use non-negative whole numbers for section limits.') : 'Enter a valid, unique slug and a label to ask Copilot.'}
      apply={suggestions => setStrategy(previous => ({ ...previous, ...suggestions }))} />
  </div>;
}

function ArchetypeCopilot({ review, blocked, draft, missing, apply }: {
  review: ReviewHealth; blocked: boolean; draft: Omit<ArchetypePromptInput, 'instruction' | 'strict'>; missing: string;
  apply: (suggestions: Partial<Record<SuggestionField, string>>) => void;
}) {
  const { api, dismiss } = useWorkspace();
  const [prompt, setPrompt] = useState('');
  const [strict, setStrict] = useState(false);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState('');
  const [reply, setReply] = useState<{ result: ArchetypeAssistResult; askedFor: string }>();
  const requestSeq = useRef(0);
  const fingerprint = JSON.stringify(draft);
  const { result, askedFor } = reply ?? {};
  useLayoutEffect(() => {
    setReply(undefined);
    setError('');
    setAsking(false);
    return () => { requestSeq.current++; };
  }, [draft.slug]);
  const instruction = prompt.trim();
  const ready = review.status.toLowerCase() === 'ready';
  const fields = [...strategyFields, ['keywords', 'Keywords'] as const];
  const suggestions = result ? fields.flatMap(([key, label]) => {
    const value = result.suggested[key];
    return value === null ? [] : [{ key, label, text: Array.isArray(value) ? value.join('\n') : value }];
  }) : [];

  async function ask() {
    if (blocked || asking || missing || !instruction || instruction.length > 1000) return;
    const seq = ++requestSeq.current;
    dismiss();
    setAsking(true);
    setError('');
    setReply(undefined);
    try {
      const result = await api.promptArchetype({ ...draft, instruction, strict });
      if (seq === requestSeq.current) setReply({ result, askedFor: fingerprint });
    } catch (cause) {
      if (seq === requestSeq.current) setError(errorText(cause));
    } finally {
      if (seq === requestSeq.current) setAsking(false);
    }
  }

  return <section className="card stack" aria-label="Prompt Copilot">
    <div className="actions justify-between">
      <h3 className="section-title">Prompt Copilot</h3><Badge tone={ready && review.provider !== 'mock' ? 'emerald' : 'slate'}>{review.provider}</Badge>
    </div>
    {review.provider === 'mock' ? <p className="text-sm text-amber-900">Mock mode returns sample suggestions without contacting Copilot.</p>
      : !ready && <p className="text-sm text-amber-900">Review provider status: {review.status}. Check your connection or Settings if a request fails.</p>}
    <form className="grid gap-3" onSubmit={event => { event.preventDefault(); void ask(); }}>
      <div className="actions">{quickPrompts.map(([label, text]) => <button key={label} type="button" className="btn"
        disabled={asking || blocked} onClick={() => setPrompt(text)}>{label}</button>)}</div>
      <Field label="Prompt" hint="Use 1–1,000 characters. Omit personal details; the request includes your current draft and relevant profile evidence.">
        <textarea className="input" rows={4} required minLength={1} maxLength={1000} value={prompt} disabled={asking || blocked}
          onChange={event => setPrompt(event.target.value)} />
      </Field>
      <div className="actions justify-between">
        <StrictRedaction checked={strict} change={setStrict} disabled={asking || blocked} />
        <button className="btn" disabled={asking || blocked || !!missing || !instruction}>{asking ? 'Asking…' : 'Ask Copilot'}</button>
      </div>
      {missing && <p className="text-xs text-slate-600">{missing}</p>}
    </form>
    {asking && <p role="status" className="text-sm text-slate-600">Waiting for {review.provider}…</p>}
    {error && <Notice kind="error">{error}</Notice>}
    {result && <div className="stack border-t border-slate-200 pt-3" aria-label="Copilot response">
      {askedFor !== fingerprint && <p className="text-xs text-slate-600">Draft changed since this reply — review before applying.</p>}
      <div className="grid gap-1">
        <h4 className="eyebrow">Advice</h4><p className="whitespace-pre-wrap break-words text-sm text-slate-700">{result.advice}</p>
      </div>
      {!!result.questions.length && <div className="grid gap-1">
        <h4 className="eyebrow">Questions</h4>
        <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700">{result.questions.map((question, index) => <li className="break-words" key={index}>{question}</li>)}</ul>
      </div>}
      {!!suggestions.length && <div className="grid gap-2">
        <div className="actions justify-between">
          <h4 className="eyebrow">Suggested changes</h4>
          <button type="button" className="btn" disabled={blocked}
            onClick={() => apply(Object.fromEntries(suggestions.map(({ key, text }) => [key, text])))}>Apply all</button>
        </div>
        <p className="text-xs text-slate-600">Applied suggestions update the form only. Click Save archetype to keep them.</p>
        {suggestions.map(({ key, label, text }) => <div key={key} className="grid gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
          <div className="actions justify-between">
            <h5 className="text-sm font-semibold">{label}</h5>
            <button type="button" className="btn" aria-label={`Apply ${label.toLowerCase()}`} disabled={blocked}
              onClick={() => apply({ [key]: text })}>Apply</button>
          </div>
          {text ? <p className="whitespace-pre-wrap break-words text-sm text-slate-700">{text}</p>
            : <p className="text-sm text-slate-500">Clear this field</p>}
        </div>)}
      </div>}
    </div>}
  </section>;
}
