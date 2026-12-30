import { useState, type FormEvent } from 'react';
import type { Api } from '../api';
import type { FeedField, JobSource, NewSource, Region, ScrapeRun, SourceConfig, SourceKind } from '../types';
import { useAction, useLoad, useWorkspace } from '../workspace';
import { regions } from './roles';
import { Badge, Empty, Field, listLines, LoadState, Modal, Notice } from './ui';

const kinds: Record<SourceKind, string> = {
  greenhouse: 'Greenhouse', lever: 'Lever', ashby: 'Ashby', smartrecruiters: 'SmartRecruiters', workable: 'Workable',
  hn_hiring: 'HN Hiring', rss: 'RSS / Atom', json_feed: 'JSON Feed',
};
const feedFields: FeedField[] = ['title', 'company', 'location', 'url', 'description', 'deadline_at'];
const loadSources = (api: Api, signal: AbortSignal) => api.sources(signal);

function runStats(run: ScrapeRun) {
  return `${run.fetched_count} fetched · +${run.added_count} added · ${run.updated_count} updated · ${run.skipped_count} skipped`;
}

export function SourcesDrawer({ close }: { close: () => void }) {
  const { api, tell, dismiss } = useWorkspace();
  const { data, error } = useLoad(loadSources);
  const { busy, run } = useAction();
  const [editing, setEditing] = useState<JobSource | 'new'>();
  const [removing, setRemoving] = useState<number>();

  function save({ kind, ...values }: NewSource) {
    void run(() => editing && editing !== 'new' ? api.updateSource(editing.id, values) : api.addSource({ kind, ...values }),
      () => setEditing(undefined), 'Source saved.');
  }

  return <Modal title="Job sources" note="Sync public listings into Choose jobs without using an LLM." drawer
    onClose={busy ? undefined : close}>
    <div className="actions">
      <button className="btn-primary" disabled={busy || !!editing} onClick={() => { dismiss(); setEditing('new'); }}>Add source</button>
      <button className="btn" disabled={busy || !data?.some(source => source.enabled)} onClick={() => void run(api.runAllSources, results => {
        const added = results.reduce((total, result) => total + result.added_count, 0);
        const failed = results.filter(result => result.status === 'error').length;
        tell(`Synced ${results.length - failed} of ${results.length} sources. ${added} added.${failed ? ' See source errors below.' : ''}`, failed > 0);
      })}>Sync all</button>
      {busy && <span className="text-sm text-slate-600" role="status">Working…</span>}
    </div>
    {editing && <SourceForm key={editing === 'new' ? 'new' : editing.id} source={editing === 'new' ? undefined : editing}
      busy={busy} cancel={() => setEditing(undefined)} save={save} />}
    {!data ? <LoadState error={error} /> : <>
      {error && <Notice kind="error">{error}</Notice>}
      {!data.length && <Empty>No sources yet. Add a public job board or feed to get started.</Empty>}
      {data.map(source => <article key={source.id} className="card stack">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h3 className="break-words font-semibold">{source.name}</h3>
            <p className="break-words text-sm text-slate-600">{kinds[source.kind]}{source.config_json.slug && ` · ${source.config_json.slug}`}</p>
          </div>
          <Badge tone={source.enabled ? 'emerald' : 'slate'}>{source.enabled ? 'Enabled' : 'Paused'}</Badge>
        </div>
        {source.latest_run ? <div className="text-sm">
          <p className="text-slate-600">Last run: {new Date(source.latest_run.finished_at).toLocaleString()}</p>
          <p className="font-medium">{runStats(source.latest_run)}</p>
          {source.latest_run.error_code && <p className="break-words text-red-800">{source.latest_run.error_detail} ({source.latest_run.error_code})</p>}
        </div> : <p className="text-sm text-slate-600">Not run yet</p>}
        <div className="actions">
          <button className="btn" aria-label={`Run ${source.name}`} disabled={busy} onClick={() => void run(() => api.runSource(source.id), result =>
            tell(result.status === 'ok' ? `${source.name}: ${runStats(result)}.` : `${source.name}: ${result.error_detail}`, result.status === 'error')
          )}>Run</button>
          <button className="btn" disabled={busy} onClick={() => { dismiss(); setEditing(source); }}>Edit</button>
          <button className="btn" disabled={busy} onClick={() => void run(() => api.updateSource(source.id, { enabled: !source.enabled }))}>
            {source.enabled ? 'Pause' : 'Enable'}
          </button>
          <button className="btn" disabled={busy} onClick={() => setRemoving(source.id)}>Delete</button>
        </div>
        {removing === source.id && <div className="actions text-sm">
          <span>Delete this source? Its jobs will be kept.</span>
          <button className="btn-danger" disabled={busy} onClick={() => void run(() => api.deleteSource(source.id), () => {
            setRemoving(undefined);
            if (editing && editing !== 'new' && editing.id === source.id) setEditing(undefined);
          }, 'Source deleted.')}>Confirm delete</button>
          <button className="btn" disabled={busy} onClick={() => setRemoving(undefined)}>Cancel</button>
        </div>}
      </article>)}
    </>}
  </Modal>;
}

