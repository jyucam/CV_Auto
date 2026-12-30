import { useState } from 'react';
import type { Api } from '../../api';
import type { ApplicationDetails as Details, Demographic } from '../../types';
import { useAction, useLoad, useWorkspace } from '../../workspace';
import { Badge, Field, LoadState, Notice } from '../../components/ui';

type InputKind = 'email' | 'tel' | 'url' | 'date' | 'multiline' | readonly string[];
type DetailField = readonly [key: keyof Details, label: string, kind?: InputKind];
interface Group { title: string; fields: readonly DetailField[] }
const load = (api: Api, signal: AbortSignal) => api.applicationDetails(signal);
const yesNo = ['Yes', 'No', 'Unsure'];
const language = ['Native or bilingual', 'Fluent', 'Professional', 'Conversational', 'Basic', 'None'];
const identity: Group = { title: 'Identity & contact', fields: [
  ['fullLegalName', 'Full legal name'], ['preferredName', 'Preferred name'], ['chineseFamilyName', 'Chinese family name'],
  ['chineseGivenName', 'Chinese given name'], ['applicationEmail', 'Application email', 'email'], ['personalEmail', 'Personal email', 'email'],
  ['ukPhone', 'UK phone', 'tel'], ['hkPhone', 'HK phone', 'tel'], ['linkedinUrl', 'LinkedIn', 'url'],
  ['githubUrl', 'GitHub', 'url'], ['portfolioUrl', 'Portfolio URL', 'url'],
] };
const addressBlocks: Group[] = [
  { title: 'UK address', fields: [['ukAddressLine1', 'Address line 1'], ['ukAddressLine2', 'Address line 2'],
    ['ukCity', 'City'], ['ukPostcode', 'Postcode'], ['ukCountry', 'Country']] },
  { title: 'Hong Kong address', fields: [['hkAddressLine1', 'Address line 1'], ['hkAddressLine2', 'Address line 2'],
    ['hkDistrict', 'District'], ['hkRegion', 'Region'], ['hkCountry', 'Country']] },
];
const groups: Group[] = [
  { title: 'Eligibility & right to work', fields: [
    ['citizenships', 'Citizenships'], ['britishCitizen', 'British citizen?', yesNo], ['ukResidencyYears', 'Years of continuous UK residency'],
    ['ukResidencyNotes', 'UK residency notes', 'multiline'], ['rightToWorkUk', 'Right to work in the UK'], ['rightToWorkHk', 'Right to work in Hong Kong'],
    ['sponsorshipUk', 'UK visa sponsorship needed?', yesNo], ['sponsorshipHk', 'Hong Kong visa sponsorship needed?', yesNo],
    ['securityClearanceNotes', 'Security clearance notes', 'multiline'],
  ] },
  { title: 'Education (form fields)', fields: [
    ['university', 'University'], ['college', 'College'], ['course', 'Course'], ['currentYear', 'Current year'],
    ['courseStart', 'Course start'], ['expectedGraduation', 'Expected graduation'], ['predictedClassification', 'Predicted classification'],
    ['school', 'School'], ['schoolSummary', 'IB/IGCSE summary', 'multiline'],
  ] },
  { title: 'Languages', fields: [
    ['englishSpoken', 'English spoken', language], ['englishWritten', 'English written', language],
    ['cantoneseSpoken', 'Cantonese spoken', language], ['cantoneseWritten', 'Cantonese written', language],
    ['mandarinSpoken', 'Mandarin spoken', language], ['chineseWritten', 'Mandarin/Chinese written', language],
    ['languageNotes', 'Language notes', 'multiline'],
  ] },
  { title: 'Availability & preferences', fields: [
    ['earliestStart', 'Earliest start date', 'date'], ['latestEnd', 'Latest end date', 'date'], ['examConstraints', 'Exam dates & constraints', 'multiline'],
    ['relocationUk', 'Relocation within the UK', yesNo], ['relocationHk', 'Relocation to Hong Kong', yesNo], ['relocationOther', 'Other relocation preferences'],
    ['salaryExpectations', 'Salary expectations'], ['dealBreakers', 'Deal-breakers', 'multiline'], ['dreamCompanies', 'Dream companies', 'multiline'],
    ['avoidCompanies', 'Companies to avoid', 'multiline'], ['industriesAvoid', 'Industries to avoid', 'multiline'],
  ] },
];
const demographicLabels: Record<Demographic, string> = {
  Gender: 'Gender', Ethnicity: 'Ethnicity', Disability: 'Disability', SexualOrientation: 'Sexual orientation',
  Religion: 'Religion/belief', Socioeconomic: 'Socioeconomic background',
};
const demographicChoices = ['Prefer not to say', 'Answer as stated'];
const other: Group = { title: 'Other', fields: [['referencesNote', 'References note', 'multiline'], ['anythingElse', 'Anything else forms should know', 'multiline']] };

