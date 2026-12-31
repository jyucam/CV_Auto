import type {
  Answer, AnswerInput, Application, ApplicationDetails, ArchetypeAssistResult, ArchetypePromptInput, Archetypes,
  ATSAccount, AutofixResult, BulkResult, ByLink, ConfirmResult, Counts,
  CLBlock, CLPatch, CLReview, CoverLetterDocument, CoverLetterVersion, CP1, CP1Preview, CP2, CVEdit, CVReview, CVVersion,
  DeadlineResult, FitRow, Health, ImportResult, JobSource, JsonObject, MasterNotes,
  MuseInput, NewRole, NewSource, Patch, PatchDecision, PII, ProfileFact, ProfileFactInput, ReportResult, ResumeAuthResult,
  RoleDetail, RoleQuery, RoleRow, RoleSummary, ScrapeRun, Settings, SourcePatch, Stage, StartResult, StatusResult, Tracking, Variant,
} from './types';

const TOKEN_KEY = 'cvauto.token';
export const TOKEN_COMMAND = '(Get-Content "$env:LOCALAPPDATA\\CV_Auto\\cvauto\\token" -Raw).Trim()';

export function storeToken(token: string | null) {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
}

export function takeTokenFragment(): string | null | undefined {
  const fragment = new URLSearchParams(window.location.hash.slice(1));
  if (!fragment.has('token')) return undefined;
  const token = fragment.get('token')?.trim() || null;
  window.history.replaceState(null, '', window.location.pathname + window.location.search);
  return token;
}

export function bootToken(): string | null {
  const token = takeTokenFragment();
  if (token === undefined) return sessionStorage.getItem(TOKEN_KEY);
  storeToken(token);
  return token;
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string) {
    super(message);
  }
}

export function errorText(error: unknown): string {
  if (error instanceof ApiError && error.code) return `${error.message} (${error.code})`;
  return error instanceof Error ? error.message : String(error);
}

interface ErrorBody {
  detail?: string | { loc: (string | number)[]; msg: string }[];
  code?: string;
  error?: { message: string; code: string };
}

