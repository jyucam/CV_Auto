import { useEffect, useState } from 'react';
import { ClipboardCopy, ShieldAlert, ShieldCheck } from 'lucide-react';
import type { Application, BlockerCode, ConfirmPacket, FormReport, Health, ReportField, RoleDetail, StatusPacket, StatusReport } from '../types';
import { useAction, usePdf, useWorkspace } from '../workspace';
import { documentLabels } from '../components/DocumentPreview';
import { RoleRail, RoleTitle, useRoleDetail, useRoles } from '../components/roles';
import { Badge, DownloadPdf, Empty, Field, LoadState, Notice, StageBadge } from '../components/ui';

const AUTH_BLOCKERS = new Set<BlockerCode>(['account_signup_required', 'account_login_required',
  'email_verification_required', 'mfa_required', 'captcha_required']);

export function ReviewApplication({ preferred, muse, openCV, openSubmitted, confirms, remember }: {
  preferred?: string; muse: Health['muse']; openCV: (id: string) => void; openSubmitted: (id: string) => void;
  confirms: ReadonlyMap<number, ConfirmPacket>; remember: (id: number, packet: ConfirmPacket) => void;
}) {
  const [selected, select] = useState(preferred);
  const { data, error } = useRoles('review_application');
  const active = data?.find(role => role.id === selected) ?? data?.[0];
  return <section className="grid min-w-0 gap-4 xl:grid-cols-[17.5rem_minmax(0,1fr)]">
    <RoleRail rows={data} error={error} selected={active?.id} select={select} label="Application review queue" renderMeta={role =>
      role.cv?.pdf_sha256 && <Badge><span className="font-mono">SHA {role.cv.pdf_sha256.slice(0, 10)}…</span></Badge>} />
    {active ? <AppDetail key={active.id} id={active.id} muse={muse} openCV={openCV} openSubmitted={openSubmitted} confirms={confirms} remember={remember} />
      : <Empty>Select an application or approve an exact CV at CP1 to get started.</Empty>}
  </section>;
}

function AppDetail({ id, muse, openCV, openSubmitted, confirms, remember }: {
  id: string; muse: Health['muse']; openCV: (id: string) => void; openSubmitted: (id: string) => void;
  confirms: ReadonlyMap<number, ConfirmPacket>; remember: (id: number, packet: ConfirmPacket) => void;
}) {
  const [tick, setTick] = useState(0);
  const auto = muse.mode === 'auto';
  useEffect(() => {
    if (!auto) return;
    const timer = window.setInterval(() => setTick(n => n + 1), 1500);
    return () => window.clearInterval(timer);
  }, [auto]);
  const { data: role, error } = useRoleDetail(id, tick);
  if (!role) return <LoadState error={error} />;
  const app = role.application;
  return <div className="stack">
    {error && <Notice kind="error">{error}</Notice>}
    <header className="card flex flex-wrap items-center justify-between gap-3">
      <RoleTitle role={role} /><div className="actions"><StageBadge stage={role.stage} />{app && <Badge>Attempt {app.attempt}</Badge>}</div>
    </header>
    {app ? <ApplicationFlow key={app.id} app={app} role={role} muse={muse} confirm={confirms.get(app.id)} remember={packet => remember(app.id, packet)}
      openCV={() => openCV(role.id)} openSubmitted={() => openSubmitted(role.id)} /> : <Notice kind="warning">No application attempt was stored for this role. Imported queue metadata is not a verified Muse application.</Notice>}
  </div>;
}

