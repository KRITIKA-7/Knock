'use client';

import React, { useState } from 'react';
import {
  Copy,
  ExternalLink,
  Eye,
  Mail,
  RefreshCw,
  Send,
  ShieldCheck,
  Unlock,
} from 'lucide-react';

interface KnocksOutreachTabProps {
  unlockedList: any[];
  unlockedData: any;
  outreachSubject: string;
  setOutreachSubject: (v: string) => void;
  outreachDraft: string;
  setOutreachDraft: (v: string) => void;
  savingDraft: boolean;
  draftNotice: string | null;
  setDraftNotice: (v: string | null) => void;
  proofCard: any;
  generatingCard: boolean;
  copiedLink: boolean;
  setCopiedLink: (v: boolean) => void;
  copiedEmail: boolean;
  setCopiedEmail: (v: boolean) => void;
  onSelectUnlocked: (item: any) => void;
  onBrowseStartups: () => void;
  onSaveDraft: () => void;
  onGenerateProofCard: () => void;
  onRevokeProofCard: () => void;
}

export function KnocksOutreachTab({
  unlockedList,
  unlockedData,
  outreachSubject,
  setOutreachSubject,
  outreachDraft,
  setOutreachDraft,
  savingDraft,
  draftNotice,
  setDraftNotice,
  proofCard,
  generatingCard,
  copiedLink,
  setCopiedLink,
  copiedEmail,
  setCopiedEmail,
  onSelectUnlocked,
  onBrowseStartups,
  onSaveDraft,
  onGenerateProofCard,
  onRevokeProofCard,
}: KnocksOutreachTabProps) {
  const [viewMode, setViewMode] = useState<'compose' | 'founder_preview'>('compose');
  const preview = unlockedData?.founder_inbox_preview;
  const proofUrl = proofCard ? `${typeof window !== 'undefined' ? window.location.origin : ''}/proof/${proofCard.token}` : '[Proof Card link]';
  const renderedDraft = outreachDraft.replace('[Proof Card link]', proofUrl);

  return (
    <div className="space-y-5">
      {unlockedList.length > 0 && (
        <div className="linear-card p-4 space-y-2.5 text-left">
          <div className="flex items-center justify-between">
            <span className="text-xs font-mono text-[#8a8f98] uppercase tracking-wider">
              Your Unlocked Startups ({unlockedList.length})
            </span>
            <button type="button" onClick={onBrowseStartups} className="text-xs text-[#5e6ad2] hover:underline">
              + Browse Startups
            </button>
          </div>
          <div className="flex flex-wrap gap-2">
            {unlockedList.map((u) => {
              const isSelected = unlockedData?.startup_slug === u.startup_slug;
              return (
                <button
                  key={u.startup_slug}
                  type="button"
                  onClick={() => onSelectUnlocked(u)}
                  className={`text-xs px-3 py-1.5 rounded border transition-colors ${
                    isSelected
                      ? 'bg-[#5e6ad2]/20 border-[#5e6ad2] text-white font-medium'
                      : 'bg-white/[0.02] border-white/[0.08] text-[#8a8f98] hover:text-white'
                  }`}
                >
                  {u.startup_name || u.startup_slug}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {unlockedData ? (
        <div className="linear-card p-6 sm:p-8 space-y-6 text-left">
          <div className="flex items-center justify-between pb-4 border-b border-white/[0.08] flex-wrap gap-3">
            <div>
              <h2 className="text-lg font-medium text-white flex items-center gap-2">
                <Unlock className="w-5 h-5 text-emerald-400" />
                {unlockedData.startup_name || unlockedData.startup_slug} · Founder Unlocked
              </h2>
              <p className="text-sm text-[#8a8f98] mt-0.5">
                Verified via your GitHub code ownership and startup fit filters.
              </p>
            </div>

            <div className="flex items-center gap-1.5 bg-white/[0.03] p-1 rounded border border-white/[0.08]">
              <button
                type="button"
                onClick={() => setViewMode('compose')}
                className={`text-xs px-2.5 py-1 rounded transition-colors ${
                  viewMode === 'compose' ? 'bg-[#5e6ad2] text-white font-medium' : 'text-[#8a8f98] hover:text-white'
                }`}
              >
                Compose
              </button>
              <button
                type="button"
                onClick={() => setViewMode('founder_preview')}
                className={`text-xs px-2.5 py-1 rounded flex items-center gap-1 transition-colors ${
                  viewMode === 'founder_preview' ? 'bg-[#5e6ad2] text-white font-medium' : 'text-[#8a8f98] hover:text-white'
                }`}
              >
                <Eye className="w-3 h-3" />
                <span>Founder View</span>
              </button>
            </div>
          </div>

          {/* Founder Contact Block */}
          <div className="border border-white/[0.06] rounded p-5 bg-white/[0.02] flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div className="space-y-1">
              <div className="text-xs font-mono text-[#8a8f98] uppercase tracking-wider">Founder Contact</div>
              <div className="text-sm text-white font-medium">
                {unlockedData.founder?.name || 'Founder'} · {unlockedData.founder?.role || unlockedData.founder?.title || 'Co-Founder'}
              </div>
              <div className="text-sm font-mono text-[#5e6ad2] flex items-center gap-2">
                <Mail className="w-3.5 h-3.5" />
                <span>{unlockedData.founder?.email || unlockedData.founder?.contact || 'Via Official Website / LinkedIn'}</span>
              </div>
            </div>
            <div className="flex items-center gap-2 flex-wrap">
              {(unlockedData.founder?.email || unlockedData.founder?.contact) && (
                <button
                  type="button"
                  onClick={() => {
                    navigator.clipboard.writeText(unlockedData.founder?.email || unlockedData.founder?.contact);
                    setCopiedEmail(true);
                    setTimeout(() => setCopiedEmail(false), 2000);
                  }}
                  className="btn-secondary text-xs h-8 px-3 flex items-center gap-1.5"
                >
                  <Copy className="w-3.5 h-3.5" />
                  <span>{copiedEmail ? 'Copied Email' : 'Copy Email'}</span>
                </button>
              )}
              {(unlockedData.website || unlockedData.founder?.website) && (
                <a
                  href={unlockedData.website || unlockedData.founder?.website}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn-secondary text-xs h-8 px-3 flex items-center gap-1"
                >
                  <span>Website</span>
                  <ExternalLink className="w-3 h-3" />
                </a>
              )}
              {unlockedData.founder?.linkedin && (
                <a
                  href={unlockedData.founder.linkedin}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn-secondary text-xs h-8 px-3 flex items-center gap-1"
                >
                  <span>LinkedIn</span>
                  <ExternalLink className="w-3 h-3" />
                </a>
              )}
            </div>
          </div>

          {viewMode === 'founder_preview' ? (
            <div className="border border-emerald-500/25 rounded p-5 bg-emerald-500/[0.03] space-y-4">
              <div className="flex items-center justify-between flex-wrap gap-2">
                <div className="flex items-center gap-2 text-xs font-mono text-emerald-400">
                  <ShieldCheck className="w-4 h-4" />
                  <span>{preview?.verification_badge || 'Verified by Public GitHub Code'}</span>
                </div>
                <span className="text-[11px] font-mono text-[#8a8f98]">
                  To: {preview?.recipient_name || unlockedData.founder?.name || 'Founder'}
                </span>
              </div>

              {preview?.filter_badges && preview.filter_badges.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {preview.filter_badges.map((b: string, i: number) => (
                    <span key={i} className="text-[11px] font-mono px-2 py-0.5 rounded bg-black/40 border border-white/[0.08] text-[#c2c6cf]">
                      ✓ {b}
                    </span>
                  ))}
                </div>
              )}

              <div className="border border-white/[0.08] rounded p-4 bg-black/50 space-y-2">
                <div className="text-xs font-mono text-[#8a8f98]">
                  Subject: <span className="text-white">{outreachSubject || preview?.subject}</span>
                </div>
                <p className="text-sm text-[#e5e7eb] leading-relaxed whitespace-pre-wrap">{renderedDraft}</p>
              </div>

              {preview?.verified_highlights && preview.verified_highlights.length > 0 && (
                <div className="space-y-2">
                  <div className="text-[11px] font-mono text-[#8a8f98] uppercase tracking-wider">
                    Verified Evidence Attached for Founder
                  </div>
                  {preview.verified_highlights.map((h: any, idx: number) => (
                    <div key={idx} className="text-xs border border-white/[0.06] rounded p-3 bg-black/30 space-y-1">
                      <div className="flex items-center justify-between">
                        <span className="font-medium text-white">{h.project_name}</span>
                        <span className="font-mono text-[10px] text-emerald-400">{h.strength}</span>
                      </div>
                      <div className="text-[#c2c6cf]">{h.claim_text}</div>
                      {h.code_refs && h.code_refs.length > 0 && (
                        <div className="font-mono text-[11px] text-[#8a8f98]">
                          Files: {h.code_refs.join(', ')}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-3">
              <div className="flex items-center justify-between text-sm">
                <span className="font-medium text-white">Grounded Outreach Message</span>
                <span className="text-xs font-mono text-[#8a8f98]">
                  {outreachDraft.trim().split(/\s+/).filter(Boolean).length} / 99 words
                </span>
              </div>

              <div>
                <label className="text-[11px] font-mono text-[#8a8f98] uppercase block mb-1">Subject</label>
                <input
                  type="text"
                  value={outreachSubject}
                  onChange={(e) => setOutreachSubject(e.target.value)}
                  className="w-full bg-black/40 border border-white/10 rounded px-3 py-2 text-sm text-white focus:border-[#5e6ad2] focus:outline-none"
                />
              </div>

              <div>
                <label className="text-[11px] font-mono text-[#8a8f98] uppercase block mb-1">Message Body</label>
                <textarea
                  rows={5}
                  value={outreachDraft}
                  onChange={(e) => setOutreachDraft(e.target.value)}
                  className="w-full bg-black/40 border border-white/10 rounded p-3 text-sm text-white focus:border-[#5e6ad2] focus:outline-none"
                />
              </div>

              {draftNotice && (
                <div className="text-xs font-mono text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 rounded px-3 py-2">
                  {draftNotice}
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  {(unlockedData.founder?.email || unlockedData.founder?.contact) && (
                    <button
                      type="button"
                      onClick={() => {
                        const recipient = unlockedData.founder?.email || unlockedData.founder?.contact || '';
                        if (!recipient) return;
                        window.open(
                          `mailto:${encodeURIComponent(recipient)}?subject=${encodeURIComponent(outreachSubject)}&body=${encodeURIComponent(renderedDraft)}`,
                          '_blank'
                        );
                      }}
                      className="btn-primary text-xs h-8 px-3.5 flex items-center gap-1.5"
                    >
                      <Send className="w-3.5 h-3.5" />
                      <span>Open in Mail App</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      navigator.clipboard.writeText(`Subject: ${outreachSubject}\n\n${renderedDraft}`);
                      setDraftNotice('Subject + message copied to clipboard.');
                    }}
                    className="btn-secondary text-xs h-8 px-3.5 flex items-center gap-1.5"
                  >
                    <Copy className="w-3.5 h-3.5" />
                    <span>Copy Message</span>
                  </button>
                </div>

                <button
                  type="button"
                  disabled={savingDraft || !unlockedData.session_id}
                  onClick={onSaveDraft}
                  className="btn-secondary text-xs h-8 px-3.5"
                >
                  {savingDraft ? 'Saving...' : 'Save Draft'}
                </button>
              </div>
            </div>
          )}

          {/* Shareable Proof Card */}
          <div className="pt-5 border-t border-white/[0.08] space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-sm font-medium text-white">Verified Proof Card</span>
              <span className="text-[11px] text-[#8a8f98]">Shareable public code verification snapshot</span>
            </div>
            {proofCard ? (
              <div className="border border-white/[0.08] rounded p-4 bg-black/40 space-y-3">
                <div className="flex items-center justify-between text-sm flex-wrap gap-2">
                  <span className="font-mono text-[#8a8f98] text-xs">Token: {proofCard.token?.slice(0, 16)}...</span>
                  <div className="flex items-center gap-2">
                    <a
                      href={`/proof/${proofCard.token}`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="btn-secondary text-xs h-7 px-2.5 flex items-center gap-1"
                    >
                      <span>Open Card</span>
                      <ExternalLink className="w-3 h-3" />
                    </a>
                    <button
                      type="button"
                      onClick={() => {
                        navigator.clipboard.writeText(`${window.location.origin}/proof/${proofCard.token}`);
                        setCopiedLink(true);
                        setTimeout(() => setCopiedLink(false), 2000);
                      }}
                      className="btn-secondary text-xs h-7 px-2.5"
                    >
                      {copiedLink ? 'Copied' : 'Copy Link'}
                    </button>
                    <button
                      type="button"
                      onClick={onRevokeProofCard}
                      className="text-xs text-red-400 hover:underline px-2"
                    >
                      Revoke Card
                    </button>
                  </div>
                </div>
                <div className="text-xs text-[#8a8f98]">
                  Proof Card live at <span className="font-mono text-white">/proof/{proofCard.token}</span>
                </div>
              </div>
            ) : (
              <button
                type="button"
                disabled={generatingCard}
                onClick={onGenerateProofCard}
                className="btn-secondary text-xs h-8 px-3.5 flex items-center gap-1.5"
              >
                {generatingCard && <RefreshCw className="w-3.5 h-3.5 animate-spin" />}
                <span>{generatingCard ? 'Generating Proof Card...' : 'Generate Shareable Proof Card'}</span>
              </button>
            )}
          </div>
        </div>
      ) : (
        <div className="border border-white/[0.08] rounded bg-[#0f1013] p-8 text-center space-y-3">
          <div className="text-sm font-medium text-white">No Knocked Startups Yet</div>
          <p className="text-xs text-[#8a8f98] max-w-md mx-auto leading-relaxed">
            Filter startups by domain, tech stack, stage, or eligibility, and knock directly using your verified GitHub code—no timed assessment required.
          </p>
          <button type="button" onClick={onBrowseStartups} className="btn-primary text-xs h-8 px-4">
            Browse Eligible Startups
          </button>
        </div>
      )}
    </div>
  );
}
