import { useState } from 'react';
import type { Api } from '../../api';
import type { ApplicationDetails as Details, Demographic } from '../../types';
import { useAction, useLoad, useWorkspace } from '../../workspace';
import { Badge, Field, LoadState, Notice } from '../../components/ui';

type InputKind = 'email' | 'tel' | 'url' | 'date' | 'month' | 'multiline' | readonly string[];
type DetailField = readonly [key: keyof Details, label: string, kind?: InputKind];
interface Group { title: string; fields: readonly DetailField[]; hint?: string }
const load = (api: Api, signal: AbortSignal) => api.applicationDetails(signal);
const yesNo = ['Yes', 'No', 'Unsure'];
const language = ['Native or bilingual', 'Fluent', 'Professional', 'Conversational', 'Basic', 'None'];
const identity: Group = { title: 'Identity & contact', fields: [
  ['legalFirstName', 'Legal first name'], ['legalLastName', 'Legal last name'],
  ['preferredName', 'Preferred name'], ['chineseFamilyName', 'Chinese family name'],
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
const eligibilityBlocks: Group[] = [
  { title: 'United Kingdom', fields: [
    ['rightToWorkUk', 'Right to work in the UK?', yesNo], ['sponsorshipUk', 'UK visa sponsorship needed?', yesNo],
    ['ukImmigrationStatus', 'UK immigration / residency status', ['British citizen', 'Settled status / ILR', 'Pre-settled status',
      'Student visa', 'Graduate visa', 'Skilled Worker visa', 'Dependent visa', 'Requires visa / None', 'Other']],
    ['ukResidencyYears', 'Years of continuous UK residency'], ['ukResidencyNotes', 'UK right-to-work & residency notes', 'multiline'],
  ] },
  { title: 'Hong Kong', fields: [
    ['rightToWorkHk', 'Right to work in Hong Kong?', yesNo], ['sponsorshipHk', 'Hong Kong visa sponsorship needed?', yesNo],
    ['hkImmigrationStatus', 'Hong Kong immigration / residency status', ['Hong Kong Permanent Resident (HKPR)', 'IANG visa',
      'Student visa', 'Dependent visa', 'Employment / GEP visa', 'Top Talent Pass (TTPS)', 'Requires visa / None', 'Other']],
    ['hkResidencyYears', 'Years of continuous Hong Kong residency'], ['hkResidencyNotes', 'Hong Kong right-to-work & residency notes', 'multiline'],
  ] },
];
const groups: Group[] = [
  { title: 'Education (university level)', fields: [
    ['university', 'University / Institution'],
    ['degreeType', 'Degree type', ['BSc', 'BA', 'BEng', 'MEng', 'MSc', 'MSci', 'LLB', 'BBA', 'BCom', 'MBA', 'MPhil', 'PhD', 'Other']],
    ['course', 'Course / Major'], ['college', 'College / Faculty (optional)'],
    ['currentYear', 'Current year of study', ['Year 1', 'Year 2', 'Year 3', 'Year 4', 'Final year', "Master's", 'Graduated']],
    ['courseStart', 'Start date', 'month'], ['expectedGraduation', 'Expected / actual graduation', 'month'],
    ['predictedClassification', 'Classification / Grade', ['First-class honours (1st)', 'Upper second-class (2:1)',
      'Lower second-class (2:2)', 'Third-class (3rd)', 'Distinction', 'Merit', 'Pass', 'Other']], ['gpa', 'GPA / Score (optional)'],
  ] },
  { title: 'Languages', fields: [
    ['englishSpoken', 'English spoken', language], ['englishWritten', 'English written', language],
    ['cantoneseSpoken', 'Cantonese spoken', language], ['cantoneseWritten', 'Cantonese written', language],
    ['mandarinSpoken', 'Mandarin spoken', language], ['chineseWritten', 'Mandarin/Chinese written', language],
    ['languageNotes', 'Language notes', 'multiline'],
  ] },
  { title: 'Availability & logistics', fields: [
    ['earliestStart', 'Earliest start date', 'date'], ['latestEnd', 'Latest end date', 'date'],
    ['noticePeriod', 'Notice period', ['Immediate', '1 week', '2 weeks', '1 month', '2 months', '3 months', 'End of academic term', 'Other']],
    ['relocationUk', 'Relocation within the UK', yesNo], ['relocationHk', 'Relocation to Hong Kong', yesNo], ['relocationOther', 'Other relocation preferences'],
    ['salaryExpectations', 'Salary expectations'], ['examConstraints', 'Exam dates & constraints', 'multiline'],
  ] },
  { title: 'Job-matching preferences (internal)', hint: 'These preferences help score job fit and aren’t automatically sent on application forms.', fields: [
    ['dealBreakers', 'Deal-breakers', 'multiline'], ['dreamCompanies', 'Dream companies', 'multiline'],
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
    const legacyDate = kind === 'date' && data[key] && !/^\d{4}-\d{2}-\d{2}$/.test(data[key]);
    const legacyMonth = kind === 'month' && value && !/^\d{4}-\d{2}$/.test(value);
    const type = legacyDate || legacyMonth ? 'text' : kind;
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
    const merged = { ...data, ...changes };
    if ('legalFirstName' in changes || 'legalLastName' in changes) {
      merged.fullLegalName = [merged.legalFirstName, merged.legalLastName].map(value => value.trim()).filter(Boolean).join(' ');
    }
    void run(() => api.saveApplicationDetails(merged), saved => {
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
        <RegionalFields groups={addressBlocks} input={input} />
        <div className="grid gap-3 md:grid-cols-2">
          {input(['correspondencePreference', 'Permanent vs. correspondence preference', ['Permanent', 'UK', 'HK']])}
          {input(['addressNotes', 'Address notes', 'multiline'])}
        </div>
      </section>
      <section className="card stack">
        <h3 className="section-title">Eligibility &amp; right to work</h3>
        <RegionalFields groups={eligibilityBlocks} input={input} />
        <div className="grid items-start gap-3 md:grid-cols-2">
          {input(['citizenships', 'Citizenships / Nationalities'])}
          {input(['securityClearanceNotes', 'Security clearance / vetting notes', 'multiline'])}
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

function RegionalFields({ groups, input }: { groups: Group[]; input: DetailInput }) {
  return <div className="grid gap-4 md:grid-cols-2">{groups.map(group => <fieldset key={group.title}
    className="grid min-w-0 content-start items-start gap-3 rounded-lg border border-slate-200 p-3 sm:grid-cols-2">
    <legend className="px-1 text-sm font-semibold">{group.title}</legend>
    {group.fields.map(field => field[2] === 'multiline' ? <div key={field[0]} className="sm:col-span-2">{input(field)}</div> : input(field))}
  </fieldset>)}</div>;
}

function DetailGroup({ group, input }: { group: Group; input: DetailInput }) {
  return <section className="card stack">
    <div><h3 className="section-title">{group.title}</h3>
      {group.hint && <p className="mt-1 text-sm text-slate-600">{group.hint}</p>}
    </div>
    <div className="grid items-start gap-3 sm:grid-cols-2 xl:grid-cols-3">{group.fields.map(input)}</div>
  </section>;
}
