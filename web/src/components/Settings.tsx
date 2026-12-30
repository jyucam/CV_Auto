import { useState } from 'react';
import type { Api } from '../api';
import type { MuseMode, ReviewProvider, Settings } from '../types';
import { useAction, useLoad, useWorkspace } from '../workspace';
import { Field, LoadState, Modal, Notice, parseObject } from './ui';

const presets: Record<ReviewProvider, { url: string; model: string }> = {
  mock: { url: '', model: 'cvauto-review-mock' },
  'copilot-web': { url: 'http://127.0.0.1:8802/v1', model: 'copilot-consumer-web' },
  openai: { url: 'https://api.openai.com/v1', model: 'gpt-4.1-mini' },
  'azure-openai': { url: '', model: '' },
  ollama: { url: 'http://127.0.0.1:11434/v1', model: 'llama3.1' },
};
const loadSettings = (api: Api, signal: AbortSignal) => api.settings(signal);

export function SettingsModal({ close }: { close: () => void }) {
  const { api, tell } = useWorkspace();
  const { data, error } = useLoad(loadSettings);
  const { busy, run } = useAction();
  const [raw, setRaw] = useState('');
  return <Modal title="Settings & Import" onClose={busy ? undefined : close} wide>
    {data ? <SettingsForm initial={data} busy={busy} save={(settings, onSaved) => void run(() => api.updateSettings(settings), onSaved, 'Settings saved.')} />
      : <LoadState error={error} />}
    <form className="stack border-t border-slate-200 pt-4" onSubmit={event => {
      event.preventDefault();
      void run(async () => api.importIrq(parseObject(raw, 'IRQ export')), result => {
        setRaw('');
        tell(`Imported ${result.roles} roles, ${result.applications} applications and ${result.cv_versions} CV versions.`);
        close();
      });
    }}>
      <div><h3 className="section-title">Import internship-review-queue JSON</h3><p className="text-sm text-slate-600">Import an export file or paste the JSON. Existing records are not overwritten.</p></div>
      <Field label="Choose JSON export"><input className="input" type="file" accept=".json,application/json" disabled={busy} onChange={event => {
        const file = event.target.files?.[0];
        if (file) void run(() => file.text(), setRaw, undefined, false);
      }} /></Field>
      <Field label="Export JSON"><textarea className="input font-mono" rows={4} value={raw} onChange={event => setRaw(event.target.value)} placeholder={'{"roles": [], "applications": []}'} /></Field>
      <button className="btn self-start" disabled={busy || !raw.trim()}>Import JSON</button>
    </form>
    <div className="stack border-t border-slate-200 pt-4">
      <div><h3 className="section-title">Demo workspace</h3><p className="text-sm text-slate-600">Add fictional data to an empty database. For a separate database, launch with <code>-Demo</code>.</p></div>
      <button className="btn self-start" disabled={busy} onClick={() => void run(api.seedDemo, result => {
        tell(result.seeded ? 'Demo data seeded.' : 'Demo data was already seeded.');
        close();
      })}>Seed Demo Data</button>
    </div>
  </Modal>;
}

function SettingsForm({ initial, busy, save }: { initial: Settings; busy: boolean; save: (settings: Settings, onSaved: (settings: Settings) => void) => void }) {
  const [settings, setSettings] = useState(initial);
  const provider = settings['review.provider'];
  return <form className="stack" onSubmit={event => {
    event.preventDefault();
    save({ ...settings,
      'fit.l2_auto_threshold': String(Number(settings['fit.l2_auto_threshold'])),
      'fit.l2_daily_cap': String(Number(settings['fit.l2_daily_cap'])),
    }, setSettings);
  }}>
    <div className="grid gap-3 sm:grid-cols-2">
      <Field label="Review provider"><select className="input" value={provider} onChange={event => {
        const next = event.target.value as ReviewProvider;
        setSettings({ ...settings, 'review.provider': next, 'review.base_url': presets[next].url, 'review.model': presets[next].model });
      }}>{Object.keys(presets).map(option => <option key={option}>{option}</option>)}</select></Field>
      <Field label="Muse mode"><select className="input" value={settings['muse.mode']} onChange={event => setSettings({ ...settings, 'muse.mode': event.target.value as MuseMode })}>
        <option value="manual">manual</option><option value="auto">auto</option>
      </select></Field>
      <Field label="Review base URL"><input className="input" type="url" value={settings['review.base_url']} placeholder={provider === 'azure-openai' ? 'https://RESOURCE.openai.azure.com/openai/v1' : presets[provider].url}
        required={provider === 'azure-openai'} onChange={event => setSettings({ ...settings, 'review.base_url': event.target.value })} /></Field>
      <Field label="Review model"><input className="input" value={settings['review.model']} placeholder={provider === 'azure-openai' ? 'Deployment name' : presets[provider].model}
        required={provider === 'azure-openai'} onChange={event => setSettings({ ...settings, 'review.model': event.target.value })} /></Field>
    </div>
    {(provider === 'openai' || provider === 'azure-openai') && <Notice>Set <code>{provider === 'openai' ? 'OPENAI_API_KEY' : 'AZURE_OPENAI_API_KEY'}</code> in the server environment before starting CV_Auto. Do not paste secrets here.</Notice>}
    {settings['muse.mode'] === 'auto' && <Notice kind="warning">Auto mode sends packets through a dedicated Muse browser. Complete PROXY_SETUP_README.md first. You still decide every Sentinel request and send CONFIRM separately after CP2.</Notice>}
    <fieldset className="stack border-t border-slate-200 pt-4">
      <legend className="section-title pr-2">Job fit analysis</legend>
      <label className="actions text-sm font-medium text-slate-700">
        <input type="checkbox" checked={settings['fit.l2_auto_enabled'] === 'true'} onChange={event =>
          setSettings({ ...settings, 'fit.l2_auto_enabled': event.target.checked ? 'true' : 'false' })} /> Auto-trigger L2 Fit
      </label>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="L1 Auto-Trigger Threshold" hint="Minimum L1 score (0–100) with no hard blockers. Default: 75.">
          <input className="input" type="number" min="0" max="100" step="1" required value={settings['fit.l2_auto_threshold']}
            onChange={event => setSettings({ ...settings, 'fit.l2_auto_threshold': event.target.value })} />
        </Field>
        <Field label="Daily L2 Cap" hint="Manual and automatic analyses per UTC day (0–150). Default: 25. Set 0 to disable L2.">
          <input className="input" type="number" min="0" max="150" step="1" required value={settings['fit.l2_daily_cap']}
            onChange={event => setSettings({ ...settings, 'fit.l2_daily_cap': event.target.value })} />
        </Field>
      </div>
    </fieldset>
    <button className="btn-primary self-start" disabled={busy}>Save settings</button>
  </form>;
}
