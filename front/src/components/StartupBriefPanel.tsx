'use client';

import React from 'react';
import {
  AlertCircle,
  Building,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Globe,
  Lock,
  RefreshCw,
  Send,
  Unlock,
} from 'lucide-react';

interface StartupBriefPanelProps {
  selectedStartupSlug: string;
  briefData: any;
  briefLoading: boolean;
  startupsList: any[];
  unlockedList: any[];
  knocking: boolean;
  knockCustomNote: string;
  setKnockCustomNote: (v: string) => void;
  showBriefMoreDetails: boolean;
  setShowBriefMoreDetails: (v: boolean) => void;
  sessionError: { summary: string; detail?: string } | null;
  setSessionError: (v: { summary: string; detail?: string } | null) => void;
  onBack: () => void;
  onDirectKnock: (slug: string) => void;
  onOpenUnlocked: (payload: any) => void;
}

export function StartupBriefPanel({
  selectedStartupSlug,
  briefData,
  briefLoading,
  startupsList,
  unlockedList,
  knocking,
  knockCustomNote,
  setKnockCustomNote,
  showBriefMoreDetails,
  setShowBriefMoreDetails,
  sessionError,
  setSessionError,
  onBack,
  onDirectKnock,
  onOpenUnlocked,
}: StartupBriefPanelProps) {
  const matchedItem = startupsList.find((s) => s.startup_slug === selectedStartupSlug);
  const elig = briefData?.detail?.eligibility || matchedItem?.eligibility;
  const isAlreadyUnlocked = Boolean(
    briefData?.detail?.unlocked || matchedItem?.unlocked || briefData?.detail?.unlocked_info
  );
  const isBlocked = elig ? !elig.eligible && !isAlreadyUnlocked : Boolean(matchedItem?.weak_match);
  const checks = elig?.checks ? Object.values(elig.checks) : [];

  return (
    <div className="linear-card overflow-hidden">
      <div className="px-5 py-3.5 border-b border-white/[0.08] flex items-center justify-between gap-2 flex-wrap">
        <button
          type="button"
          onClick={onBack}
          className="text-sm text-[#8a8f98] hover:text-white flex items-center gap-1.5"
        >
          ← Back to Startups
        </button>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setShowBriefMoreDetails(!showBriefMoreDetails)}
            className="btn-secondary text-xs h-8 px-3 flex items-center gap-1.5 font-mono text-[#8a8f98] hover:text-white"
          >
            <span>{showBriefMoreDetails ? 'Hide details' : 'More details'}</span>
            {showBriefMoreDetails ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
          </button>

          {isAlreadyUnlocked ? (
            <button
              type="button"
              onClick={() => {
                if (briefData?.detail?.unlocked_info) {
                  onOpenUnlocked(briefData.detail.unlocked_info);
                } else {
                  const existing = unlockedList.find((u) => u.startup_slug === selectedStartupSlug);
                  if (existing) onOpenUnlocked(existing);
                }
              }}
              className="btn-primary text-xs h-8 px-3.5 flex items-center gap-1.5 bg-emerald-600 hover:bg-emerald-500"
            >
              <Unlock className="w-3.5 h-3.5" />
              <span>View Founder &amp; Outreach</span>
            </button>
          ) : isBlocked ? (
            <span className="text-xs text-amber-300 font-mono px-3 py-1.5 bg-amber-500/10 rounded border border-amber-500/20 flex items-center gap-1.5">
              <Lock className="w-3.5 h-3.5" />
              <span>Filter Not Met</span>
            </span>
          ) : (
            <button
              type="button"
              disabled={knocking || briefLoading}
              onClick={() => onDirectKnock(selectedStartupSlug)}
              className="btn-primary text-xs h-8 px-3.5 flex items-center gap-1.5"
            >
              {knocking ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
              <span>{knocking ? 'Unlocking Founder...' : 'Knock & Unlock Founder'}</span>
            </button>
          )}
        </div>
      </div>

      {sessionError && (
        <div className="p-4 bg-red-500/10 border-b border-red-500/20 text-left space-y-2.5">
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-center gap-2">
              <AlertCircle className="w-4 h-4 text-red-400 flex-shrink-0" />
              <div>
                <span className="text-xs font-medium text-red-300 block">{sessionError.summary}</span>
                <span className="text-[11px] text-red-400/80">{sessionError.detail}</span>
              </div>
            </div>
            <button
              type="button"
              onClick={() => setSessionError(null)}
              className="text-xs text-[#8a8f98] hover:text-white px-1"
            >
              ✕
            </button>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-3 divide-y md:divide-y-0 md:divide-x divide-white/[0.08]">
        <div className="md:col-span-2 p-6 space-y-6">
          <div>
            <h2 className="text-xl font-medium text-white mb-1.5">{briefData.name}</h2>
            <p className="text-sm text-[#8a8f98] leading-relaxed">{briefData.one_liner || briefData.mission}</p>
          </div>

          {!isAlreadyUnlocked && !isBlocked && (
            <div className="border border-[#5e6ad2]/30 rounded p-4 bg-[#5e6ad2]/[0.05] space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-white">Optional note for the founder (added to outreach draft)</span>
                <span className="text-[11px] font-mono text-emerald-400">Zero test required</span>
              </div>
              <div className="flex flex-col sm:flex-row gap-2">
                <input
                  type="text"
                  value={knockCustomNote}
                  onChange={(e) => setKnockCustomNote(e.target.value)}
                  placeholder="Optional: one line on what caught your eye about their engineering problem..."
                  className="flex-1 bg-black/40 border border-white/10 rounded px-3 py-1.5 text-xs text-white focus:border-[#5e6ad2] focus:outline-none"
                />
                <button
                  type="button"
                  disabled={knocking || briefLoading}
                  onClick={() => onDirectKnock(selectedStartupSlug)}
                  className="btn-primary text-xs h-8 px-3.5 flex items-center justify-center gap-1.5 flex-shrink-0"
                >
                  {knocking ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
                  <span>{knocking ? 'Unlocking...' : 'Knock Now'}</span>
                </button>
              </div>
            </div>
          )}

          {briefData.hard_problems && briefData.hard_problems.length > 0 && (
            <div>
              <div className="text-xs font-mono text-[#8a8f98] uppercase tracking-wider mb-3">Hard Technical Problems</div>
              <div className="space-y-3">
                {briefData.hard_problems.map((prob: any, pIdx: number) => (
                  <div key={pIdx} className="border border-white/[0.06] rounded p-4 bg-white/[0.01]">
                    <div className="text-sm font-medium text-white mb-1.5">{prob.title}</div>
                    <p className="text-xs text-[#8a8f98] leading-relaxed">{prob.description}</p>
                    {showBriefMoreDetails && prob.problem_terms && prob.problem_terms.length > 0 && (
                      <div className="mt-2.5 pt-2.5 border-t border-white/[0.04] flex flex-wrap items-center gap-1.5">
                        <span className="text-[10px] font-mono text-[#8a8f98] uppercase">Target terms:</span>
                        {prob.problem_terms.map((term: string, tIdx: number) => (
                          <span key={tIdx} className="text-[10px] font-mono text-[#a1a7b5] bg-white/[0.04] px-1.5 py-0.5 rounded">
                            {term}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="p-6 space-y-5 text-sm">
          {checks.length > 0 && (
            <div className="pb-4 border-b border-white/[0.06] space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-mono text-[#8a8f98] uppercase tracking-wider">Knock Eligibility Filters</span>
                <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded ${elig?.eligible ? 'bg-emerald-500/15 text-emerald-400' : 'bg-amber-500/15 text-amber-300'}`}>
                  {elig?.eligible ? 'ELIGIBLE' : 'FILTERED OUT'}
                </span>
              </div>
              <div className="space-y-2">
                {checks.map((chk: any, idx: number) => (
                  <div key={idx} className="text-xs space-y-0.5">
                    <div className={`font-medium flex items-center gap-1.5 ${chk.passed ? 'text-emerald-400' : 'text-amber-300'}`}>
                      <span>{chk.passed ? '✓' : '✕'}</span>
                      <span>{chk.label}</span>
                    </div>
                    <div className="text-[11px] text-[#8a8f98] pl-4 leading-snug">{chk.detail}</div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div>
            <div className="text-xs font-mono text-[#8a8f98] uppercase tracking-wider mb-1.5">Target Domain</div>
            <div className="text-white font-medium">{briefData.domain_name || briefData.domain || 'applied-engineering'}</div>
          </div>

          <div>
            <div className="text-xs font-mono text-[#8a8f98] uppercase tracking-wider mb-1.5">Core Tech Stack</div>
            <div className="flex flex-wrap gap-1.5 mt-1">
              {(briefData.tech_stack || []).map((tech: string) => (
                <span key={tech} className="tag-neutral text-xs font-mono">
                  {tech}
                </span>
              ))}
            </div>
          </div>

          <div className="pt-4 border-t border-white/[0.06]">
            <div className="text-xs font-mono text-[#8a8f98] uppercase tracking-wider mb-2">Signals Found</div>
            <div className="text-xs text-emerald-400 space-y-2">
              {briefData.matches && briefData.matches.length > 0 ? (
                briefData.matches.map((m: any, mIdx: number) => (
                  <div key={mIdx} className="leading-relaxed">
                    ✓ {m.explanation || `Tech stack overlap in ${m.project_name}`}
                  </div>
                ))
              ) : (
                <div>✓ Tech stack match ({briefData.tech_stack?.slice(0, 3).join(', ')})</div>
              )}
            </div>
          </div>

          <div className="pt-4 border-t border-white/[0.06]">
            <div className="text-xs font-mono text-[#8a8f98] uppercase tracking-wider mb-2">Signals Missing</div>
            <div className="text-xs text-[#8a8f98] space-y-2">
              {briefData.gaps && briefData.gaps.length > 0 ? (
                briefData.gaps.map((g: string, gIdx: number) => (
                  <div key={gIdx} className="leading-relaxed">
                    · {g}
                  </div>
                ))
              ) : (
                <div>· Specific hard-problem implementations not found in public code</div>
              )}
            </div>
          </div>

          <div className="pt-4 border-t border-white/[0.06]">
            <button
              type="button"
              onClick={() => setShowBriefMoreDetails(!showBriefMoreDetails)}
              className="w-full btn-secondary text-xs py-2 px-3 flex items-center justify-between text-[#8a8f98] hover:text-white"
            >
              <span>{showBriefMoreDetails ? 'Hide details' : 'More company details'}</span>
              {showBriefMoreDetails ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
            </button>
          </div>
        </div>
      </div>

      {showBriefMoreDetails && (
        <div className="border-t border-white/[0.08] p-6 bg-white/[0.015] space-y-6">
          <div className="flex items-center justify-between pb-3 border-b border-white/[0.06]">
            <div className="flex items-center gap-2">
              <Building className="w-4 h-4 text-[#5e6ad2]" />
              <h3 className="text-sm font-medium text-white">Company Overview</h3>
            </div>
            {briefData.website && (
              <a
                href={briefData.website}
                target="_blank"
                rel="noopener noreferrer"
                className="text-xs font-mono text-[#5e6ad2] hover:text-[#7b85e0] flex items-center gap-1.5"
              >
                <Globe className="w-3.5 h-3.5" />
                <span>{briefData.website.replace(/^https?:\/\//, '').replace(/\/$/, '')}</span>
                <ExternalLink className="w-3 h-3" />
              </a>
            )}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-3">
            <div className="border border-white/[0.06] rounded p-3 bg-white/[0.01]">
              <div className="text-[10px] font-mono text-[#8a8f98] uppercase">Company Name</div>
              <div className="text-sm font-medium text-white mt-1">{briefData.company_details?.name || briefData.name}</div>
            </div>

            <div className="border border-white/[0.06] rounded p-3 bg-white/[0.01]">
              <div className="text-[10px] font-mono text-[#8a8f98] uppercase">Started in</div>
              <div className="text-sm font-medium text-white mt-1">{briefData.company_details?.started_in || 'Undisclosed'}</div>
            </div>

            <div className="border border-white/[0.06] rounded p-3 bg-white/[0.01]">
              <div className="text-[10px] font-mono text-[#8a8f98] uppercase">Investment &amp; Funding</div>
              <div className="text-xs font-medium text-white mt-1 leading-snug">{briefData.company_details?.investment || 'Undisclosed'}</div>
            </div>

            <div className="border border-white/[0.06] rounded p-3 bg-white/[0.01]">
              <div className="text-[10px] font-mono text-[#8a8f98] uppercase">Growth &amp; Scale</div>
              <div className="text-xs font-medium text-white mt-1 leading-snug">{briefData.company_details?.growth || 'Active engineering team'}</div>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div className="border border-white/[0.06] rounded p-3 bg-white/[0.01] space-y-1">
              <div className="text-[10px] font-mono text-[#8a8f98] uppercase">Current Project</div>
              <p className="text-xs text-[#c2c6cf] leading-relaxed">
                {briefData.company_details?.current_project || briefData.one_liner}
              </p>
            </div>

            <div className="border border-white/[0.06] rounded p-3 bg-white/[0.01] space-y-1">
              <div className="text-[10px] font-mono text-[#8a8f98] uppercase">Lead Investors</div>
              <p className="text-xs text-[#c2c6cf] leading-relaxed">
                {briefData.company_details?.lead_investors || 'Undisclosed'}
              </p>
            </div>
          </div>

          <div className="border border-white/[0.06] rounded p-3.5 bg-white/[0.01] flex items-center justify-between flex-wrap gap-2">
            <div>
              <div className="text-[10px] font-mono text-[#8a8f98] uppercase">Founders &amp; Leadership</div>
              <div className="text-xs font-medium text-white mt-0.5">
                {briefData.company_details?.founders || (briefData.founder ? `${briefData.founder.name} (${briefData.founder.role})` : 'Founder details indexed')}
              </div>
            </div>
            <div className="flex items-center gap-2">
              {briefData.founder?.linkedin && (
                <a
                  href={briefData.founder.linkedin}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-xs font-mono text-[#5e6ad2] hover:text-[#7b85e0] px-2 py-1 bg-white/[0.03] border border-white/[0.06] rounded flex items-center gap-1"
                >
                  <span>LinkedIn</span>
                  <ExternalLink className="w-2.5 h-2.5" />
                </a>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