function ApplicationFlow({ app, role, muse, confirm, remember, openCV, openSubmitted }: {
  app: Application; role: RoleDetail; muse: Health['muse']; confirm?: ConfirmPacket;
  remember: (packet: ConfirmPacket) => void; openCV: () => void; openSubmitted: () => void;
}) {
  const { api, tell } = useWorkspace();
  const action = useAction();
  const { run } = action;
  const [status, setStatus] = useState<StatusPacket>();
  const [statusReport, setStatusReport] = useState<StatusReport>();
  const auto = muse.mode === 'auto';
  const setupRequired = muse.status === 'setup_required';
  const job = role.muse_job;
  const inFlight = job?.transport === 'auto' && ['queued', 'running', 'awaiting_sentinel'].includes(job.status);
  const busy = action.busy || inFlight;
  const cv = role.cv?.id === app.cv_version_id ? role.cv : null;
  const pdf = usePdf(role.id, cv && !cv.pdf_path ? undefined : app.cv_version_id);
  const startPacket = app.packet_json;
  const approvedCV = app.documents_json?.find(doc => doc.doc_type === 'cv');
  const approvedLetter = app.documents_json?.find(doc => doc.doc_type === 'cover_letter');
  const letterPdf = usePdf(role.id, approvedLetter?.version_id, 'cover_letter');
  const filename = approvedCV?.filename ?? startPacket?.cv.filename ?? cv?.filename ?? null;
  const sha = approvedCV?.sha256 ?? startPacket?.cv.sha256 ?? cv?.pdf_sha256;
  const documents = app.documents_json?.length ? app.documents_json : [{ doc_type: 'cv' as const, filename, sha256: sha }];
  const { stage } = role;
  const restart = stage === 'APPLY_BLOCKED' || (stage === 'APPLYING' && app.outbound_fields_json === null && job?.kind !== 'RESUME_AUTH');
  const canStart = stage === 'READY_TO_APPLY' || restart;
  const issued = !!confirm || role.confirm_issued;
  const canImportReport = !!startPacket && (stage === 'APPLYING' || stage === 'APPLY_BLOCKED' || stage === 'PRESUBMIT_REVIEW' || (stage === 'SUBMITTING' && !issued));
  const report = app.report_json;
  const reportSha = app.report_sha;
  const canApprove = stage === 'PRESUBMIT_REVIEW' && role.documents_upload_verified;
  const authBlocked = stage === 'APPLY_BLOCKED' && report?.blocker_codes?.some(code => AUTH_BLOCKERS.has(code));
  const atsUrl = startPacket?.role.ats_url;
  const resumePacket = role.resume_packet;

  return <>
    {setupRequired && <Notice kind="warning">Muse automation needs a verified selector pack. See PROXY_SETUP_README.md or switch to Manual in Settings &amp; Import.</Notice>}
    {job?.status === 'awaiting_sentinel' ? <Notice kind="warning">
      <strong>Muse is waiting for your Sentinel decision.</strong> Review the requested action in the Muse browser and choose there.
      {job.kind === 'STATUS' && ' Deny any request to make changes. STATUS must be read-only.'}
    </Notice> : inFlight && <Notice>Muse is working in the browser. Wait for the reply before sending another packet.</Notice>}
    {authBlocked && <section className="card stack" aria-labelledby="human-auth-heading">
      <h2 id="human-auth-heading" className="section-title">Human Authentication Checkpoint</h2>
      <p className="text-sm text-slate-700">Complete sign-in or the challenge in the existing ATS session in Muse. Use Bitwarden if needed. Never paste credentials or codes into CV_Auto or Side Chat.</p>
      <dl className="grid gap-1 text-sm">
        <div><dt className="inline font-semibold">ATS domain: </dt><dd className="inline">{app.account_domain ?? 'Not recorded'}</dd></div>
        <div><dt className="inline font-semibold">Email alias: </dt><dd className="inline">{app.account_email ?? 'Not recorded'}</dd></div>
        <div><dt className="inline font-semibold">Bitwarden vault item: </dt><dd className="inline">{role.ats_account?.vault_item_hint ?? 'Not recorded'}</dd></div>
      </dl>
      <div className="actions">
        <button className="btn-primary" disabled={busy || setupRequired || !startPacket} onClick={() => void run(() => api.resumeAuth(app.id), result => {
          tell('packet' in result ? 'Muse report imported after resuming the existing Side Chat.' : 'Copy RESUME_AUTH.v1 into the original Side Chat.');
        })}>Resume Authentication</button>
        {atsUrl?.startsWith('https://') && <a className="btn" href={atsUrl} target="_blank" rel="noreferrer">Open ATS URL</a>}
      </div>
    </section>}
    <section className="card stack">
      <div><div className="eyebrow">Step 1 · Muse handoff</div><h2 className="section-title">Dispatch to Muse</h2>
        <p className="text-sm text-slate-600">{restart ? 'Restarting begins a fresh Side Chat and invalidates the current report and nonce.' :
          auto ? 'CV_Auto attaches the approved documents on START. Review any Sentinel request in the browser.' :
            'Use a dedicated Side Chat for START. Attach exactly the approved documents and stop before Submit.'}</p></div>
      <div className="actions">
        {canStart && <button className={restart ? 'btn' : 'btn-primary'} disabled={busy || setupRequired}
          onClick={() => void run(() => api.startPacket(app.id), result =>
            tell('packet' in result ? (result.stage === 'APPLY_BLOCKED' ? 'Muse report imported with blockers.' : 'Muse report imported. Review the CP2 audit.') : 'START_APPLICATION.v1 generated.'))}>
          {restart ? 'Restart Application' : auto ? 'Start in Muse Side Chat' : 'Generate Start Packet'}
        </button>}
        <DownloadPdf url={pdf?.url} filename={filename} label="Download Exact CV" />
        {approvedLetter && <DownloadPdf url={letterPdf?.url} filename={approvedLetter.filename} label="Download Exact Cover Letter" />}
      </div>
      {pdf?.error && <Notice kind="error">CV PDF: {pdf.error}</Notice>}
      {letterPdf?.error && <Notice kind="error">Cover letter PDF: {letterPdf.error}</Notice>}
      <div className="grid gap-2 sm:grid-cols-2">{documents.map(doc => <div key={doc.doc_type} className="grid gap-1 rounded-lg bg-slate-50 p-3 text-sm">
        <span className="break-all font-medium">{documentLabels[doc.doc_type]}: {doc.filename ?? 'PDF not recorded'}</span>
        <code className="mono">Approved SHA-256: {doc.sha256 ?? 'Not recorded'}</code>
      </div>)}</div>
      {resumePacket ? <>
        <Notice>Send this packet in the original Side Chat. Do not open a new chat or reattach documents.</Notice>
        <PacketBox name="RESUME_AUTH.v1" packet={resumePacket} copyLabel="Copy resume packet" canCopy />
      </> : startPacket?.account.auth_strategy && <PacketBox name="START_APPLICATION.v1" packet={startPacket} copyLabel="1-Click Copy Packet"
        canCopy={!auto && job?.kind === 'START_APPLICATION' && job.transport === 'manual' && stage === 'APPLYING'} />}
      {canImportReport && <PastePacket key={resumePacket?.nonce ?? startPacket?.nonce} name="FORM_REVIEW_REPORT.v1" button="Import Muse report" busy={busy}
        onPaste={(raw, done) => void run(() => api.importReport(app.id, { raw }), done, 'Form report imported. Review the CP2 audit.')} />}
    </section>
    {stage === 'APPLY_BLOCKED' && <Notice kind="warning">
      <strong>Application blocked.</strong> Resolve the blockers in Muse and import an updated report before CP2.
      {app.account_state && <div>ATS account: {app.account_state}</div>}
      {report?.blocker_codes?.map(code => <Badge key={code} tone="amber">{code.replaceAll('_', ' ')}</Badge>)}
      {report && report.blockers.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-4">{report.blockers.map((blocker, index) =>
        <li key={index}>{typeof blocker === 'string' ? blocker : JSON.stringify(blocker)}</li>)}</ul>}
    </Notice>}
    {report && reportSha && <section className="card stack">
      <div><div className="eyebrow">Step 2 · Human checkpoint</div><h2 className="section-title">Unified CP2 Pre-Submit Audit</h2></div>
      <Notice kind={role.documents_upload_verified ? 'success' : 'error'}>
        <div className="actions font-semibold">{role.documents_upload_verified ? <ShieldCheck size={18} /> : <ShieldAlert size={18} />}
          {role.documents_upload_verified ? 'Required PDF uploads verified — exact match' : 'Required PDF upload not verified — CP2 blocked'}</div>
      </Notice>
      <div className="grid gap-2 sm:grid-cols-2">{documents.map(doc => {
        const upload = report.document_uploads?.find(item => item.doc_type === doc.doc_type) ??
          (doc.doc_type === 'cv' ? report.cv_upload : undefined);
        const verified = !!doc.sha256 && upload?.uploaded_ok === true && upload.sha256 === doc.sha256;
        const status = verified ? 'Verified · SHA-256 match' : upload?.sha256 && doc.sha256 && upload.sha256 !== doc.sha256 ? 'SHA-256 mismatch' :
          !upload ? 'Upload not reported' : !upload.uploaded_ok ? 'Upload failed' : 'SHA-256 not available';
        return <article key={doc.doc_type} className="grid min-w-0 gap-1 rounded-lg bg-slate-50 p-3">
          <div className="actions justify-between"><h3 className="text-sm font-semibold">{documentLabels[doc.doc_type]}</h3>
            <Badge tone={verified ? 'emerald' : 'red'}>{status}</Badge></div>
          <p className="break-all text-sm">{doc.filename ?? 'PDF not recorded'}</p>
          <dl className="mono grid gap-1">
            <div><dt className="inline font-semibold">Approved SHA-256: </dt><dd className="inline">{doc.sha256 ?? 'not recorded'}</dd></div>
            <div><dt className="inline font-semibold">Muse SHA-256: </dt><dd className="inline">{upload?.sha256 ?? 'not reported'}</dd></div>
          </dl>
        </article>;
      })}</div>
      {report.final_page_summary && <p className="text-sm text-slate-700">{report.final_page_summary}</p>}
      <Audit key={reportSha} role={role} app={app} report={report} reportSha={reportSha} busy={busy} editable={canApprove}
        revise={stage === 'PRESUBMIT_REVIEW' ? () => void run(() => api.reviseCV(app.id), openCV, 'Returned to CV review on a new attempt.') : undefined}
        approve={corrections => void run(() => api.approveCP2(app.id, { report_sha: reportSha, corrections }), undefined,
          'CP2 approved. Nothing has been sent; use the separate CONFIRM action when ready.')} />
    </section>}
    {stage === 'PRESUBMIT_REVIEW' && !report && <Notice kind="warning">No current Muse report is available. Imported metadata does not authorize CP2.</Notice>}
    {(stage === 'SUBMITTING' || stage === 'OUTCOME_UNKNOWN') && <section className="card stack">
      <div><div className="eyebrow">Step 3 · Final handoff</div><h2 className="section-title">Submission & reconciliation</h2></div>
      <Notice kind="warning">Check the final form in Muse. You must approve any Sentinel card directly in Muse. Never send CONFIRM a second time.</Notice>
      {stage === 'SUBMITTING' && <>
        <div className="actions">
          <button className="btn-primary" disabled={busy || setupRequired || issued || !role.final_review_done || !role.documents_upload_verified} onClick={() => void run(
            () => api.confirmPacket(app.id), result => {
              if ('packet' in result) { tell('Submission receipt recorded.'); openSubmitted(); }
              else { remember(result); tell('CONFIRM_SUBMIT.v1 issued. Send it at most once.'); }
            })}>{auto ? 'Send CONFIRM_SUBMIT.v1 to Muse' : 'Generate CONFIRM_SUBMIT.v1'}</button>
          <button className="btn" disabled={busy || !issued} onClick={() => void run(() => api.outcomeUnknown(app.id), undefined, 'Outcome marked unknown. Use read-only STATUS; do not resend CONFIRM.')}>Mark Outcome Unknown</button>
        </div>
        {!auto && confirm ? <PacketBox name="CONFIRM_SUBMIT.v1" packet={confirm} copyLabel="Copy confirm packet" canCopy /> : issued && !inFlight &&
          <Notice>CONFIRM was already issued. If you cannot verify the outcome in Muse, mark it unknown and reconcile with STATUS.</Notice>}
      </>}
      {stage === 'OUTCOME_UNKNOWN' && <>
        <Notice kind="warning">The outcome is ambiguous. Do not retry submission; ask the same Side Chat to check its status without making changes.</Notice>
        <button className="btn self-start" disabled={busy || setupRequired} onClick={() => void run(() => {
          setStatusReport(undefined);
          return api.statusPacket(app.id);
        }, result => {
          if (!('packet' in result)) { setStatus(result); tell('Read-only STATUS.v1 generated.'); }
          else if (result.stage === 'SUBMITTED') { tell('Submission receipt reconciled.'); openSubmitted(); }
          else { setStatusReport(result.status_report); tell('Muse replied, but submission is still unverified.'); }
        })}>{auto ? 'Check Read-Only STATUS in Muse' : 'Generate Read-Only STATUS.v1 Packet'}</button>
        {!auto && status && <PacketBox name="STATUS.v1" packet={status} copyLabel="Copy status packet" canCopy />}
        {auto && statusReport && <Notice>{statusReport.ats_origin && <strong>{statusReport.ats_origin}: </strong>}{statusReport.summary}</Notice>}
      </>}
      {(issued || stage === 'OUTCOME_UNKNOWN') && <PastePacket name="SUBMISSION_RECEIPT.v1" button="Import submission receipt" busy={busy}
        onPaste={raw => void run(() => api.importReceipt(app.id, { raw }), openSubmitted, 'Submission receipt recorded.')} />}
    </section>}
  </>;
}