type DetailInput = (field: DetailField) => React.ReactNode;

export function ApplicationDetails() {
  const { api } = useWorkspace();
  const { data, error, setData } = useLoad(load);
  const [changes, setChanges] = useState<Partial<Details>>({});
  const { busy, run } = useAction();
  if (!data) return <LoadState error={error} />;
  const dirty = (Object.keys(changes) as (keyof Details)[]).some(key => changes[key] !== data[key]);
  const input: DetailInput = ([key, label, kind]) => {
    const value = changes[key] ?? data[key];
    const type = kind === 'date' && data[key] && !/^\d{4}-\d{2}-\d{2}$/.test(data[key]) ? 'text' : kind;
    const change = (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => {
      const next = event.target.value;
      setChanges(current => ({ ...current, [key]: next }));
    };
    return <Field key={key} label={label}>
      {kind === 'multiline' ? <textarea className="input" name={key} rows={2} value={value} onChange={change} />
        : typeof kind !== 'string' && kind ? <select className="input" name={key} value={value} onChange={change}>
          <option value="">Not set</option>{value && !kind.includes(value) && <option>{value}</option>}
          {kind.map(option => <option key={option}>{option}</option>)}
        </select> : <input className="input" name={key} type={typeof type === 'string' ? type : 'text'} value={value} onChange={change} />}
    </Field>;
  };
  return <form className="stack" onSubmit={event => {
    event.preventDefault();
    void run(() => api.saveApplicationDetails({ ...data, ...changes }), saved => {
      setData(saved);
      setChanges({});
    }, 'Application details saved.');
  }}>
    <header className="card sticky top-2 z-10 flex flex-wrap items-center justify-between gap-3">
      <div>
        <h2 className="section-title">Application details</h2>
        <p className="mt-1 text-sm text-slate-600">Keep form details ready for UK and Hong Kong applications.</p>
      </div>
      <div className="actions" aria-live="polite">
        <Badge tone={dirty ? 'amber' : 'slate'}>{dirty ? 'Unsaved changes' : 'No unsaved changes'}</Badge>
        <button className="btn-primary" disabled={!dirty || busy}>{busy ? 'Saving…' : 'Save application details'}</button>
      </div>
    </header>
    {error && <Notice kind="error">{error}</Notice>}
    <fieldset disabled={busy} className="stack">
      <DetailGroup group={identity} input={input} />
      <section className="card stack">
        <h3 className="section-title">Addresses</h3>
        <div className="grid gap-4 md:grid-cols-2">{addressBlocks.map(block => <fieldset key={block.title} className="grid content-start gap-3 rounded-lg border border-slate-200 p-3 sm:grid-cols-2">
          <legend className="px-1 text-sm font-semibold">{block.title}</legend>
          {block.fields.map(input)}
        </fieldset>)}</div>
        <div className="grid gap-3 md:grid-cols-2">
          {input(['correspondencePreference', 'Permanent vs. correspondence preference', ['Permanent', 'UK', 'HK']])}
          {input(['addressNotes', 'Address notes', 'multiline'])}
        </div>
      </section>
      {groups.map(group => <DetailGroup key={group.title} group={group} input={input} />)}
      <details className="card">
        <summary className="section-title">Optional demographic answers</summary>
        <div className="mt-3 stack">
          <Notice kind="warning">Optional &amp; sensitive — never sent to Copilot and never auto-filled without explicit review at CP2</Notice>
          <div className="grid gap-3 md:grid-cols-2">{(Object.keys(demographicLabels) as Demographic[]).map(key => <fieldset key={key}
            className="grid gap-3 rounded-lg border border-slate-200 p-3 sm:grid-cols-2">
            <legend className="px-1 text-sm font-semibold">{demographicLabels[key]}</legend>
            {input([`diversity${key}Choice`, 'Choice', demographicChoices])}
            {input([`diversity${key}Value`, 'Answer as stated'])}
          </fieldset>)}</div>
        </div>
      </details>
      <DetailGroup group={other} input={input} />
    </fieldset>
  </form>;
}

function DetailGroup({ group, input }: { group: Group; input: DetailInput }) {
  return <section className="card stack">
    <h3 className="section-title">{group.title}</h3>
    <div className="grid items-start gap-3 sm:grid-cols-2 xl:grid-cols-3">{group.fields.map(input)}</div>
  </section>;
}