export function createApi(token: string, onUnauthorized: (error: ApiError) => void) {
  async function send(path: string, options: { method?: string; body?: unknown; signal?: AbortSignal } = {}) {
    const { method = 'GET', body, signal } = options;
    const response = await fetch('/api' + path, {
      method, signal, cache: 'no-store',
      headers: { Authorization: `Bearer ${token}`, ...(body !== undefined && { 'Content-Type': 'application/json' }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!response.ok) {
      const data: ErrorBody | null = await response.json().catch(() => null);
      const detail = Array.isArray(data?.detail)
        ? data.detail.map(({ loc, msg }) => `${loc.slice(1).join('.') || loc[0]}: ${msg}`).join('; ')
        : data?.detail;
      const error = new ApiError(detail || data?.error?.message || `Request failed: HTTP ${response.status}.`,
        response.status, data?.code || data?.error?.code);
      if (response.status === 401 && (path === '/health' || data?.error?.code === 'invalid_api_key')) onUnauthorized(error);
      throw error;
    }
    return response;
  }

  const read = <T>(path: string, signal?: AbortSignal): Promise<T> => send(path, { signal }).then(r => r.json());
  async function write<T>(method: string, path: string, body?: unknown): Promise<T> {
    const response = await send(path, { method, body });
    return response.json();
  }
  const remove = (path: string) => send(path, { method: 'DELETE' }).then(() => undefined);
  const role = (id: string) => `/roles/${encodeURIComponent(id)}`;
  const source = (id: number) => `/sources/${id}`;
  const application = (id: number) => `/applications/${id}`;
  const fact = (id: string) => `/profile/facts/${encodeURIComponent(id)}`;
  async function pdf(path: string, versionId?: number, signal?: AbortSignal) {
    const suffix = versionId === undefined ? '' : `?version_id=${versionId}`;
    const response = await send(path + suffix, { signal });
    return URL.createObjectURL(await response.blob());
  }

  return {
    health: (signal?: AbortSignal) => read<Health>('/health', signal),
    roles: (query: RoleQuery, signal?: AbortSignal) => {
      const params = new URLSearchParams();
      for (const [key, value] of Object.entries(query)) if (value) params.set(key, value);
      return read<RoleSummary[]>('/roles?' + params, signal);
    },
    role: (id: string, signal?: AbortSignal) => read<RoleDetail>(role(id), signal),
    addRole: (body: NewRole) => write<RoleDetail>('POST', '/roles', body),
    addByLink: (body: ByLink) => write<RoleDetail>('POST', '/roles/add-by-link', body),
    runL1Fit: (roleId: string) => write<FitRow<'l1'>>('POST', role(roleId) + '/fit/l1'),
    runL2Fit: (roleId: string) => write<FitRow<'l2'>>('POST', role(roleId) + '/fit/l2'),
    rescoreAllL1: () => write<FitRow<'l1'>[]>('POST', '/fit/l1-all'),
    sources: (signal?: AbortSignal) => read<JobSource[]>('/sources', signal),
    addSource: (body: NewSource) => write<JobSource>('POST', '/sources', body),
    updateSource: (id: number, body: SourcePatch) => write<JobSource>('PATCH', source(id), body),
    deleteSource: (id: number) => remove(source(id)),
    runSource: (id: number) => write<ScrapeRun>('POST', source(id) + '/run'),
    runAllSources: () => write<ScrapeRun[]>('POST', '/sources/run-all'),
    checkDeadlines: (role_ids: string[]) => write<DeadlineResult[]>('POST', '/roles/check-deadlines', { role_ids }),
    bulkApprove: (role_ids: string[], variant: Variant) => write<BulkResult>('POST', '/roles/bulk-approve', { role_ids, variant }),
    shortlist: (id: string) => write<RoleRow>('POST', role(id) + '/shortlist'),
    archive: (id: string, reason: string) => write<RoleRow>('POST', role(id) + '/archive', { reason }),
    restore: (id: string) => write<RoleRow>('POST', role(id) + '/restore'),
    draft: (id: string, variant: Variant) => write<CVVersion>('POST', role(id) + '/cv/draft', { variant }),
    editCV: (id: string, body: CVEdit) => write<CVVersion>('PUT', role(id) + '/cv/edit', body),
    fetchPdfBlob: (roleId: string, versionId?: number, signal?: AbortSignal) => pdf(role(roleId) + '/cv/pdf', versionId, signal),
    requestReview: (roleId: string, strict: boolean) => write<CVReview & { patches: Patch[] }>('POST', role(roleId) + '/reviews', { strict }),
    promptEditCV: (roleId: string, instruction: string, strict: boolean) =>
      write<CVReview & { patches: Patch[] }>('POST', role(roleId) + '/cv/prompt-edit', { instruction, strict }),
    decidePatch: (id: number, decision: PatchDecision, final_text?: string) =>
      write<Patch>('POST', `/patches/${id}/decision`, { decision, final_text }),
    applyStaged: (id: string) => write<CVVersion>('POST', role(id) + '/cv/apply-staged'),
    autofixCV: (roleId: string) => write<AutofixResult>('POST', role(roleId) + '/cv/autofix'),
    revertCV: (roleId: string) => write<CVVersion>('POST', role(roleId) + '/cv/revert'),
    answerQuestion: (roleId: string, question_id: string, answer: string, pii: PII) =>
      write<{ fact: ProfileFact; patches: Patch[] }>('POST', role(roleId) + '/info-answers', { question_id, answer, pii }),
    draftCoverLetter: (id: string, variant: Variant | null, useLlm: boolean, strict: boolean) =>
      write<CoverLetterVersion>('POST', role(id) + '/cl/draft', { variant, use_llm: useLlm, strict }),
    editCoverLetter: (id: string, doc: CoverLetterDocument, variant: Variant | null, parentId: number) =>
      write<CoverLetterVersion>('PUT', role(id) + '/cl/edit', { doc_json: doc, variant, parent_id: parentId }),
    revertCoverLetter: (id: string) => write<CoverLetterVersion>('POST', role(id) + '/cl/revert'),
    fetchCoverLetterPdfBlob: (id: string, versionId?: number, signal?: AbortSignal) => pdf(role(id) + '/cl/pdf', versionId, signal),
    requestCLReview: (id: string, strict: boolean) => write<CLReview & { patches: CLPatch[] }>('POST', role(id) + '/cl/reviews', { strict }),
    promptEditCL: (id: string, instruction: string, strict: boolean) =>
      write<CLReview & { patches: CLPatch[] }>('POST', role(id) + '/cl/prompt-edit', { instruction, strict }),
    decideCLPatch: (id: number, decision: PatchDecision, finalText?: string) =>
      write<CLPatch>('POST', `/cl-patches/${id}/decision`, { decision, final_text: finalText }),
    applyStagedCL: (id: string) => write<CoverLetterVersion>('POST', role(id) + '/cl/apply-staged'),
    cp1Preview: (id: string, coverLetterId?: number, signal?: AbortSignal) =>
      read<CP1Preview>(role(id) + '/cp1-preview' + (coverLetterId === undefined ? '' : `?cover_letter_id=${coverLetterId}`), signal),
    accounts: (signal?: AbortSignal) => read<ATSAccount[]>('/accounts', signal),
    approveCP1: (id: string, body: CP1) => write<Application>('POST', role(id) + '/approve-cp1', body),
    startPacket: (id: number) => write<StartResult>('POST', application(id) + '/muse/start-packet'),
    resumeAuth: (id: number) => write<ResumeAuthResult>('POST', application(id) + '/muse/resume-auth'),
    importReport: (id: number, body: MuseInput) => write<ReportResult>('POST', application(id) + '/muse/import-report', body),
    approveCP2: (id: number, body: CP2) => write<Application>('POST', application(id) + '/approve-cp2', body),
    reviseCV: (id: number) => write<Application>('POST', application(id) + '/revise-cv'),
    confirmPacket: (id: number) => write<ConfirmResult>('POST', application(id) + '/muse/confirm-packet'),
    importReceipt: (id: number, body: MuseInput) => write<Application>('POST', application(id) + '/muse/import-receipt', body),
    outcomeUnknown: (id: number) => write<RoleRow>('POST', application(id) + '/muse/outcome-unknown'),
    statusPacket: (id: number) => write<StatusResult>('POST', application(id) + '/muse/status-packet'),
    track: (id: number, body: Tracking) => write<Application & { stage: Stage }>('PATCH', application(id) + '/tracking', body),
    archetypes: (signal?: AbortSignal) => read<Archetypes>('/profile/archetypes', signal),
    updateArchetypes: (body: Archetypes) => write<Archetypes>('PUT', '/profile/archetypes', body),
    promptArchetype: (body: ArchetypePromptInput) => write<ArchetypeAssistResult>('POST', '/profile/archetypes/prompt', body),
    clBlocks: (signal?: AbortSignal) => read<CLBlock[]>('/profile/cl-blocks', signal),
    updateCLBlocks: (blocks: CLBlock[]) => write<CLBlock[]>('PUT', '/profile/cl-blocks', blocks),
    masterNotes: (signal?: AbortSignal) => read<MasterNotes>('/profile/master-notes', signal),
    saveMasterNotes: (body: MasterNotes) => write<MasterNotes>('PUT', '/profile/master-notes', body),
    applicationDetails: (signal?: AbortSignal) => read<ApplicationDetails>('/profile/application-details', signal),
    saveApplicationDetails: (body: ApplicationDetails) => write<ApplicationDetails>('PUT', '/profile/application-details', body),
    facts: (signal?: AbortSignal) => read<ProfileFact[]>('/profile/facts', signal),
    fact: (id: string, signal?: AbortSignal) => read<ProfileFact>(fact(id), signal),
    addFact: (body: ProfileFactInput) => write<ProfileFact>('POST', '/profile/facts', body),
    updateFact: (id: string, body: ProfileFactInput) => write<ProfileFact>('PUT', fact(id), body),
    deleteFact: (id: string) => remove(fact(id)),
    answers: (signal?: AbortSignal) => read<Answer[]>('/answers', signal),
    answer: (id: number, signal?: AbortSignal) => read<Answer>(`/answers/${id}`, signal),
    addAnswer: (body: AnswerInput) => write<Answer>('POST', '/answers', body),
    updateAnswer: (id: number, body: AnswerInput) => write<Answer>('PUT', `/answers/${id}`, body),
    deleteAnswer: (id: number) => remove(`/answers/${id}`),
    settings: (signal?: AbortSignal) => read<Settings>('/settings', signal),
    updateSettings: (body: Partial<Settings>) => write<Settings>('PUT', '/settings', body),
    importIrq: (body: JsonObject) => write<ImportResult>('POST', '/import/irq', body),
    seedDemo: () => write<Counts & { seeded: boolean }>('POST', '/seed-demo'),
  };
}

export type Api = ReturnType<typeof createApi>;
