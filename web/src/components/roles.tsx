import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { Search } from 'lucide-react';
import type { Api } from '../api';
import type { Region, RoleSummary, RoleTab } from '../types';
import { useLoad } from '../workspace';
import { Badge, Empty, LoadState, Notice, StageBadge } from './ui';

export const regions: Region[] = ['UK', 'HK', 'OTHER'];
const sortLabels = { deadline: 'By deadline', fit: 'By Fit', l1: 'By L1 Fit', l2: 'By L2 Fit' };
type Filters = { region?: Region; search: string; sort: keyof typeof sortLabels };

export function useRoles(tab: RoleTab, tick = 0) {
  const [filters, setFilters] = useState<Filters>({ search: '', sort: 'deadline' });
  const [search, setSearch] = useState('');
  useEffect(() => {
    const timeout = window.setTimeout(() => setSearch(filters.search.trim()), 180);
    return () => window.clearTimeout(timeout);
  }, [filters.search]);
  const { region } = filters;
  const sort = filters.sort === 'fit' ? 'fit' : 'deadline';
  const load = useCallback((api: Api, signal: AbortSignal) => api.roles({ tab, region, sort, search }, signal), [tab, region, sort, search]);
  const result = useLoad(load, tick);
  // The API returns all matching roles; keep its deadline order for tied scores.
  const fitKey = filters.sort === 'l1' ? 'fit_l1' : filters.sort === 'l2' ? 'fit_l2' : undefined;
  const data = useMemo(() => fitKey && result.data
    ? [...result.data].sort((a, b) => (b[fitKey]?.score ?? -1) - (a[fitKey]?.score ?? -1))
    : result.data, [fitKey, result.data]);
  return { ...result, data, filters, setFilters };
}

export function RoleFilters({ value, onChange, fitLevels }: { value: Filters; onChange: (value: Filters) => void; fitLevels?: boolean }) {
  const sorts = fitLevels ? ['deadline', 'fit', 'l1', 'l2'] as const : ['deadline', 'fit'] as const;
  return <div className="flex flex-wrap items-center gap-2" aria-label="Filter roles">
    <div className="flex flex-wrap gap-1" aria-label="Region">
      {[undefined, ...regions].map(region => <button key={region ?? 'all'} type="button" aria-pressed={value.region === region}
        onClick={() => onChange({ ...value, region })} className={value.region === region ? 'btn-primary' : 'btn'}>{region ?? 'All'}</button>)}
    </div>
    <select aria-label="Sort roles" className="input w-auto" value={value.sort}
      onChange={event => onChange({ ...value, sort: event.target.value as Filters['sort'] })}>
      {sorts.map(sort => <option key={sort} value={sort}>{sortLabels[sort]}</option>)}
    </select>
    <div className="relative min-w-40 flex-1">
      <Search size={15} className="pointer-events-none absolute left-2.5 top-[11px] text-slate-500" />
      <input className="input pl-8" aria-label="Search roles" placeholder="Search roles…" type="search" value={value.search}
        onChange={event => onChange({ ...value, search: event.target.value })} />
    </div>
  </div>;
}

export function RoleTitle({ role }: { role: RoleSummary }) {
  return <div className="min-w-0">
    <div className="eyebrow break-words">{role.company}</div>
    <div className="break-words font-semibold tracking-tight">{role.title}</div>
    <div className="mt-1 text-xs text-slate-600">{role.region}{role.location && ` · ${role.location}`}</div>
  </div>;
}

export function RoleRail({ rows, error, selected, select, renderMeta, children, label }: {
  rows?: RoleSummary[]; error: string; selected?: string; select: (id: string) => void;
  renderMeta?: (role: RoleSummary) => ReactNode; children?: ReactNode; label: string;
}) {
  return <aside className="stack self-start xl:sticky xl:top-4" aria-label={label}>
    {children}
    {!rows ? <LoadState error={error} /> : <>
      {error && <Notice kind="error">{error}</Notice>}
      <div className="grid gap-2 sm:grid-cols-2 xl:max-h-[75dvh] xl:grid-cols-1 xl:overflow-y-auto xl:p-1">
        {rows.map(role => <button key={role.id} type="button" aria-pressed={role.id === selected} onClick={() => select(role.id)}
          className={`card grid gap-2 text-left hover:border-slate-400 ${role.id === selected ? 'border-slate-500 ring-1 ring-inset ring-slate-500' : ''}`}>
          <RoleTitle role={role} />
          <div className="actions"><StageBadge stage={role.stage} />{renderMeta?.(role)}</div>
        </button>)}
      </div>
      {!rows.length && <Empty>No roles match this view.</Empty>}
    </>}
  </aside>;
}

export function CvBadges({ role }: { role: RoleSummary }) {
  const pages = role.cv?.pages;
  return <>
    <Badge>Role Fit {role.fit_total ?? '—'}</Badge><Badge tone="blue">CV Fit {role.cv_fit_score ?? '—'}</Badge>
    {pages === 1 && <Badge tone="emerald">1p ✓</Badge>}
    {pages != null && pages > 1 && <Badge tone="red">OVERFLOW</Badge>}
    <Badge>{role.staged_count} staged</Badge>
    <Badge tone={role.review_status === 'failed' || role.review_status === 'invalid' ? 'red' : 'slate'}>{role.review_status ?? 'not reviewed'}</Badge>
  </>;
}

export function useRoleDetail(id: string, tick = 0) {
  const load = useCallback((api: Api, signal: AbortSignal) => api.role(id, signal), [id]);
  return useLoad(load, tick);
}
