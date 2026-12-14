'use client';

import React from 'react';
import { Lock, Search, SlidersHorizontal } from 'lucide-react';

export interface FilterOptions {
  domains: { slug: string; name: string }[];
  tech_stacks: string[];
  stages: string[];
  founded_eras: string[];
}

interface StartupDiscoveryListProps {
  startupsList: any[];
  filterOptions: FilterOptions;
  searchQuery: string;
  setSearchQuery: (v: string) => void;
  filterDomain: string;
  setFilterDomain: (v: string) => void;
  filterTech: string;
  setFilterTech: (v: string) => void;
  filterStage: string;
  setFilterStage: (v: string) => void;
  filterEra: string;
  setFilterEra: (v: string) => void;
  filterEligibility: 'all' | 'eligible' | 'unlocked';
  setFilterEligibility: (v: 'all' | 'eligible' | 'unlocked') => void;
  onSelectStartup: (slug: string) => void;
  onReuploadResume: () => void;
  onViewReport: () => void;
  rejectionFeedback?: any[];
}

export function StartupDiscoveryList({
  startupsList,
  filterOptions,
  searchQuery,
  setSearchQuery,
  filterDomain,
  setFilterDomain,
  filterTech,
  setFilterTech,
  filterStage,
  setFilterStage,
  filterEra,
  setFilterEra,
  filterEligibility,
  setFilterEligibility,
  onSelectStartup,
  onReuploadResume,
  onViewReport,
  rejectionFeedback = [],
}: StartupDiscoveryListProps) {
  if (startupsList.length === 0) {
    return (
      <div className="linear-card p-8 sm:p-10 text-center max-w-xl mx-auto my-8 space-y-5">
        <div className="w-12 h-12 rounded-full bg-red-500/10 border border-red-500/20 flex items-center justify-center mx-auto text-red-400">
          <Lock className="w-5 h-5" />
        </div>
        <div className="space-y-2">
          <h3 className="text-base font-medium text-white">Startups Locked (Evidence Gate Required)</h3>
          <p className="text-sm text-[#8c919c] leading-relaxed">
            Companies unlock once your public GitHub commits substantiate your technical resume claims.
          </p>
        </div>

        {rejectionFeedback.length > 0 && (
          <div className="text-left border border-white/[0.08] rounded p-4 bg-white/[0.02] space-y-2">
            <div className="text-[11px] font-mono text-amber-300 uppercase tracking-wider">
              How to unlock startups
            </div>
            <ul className="space-y-1.5 text-xs text-[#c2c6cf]">
              {rejectionFeedback.slice(0, 3).map((fb: any, idx: number) => (
                <li key={idx} className="leading-relaxed">
                  · {fb.how_to_fix || fb.reason || fb.project_name}
                </li>
              ))}
            </ul>
          </div>
        )}

        <div className="flex justify-center gap-3 pt-1">
          <button type="button" onClick={onReuploadResume} className="btn-primary text-xs h-8 px-4">
            Upload a Real Resume
          </button>
          <button type="button" onClick={onViewReport} className="btn-secondary text-xs h-8 px-4">
            View Report
          </button>
        </div>
      </div>
    );
  }

  const filteredStartups = startupsList.filter((st) => {
    const q = searchQuery.trim().toLowerCase();
    if (q) {
      const hit =
        (st.name || '').toLowerCase().includes(q) ||
        (st.one_liner || '').toLowerCase().includes(q) ||
        (st.domain_name || '').toLowerCase().includes(q) ||
        (st.tech_stack || []).some((t: string) => t.toLowerCase().includes(q));
      if (!hit) return false;
    }
    if (filterDomain !== 'all' && (st.domain || '').toLowerCase() !== filterDomain.toLowerCase()) {
      return false;
    }
    if (filterTech !== 'all' && !(st.tech_stack || []).some((t: string) => t.toLowerCase() === filterTech.toLowerCase())) {
      return false;
    }
    if (filterStage !== 'all' && (st.funding_stage || '').toLowerCase() !== filterStage.toLowerCase()) {
      return false;
    }
    if (filterEra !== 'all' && (st.founded_era || '').toLowerCase() !== filterEra.toLowerCase()) {
      return false;
    }
    if (filterEligibility === 'eligible' && !st.eligibility?.eligible) {
      return false;
    }
    if (filterEligibility === 'unlocked' && !st.unlocked) {
      return false;
    }
    return true;
  });

  const hasActiveFilters =
    Boolean(searchQuery.trim()) ||
    filterDomain !== 'all' ||
    filterTech !== 'all' ||
    filterStage !== 'all' ||
    filterEra !== 'all' ||
    filterEligibility !== 'all';

  return (
    <div className="space-y-4">
      <div className="linear-card p-4 space-y-3">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="relative flex-1">
            <Search className="w-3.5 h-3.5 text-[#8a8f98] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search startups, tech stack, or problem space..."
              className="w-full bg-black/40 border border-white/10 rounded pl-8 pr-3 py-1.5 text-xs text-white focus:border-[#5e6ad2] focus:outline-none"
            />
          </div>

          <div className="flex items-center gap-1.5 flex-wrap">
            {[
              { id: 'all', label: `All (${startupsList.length})` },
              {
                id: 'eligible',
                label: `Eligible (${startupsList.filter((s) => s.eligibility?.eligible).length})`,
              },
              {
                id: 'unlocked',
                label: `Knocked (${startupsList.filter((s) => s.unlocked).length})`,
              },
            ].map((pill) => (
              <button
                key={pill.id}
                type="button"
                onClick={() => setFilterEligibility(pill.id as 'all' | 'eligible' | 'unlocked')}
                className={`text-xs px-2.5 py-1 rounded border transition-colors ${
                  filterEligibility === pill.id
                    ? 'bg-[#5e6ad2]/20 border-[#5e6ad2] text-white font-medium'
                    : 'bg-white/[0.02] border-white/[0.08] text-[#8a8f98] hover:text-white'
                }`}
              >
                {pill.label}
              </button>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 pt-2 border-t border-white/[0.06]">
          <select
            aria-label="Filter by domain"
            value={filterDomain}
            onChange={(e) => setFilterDomain(e.target.value)}
            className="bg-black/40 border border-white/10 rounded px-2.5 py-1.5 text-xs text-white focus:border-[#5e6ad2] focus:outline-none"
          >
            <option value="all">Domain: All</option>
            {filterOptions.domains.map((d) => (
              <option key={d.slug} value={d.slug}>
                {d.name}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by tech stack"
            value={filterTech}
            onChange={(e) => setFilterTech(e.target.value)}
            className="bg-black/40 border border-white/10 rounded px-2.5 py-1.5 text-xs text-white focus:border-[#5e6ad2] focus:outline-none"
          >
            <option value="all">Tech Stack: All</option>
            {filterOptions.tech_stacks.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by funding stage"
            value={filterStage}
            onChange={(e) => setFilterStage(e.target.value)}
            className="bg-black/40 border border-white/10 rounded px-2.5 py-1.5 text-xs text-white focus:border-[#5e6ad2] focus:outline-none"
          >
            <option value="all">Stage: All</option>
            {filterOptions.stages.map((st) => (
              <option key={st} value={st}>
                {st}
              </option>
            ))}
          </select>

          <div className="flex gap-1.5">
            <select
              aria-label="Filter by founding year"
              value={filterEra}
              onChange={(e) => setFilterEra(e.target.value)}
              className="flex-1 bg-black/40 border border-white/10 rounded px-2.5 py-1.5 text-xs text-white focus:border-[#5e6ad2] focus:outline-none"
            >
              <option value="all">Founded: All</option>
              {filterOptions.founded_eras.map((era) => (
                <option key={era} value={era}>
                  {era}
                </option>
              ))}
            </select>
            {hasActiveFilters && (
              <button
                type="button"
                onClick={() => {
                  setSearchQuery('');
                  setFilterDomain('all');
                  setFilterTech('all');
                  setFilterStage('all');
                  setFilterEra('all');
                  setFilterEligibility('all');
                }}
                className="btn-secondary text-[11px] px-2.5 text-[#8a8f98] hover:text-white"
              >
                Reset
              </button>
            )}
          </div>
        </div>
      </div>

      <div className="linear-card overflow-hidden">
        <div className="px-5 py-3.5 border-b border-white/[0.08] flex items-center justify-between">
          <span className="text-sm font-medium text-white flex items-center gap-2">
            <SlidersHorizontal className="w-3.5 h-3.5 text-[#5e6ad2]" />
            <span>Matched Startups ({filteredStartups.length})</span>
          </span>
          <span className="text-[11px] font-mono text-emerald-400">
            Evidence-gated · No quiz · Unlimited qualified knocks
          </span>
        </div>

        {filteredStartups.length === 0 ? (
          <div className="p-8 text-center text-xs text-[#8a8f98]">
            No startups match your active filters. Try resetting one or more filters above.
          </div>
        ) : (
          <div className="divide-y divide-white/[0.04]">
            {filteredStartups.map((st) => {
              const isWeak = st.fit_status === 'weak_match' || st.weak_match;
              const isEligible = st.eligibility?.eligible;
              const isUnlocked = st.unlocked;

              let statusBadge = (
                <span className="tag-neutral text-[11px] font-mono text-[#8a8f98]">
                  {isWeak ? 'Filter Locked' : 'Check Brief'}
                </span>
              );
              if (isUnlocked) {
                statusBadge = (
                  <span className="tag-neutral text-[11px] font-mono text-emerald-400 border-emerald-500/30">
                    Knocked
                  </span>
                );
              } else if (isEligible) {
                statusBadge = (
                  <span className="tag-neutral text-[11px] font-mono text-[#7b85e0] border-[#5e6ad2]/40">
                    {st.eligibility?.fit_pending ? 'Likely Eligible' : 'Eligible'}
                  </span>
                );
              }

              return (
                <div
                  key={st.startup_slug}
                  className="linear-row px-5 justify-between h-auto py-3.5 cursor-pointer hover:bg-white/[0.03]"
                  onClick={() => onSelectStartup(st.startup_slug)}
                >
                  <div className="pr-4 overflow-hidden space-y-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-sm font-medium text-white">{st.name}</span>
                      {statusBadge}
                      {st.funding_stage && st.funding_stage !== 'Undisclosed' && (
                        <span className="text-[11px] font-mono text-[#8a8f98]">
                          · {st.funding_stage}
                        </span>
                      )}
                      {st.started_in && st.started_in !== 'Undisclosed' && (
                        <span className="text-[11px] font-mono text-[#8a8f98]">
                          · Est. {st.started_in}
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-[#8a8f98] truncate">
                      {st.one_liner || st.match_reason || 'Matching verified code overlaps with startup engineering challenges.'}
                    </p>
                    <div className="flex items-center gap-1.5 flex-wrap pt-0.5">
                      {(st.tech_stack || []).slice(0, 4).map((t: string) => (
                        <span key={t} className="text-[10px] font-mono text-[#a1a7b5] bg-white/[0.04] px-1.5 py-0.5 rounded">
                          {t}
                        </span>
                      ))}
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onSelectStartup(st.startup_slug);
                    }}
                    className="btn-secondary text-xs h-8 px-3 flex-shrink-0"
                  >
                    {isUnlocked ? 'View knock' : 'View brief'}
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
