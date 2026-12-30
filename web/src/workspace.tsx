import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { errorText, type Api } from './api';
import type { DocumentType } from './types';

interface Feedback { text: string; error?: boolean }
interface Workspace {
  api: Api;
  revision: number;
  refresh: () => void;
  tell: (text: string, error?: boolean) => void;
  feedback: Feedback | null;
  dismiss: () => void;
}
const Context = createContext<Workspace | null>(null);

export function WorkspaceProvider({ api, children }: { api: Api; children: ReactNode }) {
  const [revision, setRevision] = useState(0);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const refresh = useCallback(() => setRevision(n => n + 1), []);
  const tell = (text: string, error?: boolean) => setFeedback({ text, error });
  return <Context.Provider value={{ api, revision, refresh, tell, feedback, dismiss: () => setFeedback(null) }}>{children}</Context.Provider>;
}

export function useWorkspaceFeedback() {
  return useContext(Context)?.feedback;
}

export function useWorkspace() {
  const context = useContext(Context);
  if (!context) throw new Error('WorkspaceProvider is missing.');
  return context;
}

export function useLoad<T>(load: (api: Api, signal: AbortSignal) => Promise<T>, tick = 0, initial?: T) {
  const { api, revision } = useWorkspace();
  const [data, setData] = useState<T | undefined>(initial);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    load(api, controller.signal).then(value => {
      if (!controller.signal.aborted) { setData(value); setError(''); }
    }).catch((cause: unknown) => {
      if (!controller.signal.aborted) setError(errorText(cause));
    });
    return () => controller.abort();
  }, [api, load, revision, tick]);
  return { data, error, setData };
}

export function useAction() {
  const { refresh, tell, dismiss } = useWorkspace();
  const active = useRef(false);
  const [busy, setBusy] = useState(false);
  async function run<T>(action: () => Promise<T>, success?: (result: T) => void, message?: string, reload = true) {
    if (active.current) return;
    active.current = true;
    setBusy(true);
    dismiss();
    try {
      const result = await action();
      success?.(result);
      if (message) tell(message);
    } catch (cause) {
      tell(errorText(cause), true);
    } finally {
      if (reload) refresh();
      active.current = false;
      setBusy(false);
    }
  }
  return { busy, run };
}

export function usePdf(roleId: string, versionId?: number, kind: DocumentType = 'cv') {
  const { api } = useWorkspace();
  const [pdf, setPdf] = useState<{ key: string; url?: string; error?: string }>();
  const key = `${kind}:${roleId}:${versionId}`;
  useEffect(() => {
    setPdf(undefined);
    if (versionId === undefined) return;
    const controller = new AbortController();
    let objectUrl: string | undefined;
    const fetchPdf = kind === 'cover_letter' ? api.fetchCoverLetterPdfBlob : api.fetchPdfBlob;
    fetchPdf(roleId, versionId, controller.signal).then(url => {
      if (controller.signal.aborted) URL.revokeObjectURL(url);
      else {
        objectUrl = url;
        setPdf({ key, url });
      }
    }).catch((cause: unknown) => {
      if (!controller.signal.aborted) setPdf({ key, error: errorText(cause) });
    });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [api, key, kind, roleId, versionId]);
  return pdf?.key === key ? pdf : undefined;
}
