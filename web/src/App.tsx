import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { BriefcaseBusiness, LockKeyhole, Plus, RefreshCw, Settings2, UnlockKeyhole, X } from 'lucide-react';
import { createApi, errorText, storeToken, takeTokenFragment, TOKEN_COMMAND, type Api } from './api';
import { WorkspaceProvider, useLoad, useWorkspace } from './workspace';
import { Badge, Field, Modal, Notice } from './components/ui';
import { AddJob } from './components/AddJob';
import type { AutofixRun } from './components/AutofixSummary';
import { SettingsModal } from './components/Settings';
import { ChooseJobs } from './tabs/ChooseJobs';
import { ReviewCV } from './tabs/ReviewCV';
import { ReviewApplication } from './tabs/ReviewApplication';
import { Archive, Submitted } from './tabs/Submitted';
import { Profile } from './tabs/Profile';
import type { ConfirmPacket, Tab } from './types';

const tabs: { id: Tab; label: string; description: string }[] = [
  { id: 'choose_jobs', label: 'Choose jobs', description: 'Find the roles worth a tailored application.' },
  { id: 'review_cv', label: 'Review CV', description: 'Review evidence, fit and the exact one-page PDF.' },
  { id: 'review_application', label: 'Review application', description: 'Hand off to Muse and approve the verified form before submission.' },
  { id: 'submitted', label: 'Submitted', description: 'Track confirmed applications, assessments and follow-ups.' },
  { id: 'archive', label: 'Archive', description: 'Review archived roles and restore them to their prior stage.' },
  { id: 'profile', label: 'Profile', description: 'Master CV profile, tailoring guardrails, application details and reusable answers.' },
];
const loadHealth = (api: Api, signal: AbortSignal) => api.health(signal);

export function App({ initialToken }: { initialToken: string | null }) {
  const [token, setToken] = useState(initialToken);
  const [authError, setAuthError] = useState('');
  const session = useRef(initialToken);
  const changeToken = useCallback((next: string | null, error = '') => {
    session.current = next;
    storeToken(next);
    setToken(next);
    setAuthError(error);
  }, []);
  useEffect(() => {
    function unlockFromLink() {
      const next = takeTokenFragment();
      if (next !== undefined) changeToken(next);
    }
    window.addEventListener('hashchange', unlockFromLink);
    return () => window.removeEventListener('hashchange', unlockFromLink);
  }, [changeToken]);
  const api = useMemo(() => token ? createApi(token, error => {
    if (session.current === token) changeToken(null, errorText(error));
  }) : null, [token, changeToken]);
  return api ? <WorkspaceProvider api={api}><Dashboard lock={() => changeToken(null)} /></WorkspaceProvider>
    : <Unlock error={authError} unlock={changeToken} />;
}

function Unlock({ error, unlock }: { error: string; unlock: (token: string) => void }) {
  const [paste, setPaste] = useState('');
  return <div className="min-h-dvh bg-slate-100">
    <Modal title="Unlock Local Workspace" note="CV_Auto stays on your computer. Paste the bearer token from your launcher or local token file.">
      {error && <Notice kind="error">{error}</Notice>}
      <div className="grid gap-2 rounded-lg bg-slate-100 p-3">
        <span className="eyebrow">PowerShell · read token</span><code className="mono select-all">{TOKEN_COMMAND}</code>
      </div>
      <form className="stack" onSubmit={event => { event.preventDefault(); if (paste.trim()) unlock(paste.trim()); }}>
        <Field label="Local token"><input className="input font-mono" type="password" autoComplete="off" autoFocus value={paste} required
          onChange={event => setPaste(event.target.value)} /></Field>
        <button className="btn-primary self-start" disabled={!paste.trim()}><UnlockKeyhole size={16} /> Unlock workspace</button>
      </form>
    </Modal>
  </div>;
}