function SourceForm({ source, busy, save, cancel }: { source?: JobSource; busy: boolean; save: (value: NewSource) => void; cancel: () => void }) {
  const [kind, setKind] = useState<SourceKind>(source?.kind ?? 'greenhouse');
  const config = source?.config_json;
  const isFeed = kind === 'rss' || kind === 'json_feed';

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const text = (name: string) => String(fields.get(name) ?? '').trim();
    const config_json: SourceConfig = {
      include_keywords: listLines(text('include_keywords')), exclude_keywords: listLines(text('exclude_keywords')),
      locations: listLines(text('locations')), max_items: Number(text('max_items')),
    };
    if (isFeed) config_json.url = text('url');
    else if (kind === 'hn_hiring') {
      if (text('story_id')) config_json.story_id = Number(text('story_id'));
    } else config_json.slug = text('slug');
    if (kind === 'json_feed') {
      if (text('items_path')) config_json.items_path = text('items_path');
      config_json.fields = Object.fromEntries(feedFields.map(field => [field, text(`map_${field}`)]).filter(([, value]) => value));
    }
    save({ kind, name: text('name'), config_json, region_hint: (text('region_hint') || null) as Region | null,
      enabled: fields.has('enabled'), poll_interval_mins: Number(text('poll_interval_mins')) });
  }

  return <form className="card stack" onSubmit={submit}>
    <h3 className="font-semibold">{source ? `Edit ${source.name}` : 'New source'}</h3>
    <fieldset className="stack" disabled={busy}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Type"><select className="input" value={kind} disabled={!!source}
          onChange={event => setKind(event.target.value as SourceKind)}>
          {Object.entries(kinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></Field>
        <Field label="Name"><input className="input" name="name" defaultValue={source?.name} maxLength={120} required /></Field>
      </div>
      {isFeed ? <Field label="Public HTTPS feed URL"><input className="input" name="url" type="url" defaultValue={config?.url} required /></Field>
        : kind === 'hn_hiring'
          ? <Field label="HN story ID (optional)" hint="Leave blank to use the latest Who is hiring? thread.">
            <input className="input" name="story_id" type="number" min="1" defaultValue={config?.story_id} />
          </Field>
          : <Field label="Board slug" hint="Use the company identifier in the public board URL.">
            <input className="input" name="slug" defaultValue={config?.slug} maxLength={100} required />
          </Field>}
      {kind === 'json_feed' && <details className="stack">
        <summary className="cursor-pointer text-sm font-medium">Custom JSON mapping (optional)</summary>
        <Field label="Items path" hint="Use dot-separated keys, for example results.jobs. Leave blank to detect a standard feed.">
          <input className="input" name="items_path" defaultValue={config?.items_path} />
        </Field>
        <div className="grid gap-3 sm:grid-cols-2">
          {feedFields.map(field => <Field key={field} label={`${field.replace('_', ' ')} path`}>
            <input className="input" name={`map_${field}`} defaultValue={config?.fields?.[field]} />
          </Field>)}
        </div>
      </details>}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Include keywords" hint="One per line. Any match is enough.">
          <textarea className="input" rows={2} name="include_keywords" defaultValue={config?.include_keywords?.join('\n')} />
        </Field>
        <Field label="Exclude keywords" hint="One per line. Any match skips the listing.">
          <textarea className="input" rows={2} name="exclude_keywords" defaultValue={config?.exclude_keywords?.join('\n')} />
        </Field>
        <Field label="Location filters" hint="One per line; matches the listing’s location.">
          <textarea className="input" rows={2} name="locations" defaultValue={config?.locations?.join('\n')} />
        </Field>
        <Field label="Fallback region"><select className="input" name="region_hint" defaultValue={source?.region_hint ?? ''}>
          <option value="">Infer from location</option>{regions.map(region => <option key={region}>{region}</option>)}
        </select></Field>
        <Field label="Sync interval (minutes)">
          <input className="input" type="number" name="poll_interval_mins" min="1" max="43200" defaultValue={source?.poll_interval_mins ?? 60} required />
        </Field>
        <Field label="Max listings per run">
          <input className="input" type="number" name="max_items" min="1" max="200" defaultValue={config?.max_items ?? 100} required />
        </Field>
      </div>
      <label className="actions text-sm"><input name="enabled" type="checkbox" defaultChecked={source?.enabled !== 0} /> Enable scheduled sync</label>
      <div className="actions"><button className="btn-primary">Save source</button><button className="btn" type="button" onClick={cancel}>Cancel</button></div>
    </fieldset>
  </form>;
}
