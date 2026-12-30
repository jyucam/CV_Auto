import type { Api } from '../api';
import type { Archetypes, Variant } from '../types';

export const loadArchetypes = (api: Api, signal: AbortSignal) => api.archetypes(signal);

export function selectArchetype(archetypes?: Archetypes, ...choices: (Variant | null | undefined)[]): Variant {
  return choices.find(slug => slug && archetypes && Object.hasOwn(archetypes, slug)) ?? 'general';
}

export function ArchetypeSelect({ archetypes, value, change, label, disabled }: {
  archetypes?: Archetypes; value: Variant; change: (value: Variant) => void; label: string; disabled?: boolean;
}) {
  return <select className="input w-auto" aria-label={label} value={archetypes ? value : ''} disabled={disabled || !archetypes}
    onChange={event => change(event.target.value)}>
    {archetypes ? Object.entries(archetypes).map(([slug, archetype]) => <option key={slug} value={slug}>{archetype.label}</option>)
      : <option value="">CV archetypes</option>}
  </select>;
}