function PacketBox({ name, packet, copyLabel, canCopy }: { name: string; packet: object; copyLabel: string; canCopy: boolean }) {
  const { run, busy } = useAction();
  const text = JSON.stringify(packet, null, 2);
  return <div className="grid gap-2 rounded-lg border border-slate-200 p-3">
    <div className="actions justify-between"><code className="mono font-semibold">{name}</code>
      {canCopy && <button className="btn" disabled={busy} onClick={() => void run(() => navigator.clipboard.writeText(text), undefined, `${name} copied.`, false)}>
        <ClipboardCopy size={15} /> {copyLabel}
      </button>}</div>
    <details><summary className="text-sm text-slate-700">View packet JSON</summary>
      <pre className="mono mt-2 max-h-72 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-100 p-3">{text}</pre>
    </details>
  </div>;
}

function PastePacket({ name, button, busy, onPaste }: { name: string; button: string; busy: boolean; onPaste: (raw: string, done: () => void) => void }) {
  const [raw, setRaw] = useState('');
  return <form className="grid gap-2 border-t border-slate-200 pt-4" onSubmit={event => { event.preventDefault(); onPaste(raw.trim(), () => setRaw('')); }}>
    <Field label={`Paste ${name}`} hint="Paste the JSON object or Muse’s fenced cvauto-report block.">
      <textarea className="input font-mono" rows={4} required value={raw} onChange={event => setRaw(event.target.value)} />
    </Field>
    <button className="btn justify-self-start" disabled={busy || !raw.trim()}>{button}</button>
  </form>;
}