function Dashboard({ lock }: { lock: () => void }) {
  const { refresh, feedback, dismiss } = useWorkspace();
  const [view, setView] = useState<{ tab: Tab; roleId?: string }>({ tab: 'choose_jobs' });
  const [modal, setModal] = useState<'job' | 'settings'>();
  const [tick, setTick] = useState(0);
  const [confirms, setConfirms] = useState<ReadonlyMap<number, ConfirmPacket>>(new Map());
  const [autofixes, setAutofixes] = useState<ReadonlyMap<string, AutofixRun>>(new Map());
  const { data: health, error } = useLoad(loadHealth, tick);
  const { tab, roleId } = view;
  const current = tabs.find(item => item.id === tab)!;
  useEffect(() => {
    const timer = window.setInterval(() => setTick(n => n + 1), 12000);
    return () => window.clearInterval(timer);
  }, []);
  const go = (tab: Tab, roleId?: string) => setView({ tab, roleId });
  const show = (next: 'job' | 'settings') => { dismiss(); setModal(next); };
  const port = import.meta.env.DEV ? '8800' : window.location.port || '80';
  const reviewStatus = health?.review.status;

  return <>
    <header className="border-b border-slate-200 bg-white">
      <div className="mx-auto max-w-[106rem] px-4 sm:px-6 lg:px-8">
        <div className="flex flex-wrap items-center justify-between gap-3 py-4">
          <div className="actions gap-3">
            <div className="grid size-10 place-items-center rounded-xl bg-slate-900 text-white"><BriefcaseBusiness size={20} /></div>
            <div><div className="text-xl font-bold tracking-tight">CV_Auto</div><div className="eyebrow">Local application desk</div></div>
          </div>
          <div className="actions">
            <button className="btn-primary" disabled={!health} onClick={() => show('job')}><Plus size={15} /> Add Job by Link</button>
            <button className="btn" disabled={!health} onClick={() => show('settings')}><Settings2 size={15} /> Settings & Import</button>
            <button className="btn" onClick={refresh}><RefreshCw size={15} /> Refresh Data</button>
            <button className="btn" onClick={lock}><LockKeyhole size={15} /> Lock</button>
          </div>
        </div>
        <div className="actions pb-4" aria-label="Service health">
          <Badge tone={error ? 'red' : health ? 'emerald' : 'slate'}><span className="text-[0.6rem]">●</span> API :{port}{error ? ' · offline' : ''}</Badge>
          {health && <><Badge tone={reviewStatus === 'ready' || reviewStatus === 'READY' ? 'emerald' : 'slate'}>Review: {health.review.provider} ({reviewStatus})</Badge>
            <Badge tone={health.muse.status === 'setup_required' ? 'amber' : 'slate'}>Muse: {health.muse.mode}{health.muse.status === 'setup_required' && ' (setup required)'}</Badge>
            <span className="text-xs font-medium text-slate-600">{health.needs_user} need attention</span></>}
        </div>
        <nav className="flex gap-1 overflow-x-auto" aria-label="Workspace stages">
          {tabs.map(item => {
            const active = item.id === tab;
            const count = item.id === 'profile' ? undefined : health?.tab_counts[item.id];
            const attention = item.id === 'profile' ? 0 : health?.needs_user_counts[item.id] ?? 0;
            return <button type="button" key={item.id} aria-current={active ? 'page' : undefined} onClick={() => { dismiss(); go(item.id); }}
              className={`mb-px inline-flex shrink-0 items-center gap-2 whitespace-nowrap border-b-2 px-3 py-3 text-sm font-semibold ${active ? 'border-slate-900 text-slate-900' : 'border-transparent text-slate-600 hover:border-slate-300'}`}>
              {item.label}{count !== undefined && <Badge>{count}</Badge>}{attention > 0 && <Badge tone="amber"><span aria-label={`${attention} need attention`}>{attention}</span></Badge>}
            </button>;
          })}
        </nav>
      </div>
    </header>
    <main className="stack mx-auto max-w-[106rem] px-4 py-5 sm:px-6 lg:px-8">
      <div><h1 className="text-2xl font-bold tracking-tight">{current.label}</h1><p className="mt-1 text-sm text-slate-600">{current.description}</p></div>
      {error && <Notice kind="error">API health check failed: {error} Use Refresh Data to retry.</Notice>}
      {feedback && <Notice kind={feedback.error ? 'error' : 'success'}>
        <div role={feedback.error ? undefined : 'status'} className="flex items-center justify-between gap-2">{feedback.text}
          <button type="button" aria-label="Dismiss message" className="btn-icon" onClick={dismiss}><X size={16} /></button></div>
      </Notice>}
      {!health ? !error && <p role="status" className="text-sm text-slate-600">Checking local access…</p> : <>
        {tab === 'choose_jobs' && <ChooseJobs openCV={id => go('review_cv', id)} />}
        {tab === 'review_cv' && <ReviewCV preferred={roleId} openApplication={id => go('review_application', id)} autofixes={autofixes}
          rememberAutofix={(id, result) => setAutofixes(previous => new Map(previous).set(id, result))} />}
        {tab === 'review_application' && <ReviewApplication preferred={roleId} muse={health.muse} openCV={id => go('review_cv', id)} openSubmitted={id => go('submitted', id)}
          confirms={confirms} remember={(id, packet) => setConfirms(previous => new Map(previous).set(id, packet))} />}
        {tab === 'submitted' && <Submitted preferred={roleId} />}
        {tab === 'archive' && <Archive />}
        {tab === 'profile' && <Profile review={health.review} />}
      </>}
    </main>
    {modal === 'job' && <AddJob close={() => setModal(undefined)} added={() => { setModal(undefined); go('choose_jobs'); }} />}
    {modal === 'settings' && <SettingsModal close={() => setModal(undefined)} />}
  </>;
}