function Audit({ role, app, report, reportSha, busy, editable, revise, approve }: {
  role: RoleDetail; app: Application; report: FormReport; reportSha: string; busy: boolean; editable: boolean;
  revise?: () => void; approve: (corrections: { target_id: string; value: string }[]) => void;
}) {
  const { api } = useWorkspace();
  const save = useAction();
  const [values, setValues] = useState(() => new Map((app.corrections_json ?? []).map(item => [item.target_id, item.value])));
  const [saved, setSaved] = useState<ReadonlyMap<string, string>>(new Map());
  const change = (id: string, text: string) => setValues(current => new Map(current).set(id, text));
  const valueFor = (id: string) => values.get(id) ?? '';
  const remaining = report.new_questions.filter(question => question.required && !valueFor(question.id).trim()).length;
  const attention = (field: ReportField) => field.overwrote_autofill || field.sensitive || field.confidence === 'low';
  const priority = report.fields.filter(attention);
  const standard = report.fields.filter(field => !attention(field));

  function renderField(field: ReportField, index: number) {
    const id = field.id || field.label;
    return <tr key={`${id}:${index}`} className="border-t border-slate-200 align-top">
      <th scope="row" className="p-2 text-left font-medium">{field.label}
        <div className="actions mt-1 text-xs font-normal">
          {field.overwrote_autofill && <Badge tone="amber">Replaced autofill</Badge>}
          {field.sensitive && <Badge tone="red">Sensitive</Badge>}
          {field.confidence === 'low' && <Badge tone="amber">Low confidence</Badge>}
        </div>
      </th>
      <td className="break-words p-2">{field.value === undefined ? '—' : Array.isArray(field.value) ? field.value.join(', ') : String(field.value)}
        <div className="text-xs text-slate-600">{field.source} · {field.confidence}</div></td>
      <td className="w-2/5 p-2">{editable ? <input className="input" aria-label={`Correction for ${field.label}`} placeholder="No change" value={valueFor(id)}
        onChange={event => change(id, event.target.value)} /> : valueFor(id) || '—'}</td>
    </tr>;
  }

  return <div className="stack">
    <div className="overflow-x-auto rounded-lg border border-slate-200">
      <AuditTable title="Attention first">
        {report.new_questions.map(question => <tr key={`question:${question.id}`} className="border-t border-slate-200 align-top">
          <th scope="row" className="p-2 text-left font-medium">{question.label}
            <div className="actions mt-1"><Badge tone="amber">New question</Badge>{question.required && <Badge tone="red">Required</Badge>}</div></th>
          <td className="p-2 text-slate-600">Not answered<br /><span className="text-xs">{question.type}</span></td>
          <td className="w-2/5 space-y-2 p-2">{editable ? <>
            <textarea className="input" aria-label={`Answer for ${question.label}`} rows={2} value={valueFor(question.id)} onChange={event => change(question.id, event.target.value)} />
            <button className="btn" disabled={busy || save.busy || !valueFor(question.id).trim() || saved.get(question.id) === valueFor(question.id).trim()}
              onClick={() => {
                const answer = valueFor(question.id).trim();
                void save.run(() => api.addAnswer({ canonical_q: question.label, answer, kind: 'factual',
                  region: role.region === 'OTHER' ? 'ANY' : role.region, approved: false }),
                () => setSaved(previous => new Map(previous).set(question.id, answer)), 'Saved to Answer Bank as unapproved. Review sensitivity before approving for reuse.');
              }}>{saved.get(question.id) === valueFor(question.id).trim() ? 'Saved to Answer Bank' : 'Save to Answer Bank'}</button>
          </> : valueFor(question.id) || '—'}</td>
        </tr>)}
        {priority.map(renderField)}
        {!report.new_questions.length && !priority.length && <tr><td colSpan={3} className="p-3 text-slate-600">No priority fields or new questions flagged.</td></tr>}
      </AuditTable>
    </div>
    <details className="overflow-x-auto rounded-lg border border-slate-200">
      <summary className="bg-slate-100 px-3 py-2 text-sm font-semibold">Standard fields ({standard.length})</summary>
      {standard.length ? <AuditTable title="Standard fields">{standard.map(renderField)}</AuditTable> : <p className="p-3 text-sm text-slate-600">No standard fields in this report.</p>}
    </details>
    <div className="grid gap-1 rounded-lg bg-slate-50 p-3 text-sm">
      <div><strong>Report sequence:</strong> {report.seq}{app.approved_report_sha === reportSha && ' · CP2 approved'}</div>
      <code className="mono">Report SHA-256: {reportSha}</code>
    </div>
    {editable && remaining > 0 && <Notice kind="warning">Resolve {remaining} required {remaining === 1 ? 'question' : 'questions'} before approving.</Notice>}
    {(role.stage === 'PRESUBMIT_REVIEW' || role.stage === 'APPLY_BLOCKED') && <div className="actions">
      {revise && <button className="btn" disabled={busy || save.busy} onClick={revise}>Revise CV</button>}
      <button className="btn-primary" disabled={busy || save.busy || !editable || remaining > 0}
        onClick={() => approve([...values].flatMap(([target_id, value]) => value.trim() ? [{ target_id, value: value.trim() }] : []))}>
        CP2: I reviewed this report — approve submission
      </button>
    </div>}
  </div>;
}

function AuditTable({ title, children }: { title: string; children: React.ReactNode }) {
  return <table className="w-full min-w-[32rem] table-fixed text-sm">
    <caption className="sr-only">{title}</caption>
    <thead className="bg-slate-100 text-left text-xs text-slate-700"><tr><th scope="col" className="w-[35%] p-2">{title}</th>
      <th scope="col" className="w-1/4 p-2">Muse report</th><th scope="col" className="p-2">Human correction</th></tr></thead>
    <tbody>{children}</tbody>
  </table>;
}
