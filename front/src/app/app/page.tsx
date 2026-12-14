'use client';

import React, { useState, useEffect, useRef } from 'react';
import Link from 'next/link';
import {
  FileText,
  Building,
  CheckCircle2,
  Settings as SettingsIcon,
  ChevronRight,
  ChevronDown,
  AlertCircle,
  Copy,
  Check,
  RefreshCw,
  ExternalLink,
  Shield,
  Trash2,
  Lock,
  Unlock,
  UploadCloud,
  FileCheck,
  GitBranch,
  Sparkles,
  HelpCircle,
  Info,
  ShieldAlert,
  ShieldCheck,
  User,
  Send,
} from 'lucide-react';
import { FilterOptions, StartupDiscoveryList } from '@/components/StartupDiscoveryList';
import { StartupBriefPanel } from '@/components/StartupBriefPanel';
import { KnocksOutreachTab } from '@/components/KnocksOutreachTab';

interface DomainItem {
  slug: string;
  name: string;
}

// Friendly error helper: Never show raw model names, map 503 to friendly retry
function formatFriendlyError(err: any): string {
  let msg = '';
  if (typeof err === 'string') {
    msg = err;
  } else if (Array.isArray(err?.detail)) {
    msg = err.detail.map((e: any) => e.msg || e.message || JSON.stringify(e)).join('; ');
  } else if (Array.isArray(err)) {
    msg = err.map((e: any) => e.msg || e.message || JSON.stringify(e)).join('; ');
  } else if (err?.message && err.message !== '[object Object]') {
    msg = err.message;
  } else if (typeof err?.detail === 'string') {
    msg = err.detail;
  } else if (typeof err?.detail === 'object' && err?.detail !== null) {
    msg = JSON.stringify(err.detail);
  } else {
    msg = 'An unexpected error occurred.';
  }

  const low = String(msg).toLowerCase();
  if (low.includes('503') || low.includes('unavailable') || low.includes('quota') || low.includes('overloaded') || low.includes('resource_exhausted')) {
    return 'The verification service is momentarily busy. Please click retry in a few moments.';
  }
  if (low.includes('different_account') && low.includes('claimed_emails')) {
    return 'Please provide the email address associated with your GitHub commits for this repository.';
  }
  // Strip any model names like gemini-*, gpt-*, claude-*
  const clean = msg.replace(/gemini-[a-zA-Z0-9.-]+/gi, 'engine').replace(/gpt-[a-zA-Z0-9.-]+/gi, 'engine');
  return clean;
}

export default function AppEntry() {
  // Mount state to prevent browser extension SSR hydration mismatches
  const [mounted, setMounted] = useState(false);

  // Navigation tabs
  const [activeTab, setActiveTab] = useState<'report' | 'startups' | 'tests' | 'settings'>('report');

  // Candidate and auth state
  const [candidate, setCandidate] = useState<any>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [authError, setAuthError] = useState<string | null>(null);

  // Notice state
  const [noticeRequired, setNoticeRequired] = useState(false);
  const [noticeOptional, setNoticeOptional] = useState(false);
  const [noticeSubmitting, setNoticeSubmitting] = useState(false);

  // Upload state
  const [resumeFile, setResumeFile] = useState<File | null>(null);
  const [availableDomains, setAvailableDomains] = useState<DomainItem[]>([]);
  const [selectedDomains, setSelectedDomains] = useState<string[]>([]);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);

  // Analysis state
  const [analysisData, setAnalysisData] = useState<any>(null);
  const [analysisPolling, setAnalysisPolling] = useState(false);

  // Startups & Brief state
  const [startupsList, setStartupsList] = useState<any[]>([]);
  const [filterOptions, setFilterOptions] = useState<FilterOptions>({
    domains: [],
    tech_stacks: [],
    stages: [],
    founded_eras: [],
  });
  const [searchQuery, setSearchQuery] = useState('');
  const [filterDomain, setFilterDomain] = useState('all');
  const [filterTech, setFilterTech] = useState('all');
  const [filterStage, setFilterStage] = useState('all');
  const [filterEra, setFilterEra] = useState('all');
  const [filterEligibility, setFilterEligibility] = useState<'all' | 'eligible' | 'unlocked'>('all');
  const [selectedStartupSlug, setSelectedStartupSlug] = useState<string | null>(null);
  const [briefData, setBriefData] = useState<any>(null);
  const [briefLoading, setBriefLoading] = useState(false);
  const [knocking, setKnocking] = useState(false);
  const [knockCustomNote, setKnockCustomNote] = useState('');
  const [sessionError, setSessionError] = useState<{ summary: string; detail?: string } | null>(null);
  const [showSessionErrorDetails, setShowSessionErrorDetails] = useState(false);
  const [showBriefMoreDetails, setShowBriefMoreDetails] = useState(false);

  // Unlocked / Knock & Outreach state (Zero timed quiz required)
  const [unlockedList, setUnlockedList] = useState<any[]>([]);
  const [unlockedData, setUnlockedData] = useState<any>(null);
  const [outreachSubject, setOutreachSubject] = useState<string>('');
  const [outreachDraft, setOutreachDraft] = useState<string>('');
  const [savingDraft, setSavingDraft] = useState(false);
  const [draftNotice, setDraftNotice] = useState<string | null>(null);
  const [proofCard, setProofCard] = useState<any>(null);
  const [generatingCard, setGeneratingCard] = useState(false);
  const [copiedLink, setCopiedLink] = useState(false);
  const [copiedEmail, setCopiedEmail] = useState(false);

  // Toast feedback state (replaces native browser alert popups)
  const [toastBanner, setToastBanner] = useState<{ type: 'success' | 'error'; message: string } | null>(null);
  const showToast = (type: 'success' | 'error', message: string) => {
    setToastBanner({ type, message });
    setTimeout(() => {
      setToastBanner((prev) => (prev?.message === message ? null : prev));
    }, 4500);
  };

  // Report state
  const [expandedClaims, setExpandedClaims] = useState<Record<string, boolean>>({});
  const [collapsedProjects, setCollapsedProjects] = useState<Record<string, boolean>>({});
  const [expandedBackedClaims, setExpandedBackedClaims] = useState<Record<string, boolean>>({});
  const [expandedNumericClaims, setExpandedNumericClaims] = useState<Record<string, boolean>>({});
  const [expandedEmployerClaims, setExpandedEmployerClaims] = useState<Record<string, boolean>>({});
  const [activeDisputeKey, setActiveDisputeKey] = useState<string | null>(null);
  const [disputeCategory, setDisputeCategory] = useState<string>('PRIVATE_REPO');
  const [disputeExplanation, setDisputeExplanation] = useState('');
  const [disputeClaimedEmail, setDisputeClaimedEmail] = useState('');
  const [disputeSubmitting, setDisputeSubmitting] = useState(false);

  // Settings state
  const [settingsStatus, setSettingsStatus] = useState<string | null>(null);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [deleteInputText, setDeleteInputText] = useState('');

  // 1. Check Auth & Load Initial Data
  const loadAuthAndState = async () => {
    try {
      setAuthLoading(true);
      setAuthError(null);

      // Load domains list
      try {
        const dRes = await fetch('/domains');
        if (dRes.ok) {
          const dData = await dRes.json();
          const raw = dData.domains || [];
          const normalized: DomainItem[] = raw.map((d: any) =>
            typeof d === 'string'
              ? { slug: d, name: d }
              : { slug: d.slug || String(d), name: d.name || d.slug || String(d) }
          );
          setAvailableDomains(normalized);
        }
      } catch {
        // Fallback default domain chips
        setAvailableDomains([
          { slug: 'applied-ml-vision', name: 'Applied ML & Computer Vision' },
          { slug: 'distributed-backend', name: 'Distributed Backend & APIs' },
          { slug: 'local-first-dev-infra', name: 'Local-First Sync & Dev Infra' },
          { slug: 'data-infra', name: 'Data Infrastructure' },
          { slug: 'fintech-saas', name: 'FinTech & B2B SaaS' },
          { slug: 'devtools-dx', name: 'Developer Tooling' },
        ]);
      }

      const res = await fetch('/auth/me');
      if (res.status === 401) {
        setCandidate(null);
        setAuthLoading(false);
        return;
      }
      if (!res.ok) {
        throw new Error('Could not fetch candidate profile.');
      }
      const cand = await res.json();
      setCandidate(cand);
      if (cand.interest_domains && cand.interest_domains.length > 0) {
        setSelectedDomains(cand.interest_domains);
      }

      // If notice accepted, check analysis status
      if (cand.processing_notice_accepted) {
        await loadAnalysis(cand.id);
      }
    } catch (err: any) {
      setAuthError(formatFriendlyError(err));
    } finally {
      setAuthLoading(false);
    }
  };

  useEffect(() => {
    setMounted(true);
    loadAuthAndState();
  }, []);

  // Poll analysis if in progress
  useEffect(() => {
    let timer: any;
    if (candidate && analysisPolling) {
      timer = setInterval(async () => {
        try {
          const res = await fetch(`/candidates/${candidate.id}/analysis`);
          if (res.ok) {
            const data = await res.json();
            setAnalysisData(data);
            if (data.status === 'completed' || data.status === 'done' || data.status === 'failed') {
              setAnalysisPolling(false);
              if (data.status === 'completed' || data.status === 'done') {
                loadStartups(candidate.id);
                loadUnlocks(candidate.id);
              }
            }
          }
        } catch {
          // Keep polling
        }
      }, 2500);
    }
    return () => clearInterval(timer);
  }, [candidate, analysisPolling]);

  const loadAnalysis = async (candidateId: string) => {
    try {
      const res = await fetch(`/candidates/${candidateId}/analysis`);
      if (res.ok) {
        const data = await res.json();
        setAnalysisData(data);
        if (data.status === 'running' || data.status === 'pending' || data.status === 'queued') {
          setAnalysisPolling(true);
        } else if (data.status === 'completed' || data.status === 'done') {
          loadStartups(candidateId);
          loadUnlocks(candidateId);
        }
      }
    } catch {
      // Quiet error
    }
  };

  const loadStartups = async (candidateId: string) => {
    try {
      const res = await fetch(`/candidates/${candidateId}/startups`);
      if (res.ok) {
        const data = await res.json();
        setStartupsList(data.startups || data.items || (Array.isArray(data) ? data : []));
        if (data.filter_options) {
          setFilterOptions({
            domains: data.filter_options.domains || [],
            tech_stacks: data.filter_options.tech_stacks || [],
            stages: data.filter_options.stages || [],
            founded_eras: data.filter_options.founded_eras || [],
          });
        }
      } else {
        setStartupsList([]);
      }
    } catch {
      setStartupsList([]);
    }
  };

  const loadUnlocks = async (candidateId: string) => {
    try {
      const res = await fetch(`/candidates/${candidateId}/unlocks`);
      if (res.ok) {
        const data = await res.json();
        const list = data.unlocks || [];
        setUnlockedList(list);
        if (!unlockedData && list.length > 0) {
          const first = list[0];
          setUnlockedData(first);
          setOutreachSubject(first.outreach_draft?.subject || `${first.startup_name || first.startup_slug}: verified code proof`);
          setOutreachDraft(first.outreach_draft?.draft_text || '');
          setProofCard(first.proof_card || null);
        }
      }
    } catch {
      // Quiet fallback
    }
  };

  // Step 1: Submit Notice Consent
  const submitNotice = async () => {
    if (!noticeRequired || !candidate) return;
    try {
      setNoticeSubmitting(true);
      const res = await fetch(`/candidates/${candidate.id}/consent`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          processing_notice_accepted: true,
          notice_version: '2026-11-v1',
          data_consent: noticeOptional,
        }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || 'Failed to record consent.');
      }
      const updated = await res.json();
      setCandidate((prev: any) => ({ ...prev, ...updated, processing_notice_accepted: true }));
    } catch (err: any) {
      showToast('error', formatFriendlyError(err));
    } finally {
      setNoticeSubmitting(false);
    }
  };

  // Step 2: Submit Upload Resume & Interests
  const handleDomainToggle = (dom: string) => {
    if (selectedDomains.includes(dom)) {
      setSelectedDomains(selectedDomains.filter((d) => d !== dom));
    } else {
      if (selectedDomains.length < 3) {
        setSelectedDomains([...selectedDomains, dom]);
      }
    }
  };

  const submitResumeUpload = async () => {
    if (!resumeFile || !candidate) return;
    if (resumeFile.size > 5 * 1024 * 1024) {
      setUploadError('File size exceeds the 5 MB limit. Please select a smaller PDF.');
      return;
    }
    try {
      setUploading(true);
      setUploadError(null);

      // Save interests first if selected (skip rescoring old report since analyze runs next)
      if (selectedDomains.length > 0) {
        await fetch(`/candidates/${candidate.id}/interests?skip_rescore=true`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ interest_domains: selectedDomains }),
        }).catch(() => {});
      }

      const formData = new FormData();
      formData.append('file', resumeFile);

      // Upload file directly to candidate analyze endpoint
      const analyzeRes = await fetch(`/candidates/${candidate.id}/analyze`, {
        method: 'POST',
        body: formData,
      });

      if (!analyzeRes.ok) {
        const d = await analyzeRes.json().catch(() => ({}));
        throw new Error(d.detail || 'Failed to start verification analysis.');
      }

      setCandidate((prev: any) => ({ ...prev, analysis_status: 'running' }));
      setAnalysisPolling(true);
    } catch (err: any) {
      setResumeFile(null);
      setUploadError(formatFriendlyError(err));
      setAnalysisPolling(false);
      setAnalysisData(null);
      setCandidate((prev: any) => ({ ...prev, analysis_status: 'not_started' }));
    } finally {
      setUploading(false);
    }
  };

  const handleRetryAnalysis = async () => {
    if (!candidate) return;
    try {
      setAnalysisPolling(true);
      setCandidate((prev: any) => ({
        ...prev,
        analysis_status: 'running',
        analysis_error: null,
        failing_stage: null,
      }));
      setAnalysisData({
        status: 'running',
        failing_stage: null,
        error: null,
      });

      let res: Response;
      if (resumeFile) {
        const formData = new FormData();
        formData.append('file', resumeFile);
        res = await fetch(`/candidates/${candidate.id}/analyze`, {
          method: 'POST',
          body: formData,
        });
      } else {
        res = await fetch(`/candidates/${candidate.id}/analyze`, {
          method: 'POST',
        });
      }

      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new Error(d.detail || 'Could not restart analysis.');
      }
    } catch (err: any) {
      showToast('error', formatFriendlyError(err));
      setAnalysisPolling(false);
      await loadAnalysis(candidate.id);
    }
  };

  // Brief loading
  const handleViewBrief = async (slug: string) => {
    try {
      setSelectedStartupSlug(slug);
      setSessionError(null);
      setKnockCustomNote('');
      setBriefLoading(true);
      let detailData: any = null;
      if (candidate) {
        try {
          const dRes = await fetch(`/candidates/${candidate.id}/startups/${slug}`);
          if (dRes.ok) {
            detailData = await dRes.json();
          }
        } catch {}
      }

      const s = startupsList.find((item) => item.startup_slug === slug);
      const cd = detailData?.company_details;
      setBriefData({
        name: cd?.name || detailData?.name || s?.name || slug,
        one_liner: cd?.one_liner || detailData?.one_liner || s?.one_liner || '',
        domain: cd?.domain || detailData?.domain || s?.domain || '',
        domain_name: cd?.domain_name || detailData?.domain_name || '',
        domain_description: cd?.domain_description || '',
        adjacent_domains: cd?.adjacent_domains || [],
        tech_stack: cd?.tech_stack || detailData?.tech_stack || s?.tech_stack || [],
        hard_problems: cd?.hard_problems || detailData?.hard_problems || [],
        founder: cd?.founder || detailData?.founder || null,
        website: cd?.website || detailData?.website || null,
        scraped_title: cd?.scraped_title || null,
        scraped_desc: cd?.scraped_desc || null,
        company_details: cd || detailData?.company_details || null,
        detail: detailData,
        matches: detailData?.matches || [],
        gaps: detailData?.gaps || [],
      });
    } catch (err: any) {
      setSessionError({
        summary: 'Could not load startup brief.',
        detail: formatFriendlyError(err),
      });
    } finally {
      setBriefLoading(false);
    }
  };

  const applyUnlockedPayload = (uData: any) => {
    setUnlockedData(uData);
    setOutreachSubject(
      uData?.outreach_draft?.subject ||
        `${uData?.startup_name || uData?.startup_slug || 'Startup'}: verified code proof`
    );
    setOutreachDraft(uData?.outreach_draft?.draft_text || '');
    setProofCard(uData?.proof_card || null);
    setDraftNotice(null);
  };

  // Direct Filter-Gated Knock (Zero Test Required)
  const handleDirectKnock = async (startupSlug: string) => {
    if (!candidate || knocking) return;
    try {
      setKnocking(true);
      setSessionError(null);
      const res = await fetch(`/candidates/${candidate.id}/startups/${startupSlug}/knock`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          custom_note: knockCustomNote.trim() || null,
        }),
      });

      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        const rawDetail = Array.isArray(d.detail)
          ? d.detail.map((item: any) => item.msg || item.message || JSON.stringify(item)).join('; ')
          : d.detail || 'Could not complete Knock.';
        throw new Error(rawDetail);
      }

      const uData = await res.json();
      applyUnlockedPayload(uData);
      setKnockCustomNote('');
      await Promise.all([loadStartups(candidate.id), loadUnlocks(candidate.id)]);
      setActiveTab('tests');
    } catch (err: any) {
      setSessionError({
        summary: 'Knock blocked by eligibility filter.',
        detail: formatFriendlyError(err),
      });
      setShowSessionErrorDetails(true);
    } finally {
      setKnocking(false);
    }
  };

  const handleSaveOutreachDraft = async () => {
    if (!unlockedData?.session_id) return;
    try {
      setSavingDraft(true);
      setDraftNotice(null);
      const res = await fetch(`/sessions/${unlockedData.session_id}/outreach-draft`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          subject: outreachSubject.trim() || `${unlockedData.startup_name || unlockedData.startup_slug}: verified code proof`,
          draft_text: outreachDraft,
        }),
      });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        const rawDetail = Array.isArray(d.detail)
          ? d.detail.map((item: any) => item.msg || item.message || JSON.stringify(item)).join('; ')
          : d.detail || 'Failed to save draft.';
        throw new Error(rawDetail);
      }
      const saved = await res.json();
      setOutreachSubject(saved.subject || outreachSubject);
      setOutreachDraft(saved.draft_text || outreachDraft);
      setDraftNotice('Draft saved.');
      if (candidate) loadUnlocks(candidate.id);
    } catch (err: any) {
      setDraftNotice(formatFriendlyError(err));
    } finally {
      setSavingDraft(false);
    }
  };

  const handleGenerateProofCard = async () => {
    if (!candidate || !unlockedData?.session_id || generatingCard) return;
    try {
      setGeneratingCard(true);
      setDraftNotice(null);
      const prevRes = await fetch(`/candidates/${candidate.id}/proof-cards`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: unlockedData.session_id,
          approve: false,
        }),
      });
      if (!prevRes.ok) {
        const d = await prevRes.json().catch(() => ({}));
        throw new Error(d.detail || 'Could not preview proof card.');
      }
      const prevData = await prevRes.json();

      const appRes = await fetch(`/candidates/${candidate.id}/proof-cards`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: unlockedData.session_id,
          approve: true,
          preview_digest: prevData.preview_digest,
        }),
      });
      if (!appRes.ok) {
        const d = await appRes.json().catch(() => ({}));
        throw new Error(d.detail || 'Could not create proof card.');
      }
      const created = await appRes.json();
      setProofCard(created);
      setDraftNotice('Proof card generated and ready to share.');
      loadUnlocks(candidate.id);
    } catch (err: any) {
      setDraftNotice(formatFriendlyError(err));
    } finally {
      setGeneratingCard(false);
    }
  };

  const handleRevokeProofCard = async () => {
    if (!proofCard || !candidate) return;
    try {
      await fetch(`/candidates/${candidate.id}/proof-cards/${proofCard.id}/revoke`, {
        method: 'POST',
      });
      setProofCard(null);
      setDraftNotice('Proof card revoked.');
      loadUnlocks(candidate.id);
    } catch (err: any) {
      setDraftNotice(formatFriendlyError(err));
    }
  };

  const handleSubmitDispute = async (projectName: string) => {
    if (!candidate || !disputeExplanation.trim()) return;
    try {
      setDisputeSubmitting(true);
      const payload: any = {
        project_name: projectName,
        category: disputeCategory,
        explanation: disputeExplanation.trim(),
        links: [],
        claimed_emails: disputeClaimedEmail.trim() ? [disputeClaimedEmail.trim()] : [],
      };
      const res = await fetch(`/candidates/${candidate.id}/disputes`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        const rawDetail = Array.isArray(d.detail)
          ? d.detail.map((item: any) => item.msg || item.message || JSON.stringify(item)).join('; ')
          : d.detail || 'Failed to submit dispute.';
        throw new Error(rawDetail);
      }

      showToast('success', 'Dispute submitted for review.');
      setActiveDisputeKey(null);
      setDisputeExplanation('');
      setDisputeClaimedEmail('');
      await loadAnalysis(candidate.id);
    } catch (err: any) {
      showToast('error', formatFriendlyError(err));
    } finally {
      setDisputeSubmitting(false);
    }
  };

  const handleWithdrawConsent = async () => {
    if (!candidate) return;
    try {
      const res = await fetch(`/candidates/${candidate.id}/consent`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ data_consent: false }),
      });
      if (res.ok) {
        setCandidate((prev: any) => ({ ...prev, data_consent: false }));
        setSettingsStatus('Data processing consent successfully withdrawn.');
      }
    } catch (err: any) {
      setSettingsStatus(formatFriendlyError(err));
    }
  };

  const handleDeleteAllData = async () => {
    if (!candidate || deleteInputText !== 'DELETE') return;
    try {
      const res = await fetch(`/candidates/${candidate.id}`, {
        method: 'DELETE',
      });
      if (res.ok) {
        showToast('success', 'All candidate records and verification data have been deleted.');
        window.location.href = '/';
      }
    } catch (err: any) {
      showToast('error', formatFriendlyError(err));
    }
  };

  // Determine current screen
  const isOnboarding =
    !candidate?.processing_notice_accepted ||
    !analysisData ||
    analysisData.status === 'not_started' ||
    analysisData.status === 'running' ||
    analysisData.status === 'pending' ||
    analysisData.status === 'queued' ||
    analysisData.status === 'failed';

  if (authLoading || !mounted) {
    return (
      <div className="min-h-screen bg-[#08090a] flex items-center justify-center p-4" suppressHydrationWarning>
        <div className="text-sm text-[#8a8f98] font-mono flex items-center gap-2.5" suppressHydrationWarning>
          <div className="w-4 h-4 rounded-full border-2 border-[#5e6ad2] border-t-transparent animate-spin" />
          Loading state...
        </div>
      </div>
    );
  }

  // Not logged in view
  if (!candidate) {
    return (
      <div className="min-h-screen bg-[#08090a] text-[#f7f8f8] flex flex-col font-sans" suppressHydrationWarning>
        <header className="h-14 border-b border-white/[0.08] px-6 flex items-center justify-between">
          <Link href="/" className="text-base font-semibold tracking-tight text-white">
            Knock
          </Link>
        </header>

        <main className="flex-1 flex items-center justify-center p-4">
          <div className="max-w-md w-full border border-white/[0.08] rounded bg-[#0f1013] p-8 text-center">
            <h2 className="text-lg font-medium text-white mb-2">Log in with GitHub</h2>
            <p className="text-sm text-[#8a8f98] mb-6 leading-relaxed">
              Knock verifies your public code commits directly against the technical claims on your resume. Your data is private to you and never shared with other candidates.
            </p>

            <a
              href="/auth/github/login"
              className="btn-primary w-full justify-center mb-4 text-sm"
            >
              Continue with GitHub
            </a>

            {authError && (
              <div className="mt-4 p-3 text-left bg-red-500/10 border border-red-500/20 rounded text-xs text-red-400">
                {authError}
              </div>
            )}
          </div>
        </main>
      </div>
    );
  }

  // ----------------------------------------------------
  // ONBOARDING FLOW: Notice -> Upload -> Analysis (Centered 1 column, NO sidebar)
  // ----------------------------------------------------
  if (isOnboarding) {
    const currentStep = !candidate.processing_notice_accepted ? 1 : !analysisData || analysisData.status === 'not_started' ? 2 : 3;

    return (
      <div className="min-h-screen bg-[#08090a] text-[#f7f8f8] flex flex-col font-sans" suppressHydrationWarning>
        {/* Top Minimal Bar */}
        <header className="h-14 border-b border-white/[0.08] px-6 flex items-center justify-between">
          <Link href="/" className="text-base font-semibold tracking-tight text-white">
            Knock
          </Link>
          <div className="text-sm text-[#8a8f98] font-mono">
            {candidate.github_username}
          </div>
        </header>

        <main className="flex-1 max-w-[640px] w-full mx-auto px-4 py-12 flex flex-col justify-start">
          {toastBanner && (
            <div
              className={`mb-4 px-4 py-2.5 rounded border text-xs flex items-center justify-between gap-3 ${
                toastBanner.type === 'error'
                  ? 'bg-red-500/10 border-red-500/30 text-red-300'
                  : 'bg-emerald-500/10 border-emerald-500/30 text-emerald-300'
              }`}
            >
              <span>{toastBanner.message}</span>
              <button type="button" onClick={() => setToastBanner(null)} className="text-current opacity-70 hover:opacity-100">
                ✕
              </button>
            </div>
          )}
          {/* Step Indicator */}
          <div className="flex items-center justify-between border-b border-white/[0.08] pb-4 mb-8 text-sm font-mono">
            <div className={`flex items-center gap-2 ${currentStep === 1 ? 'text-white' : currentStep > 1 ? 'text-[#8a8f98]' : 'text-[#62666d]'}`}>
              <span className={`w-6 h-6 rounded-full flex items-center justify-center text-xs font-semibold ${currentStep === 1 ? 'bg-[#5e6ad2] text-white' : 'border border-white/10'}`}>1</span>
              <span>Notice</span>
            </div>
            <div className="w-8 h-[1px] bg-white/[0.08]" />
            <div className={`flex items-center gap-2 ${currentStep === 2 ? 'text-white' : currentStep > 2 ? 'text-[#8a8f98]' : 'text-[#62666d]'}`}>
              <span className={`w-6 h-6 rounded-full flex items-center justify-center text-xs font-semibold ${currentStep === 2 ? 'bg-[#5e6ad2] text-white' : 'border border-white/10'}`}>2</span>
              <span>Upload</span>
            </div>
            <div className="w-8 h-[1px] bg-white/[0.08]" />
            <div className={`flex items-center gap-2 ${currentStep === 3 ? 'text-white' : 'text-[#62666d]'}`}>
              <span className={`w-6 h-6 rounded-full flex items-center justify-center text-xs font-semibold ${currentStep === 3 ? 'bg-[#5e6ad2] text-white' : 'border border-white/10'}`}>3</span>
              <span>Analysis</span>
            </div>
          </div>

          {/* SCREEN 1: Notice */}
          {currentStep === 1 && (
            <div className="linear-card p-6 sm:p-8 text-left">
              <h2 className="text-lg font-medium text-white mb-2">Data Processing &amp; Verification Notice</h2>
              <p className="text-sm text-[#8c919c] mb-6 leading-relaxed">
                Knock audits only public repository code and commits that you authored or contributed to. We verify claims against verbatim repository files without judging by pedigree, employer brand, or school.
              </p>

              <div className="space-y-4 mb-8">
                <label className="flex items-start gap-3 cursor-pointer select-none group">
                  <input
                    type="checkbox"
                    checked={noticeRequired}
                    onChange={(e) => setNoticeRequired(e.target.checked)}
                    className="mt-1 rounded border-white/20 bg-transparent text-[#5e6ad2] focus:ring-0 cursor-pointer"
                  />
                  <div className="text-sm">
                    <span className="text-white font-medium group-hover:text-[#5e6ad2] transition-colors">I agree to public code evaluation</span> <span className="text-[#8c919c]">(required)</span>
                    <p className="text-xs text-[#8c919c] mt-1">
                      Authorize Knock to parse your resume claims and inspect your public GitHub repository commit history.
                    </p>
                  </div>
                </label>

                <label className="flex items-start gap-3 cursor-pointer select-none group">
                  <input
                    type="checkbox"
                    checked={noticeOptional}
                    onChange={(e) => setNoticeOptional(e.target.checked)}
                    className="mt-1 rounded border-white/20 bg-transparent text-[#5e6ad2] focus:ring-0 cursor-pointer"
                  />
                  <div className="text-sm">
                    <span className="text-white font-medium group-hover:text-[#5e6ad2] transition-colors">Anonymized benchmark participation</span> <span className="text-[#8c919c]">(optional)</span>
                    <p className="text-xs text-[#8c919c] mt-1">
                      Allow aggregate verification metrics to help calibrate startup challenge difficulty.
                    </p>
                  </div>
                </label>
              </div>

              <div className="flex items-center justify-between pt-5 border-t border-white/[0.08]">
                <span className="text-xs font-mono text-[#8c919c]">Notice version: 2026-11-v1</span>
                <button
                  type="button"
                  disabled={!noticeRequired || noticeSubmitting}
                  onClick={submitNotice}
                  className="btn-primary"
                >
                  {noticeSubmitting ? 'Recording...' : 'Accept & Continue'}
                </button>
              </div>
            </div>
          )}

          {/* SCREEN 2: Upload */}
          {currentStep === 2 && (
            <div className="linear-card p-6 sm:p-8 text-left">
              <h2 className="text-lg font-medium text-white mb-2">Upload Resume &amp; Focus Domains</h2>
              <p className="text-sm text-[#8c919c] mb-6 leading-relaxed">
                Provide your latest technical resume (PDF, max 5 MB) and select up to 3 domains you want to be matched with. Non-resume documents (invoices, receipts, slides) will be rejected.
              </p>

              {/* PDF Dropzone */}
              <div
                className="border-2 border-dashed border-white/15 hover:border-[#5e6ad2]/50 hover:bg-[#5e6ad2]/[0.02] rounded-lg p-8 text-center cursor-pointer mb-6 transition-all"
                onClick={() => document.getElementById('resume-file-input')?.click()}
              >
                <input
                  id="resume-file-input"
                  type="file"
                  accept="application/pdf"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) {
                      if (!f.name.toLowerCase().endsWith('.pdf')) {
                        setUploadError('Only PDF files are accepted.');
                      } else if (f.size > 5 * 1024 * 1024) {
                        setUploadError('File size exceeds the 5 MB limit.');
                      } else if (f.size < 100) {
                        setUploadError('File appears to be empty or corrupted.');
                      } else {
                        setResumeFile(f);
                        setUploadError(null);
                      }
                    }
                  }}
                />
                <UploadCloud className="w-10 h-10 text-[#8c919c] mx-auto mb-3" />
                {resumeFile ? (
                  <div className="text-sm text-white font-medium flex items-center justify-center gap-2">
                    <FileCheck className="w-4 h-4 text-[#5e6ad2]" />
                    {resumeFile.name} ({(resumeFile.size / 1024).toFixed(1)} KB)
                  </div>
                ) : (
                  <>
                    <div className="text-sm text-white font-medium mb-1">Click to select resume PDF</div>
                    <div className="text-xs text-[#8c919c]">Only text-based technical resume PDFs supported (max 5 MB)</div>
                  </>
                )}
              </div>

              {/* Interest Domain Chips */}
              <div className="mb-8">
                <div className="text-sm font-medium text-white mb-2.5 flex items-center justify-between">
                  <span>Interest Domains</span>
                  <span className="text-xs text-[#8c919c] font-mono">{selectedDomains.length}/3 selected</span>
                </div>
                <div className="flex flex-wrap gap-2">
                  {availableDomains.map((dom) => {
                    const isSelected = selectedDomains.includes(dom.slug);
                    return (
                      <button
                        key={dom.slug}
                        type="button"
                        onClick={() => handleDomainToggle(dom.slug)}
                        className={`text-sm px-3.5 py-1.5 rounded-md border transition-all ${
                          isSelected
                            ? 'bg-[#5e6ad2]/20 border-[#5e6ad2] text-white font-medium shadow-[0_0_12px_-2px_rgba(94,106,210,0.35)]'
                            : 'border-white/10 text-[#8c919c] hover:border-white/25 hover:text-white hover:bg-white/[0.02]'
                        }`}
                      >
                        {dom.name}
                      </button>
                    );
                  })}
                </div>
              </div>

              {uploadError && (
                <div className="mb-5 p-3.5 bg-red-500/10 border border-red-500/25 rounded-md text-sm text-red-300 flex items-start gap-2.5">
                  <AlertCircle className="w-4 h-4 text-red-400 flex-shrink-0 mt-0.5" />
                  <span>{uploadError}</span>
                </div>
              )}

              <div className="flex justify-end pt-5 border-t border-white/[0.08]">
                <button
                  type="button"
                  disabled={!resumeFile || uploading}
                  onClick={submitResumeUpload}
                  className="btn-primary"
                >
                  {uploading ? 'Validating & Starting...' : 'Start Analysis'}
                </button>
              </div>
            </div>
          )}

          {/* SCREEN 3: Analysis (Vertical stage list, status on each, retry if fail, no spinner alone) */}
          {currentStep === 3 && (
            <div className="linear-card p-6 sm:p-8 text-left">
              <h2 className="text-lg font-medium text-white mb-2">Code Verification Analysis</h2>
              <p className="text-sm text-[#8c919c] mb-6 leading-relaxed">
                Checking your resume claims directly against public GitHub commits and repository code.
              </p>

              <div className="space-y-3 mb-8">
                {[
                  { id: 'extract', label: '1. Parse Resume Text & Extract Technical Claims' },
                  { id: 'github', label: '2. Fetch GitHub Repositories & Check Commit Authorship' },
                  { id: 'evidence', label: '3. Audit Code Grounding & Evaluate Evidence Strength' },
                  { id: 'startups', label: '4. Match Backed Claims Against Startup Technical Problems' },
                ].map((st, idx) => {
                  const isDone = analysisData?.status === 'completed' || analysisData?.status === 'done';
                  const isFailed = analysisData?.status === 'failed';
                  const activeIdx = isDone ? 4 : isFailed ? 2 : 2; // stage progress estimate
                  const stStatus = isDone ? 'completed' : idx < activeIdx ? 'completed' : idx === activeIdx ? (isFailed ? 'failed' : 'in-progress') : 'pending';

                  return (
                    <div
                      key={st.id}
                      className={`linear-row px-4 rounded justify-between border border-white/[0.04] ${
                        stStatus === 'in-progress'
                          ? 'bg-white/[0.04] text-white border-white/[0.12]'
                          : stStatus === 'completed'
                          ? 'text-[#f7f8f8]'
                          : stStatus === 'failed'
                          ? 'bg-red-500/10 border-red-500/30 text-red-300'
                          : 'text-[#62666d]'
                      }`}
                    >
                      <span className="text-sm font-normal">{st.label}</span>
                      <span className="font-mono text-xs">
                        {stStatus === 'completed' && <span className="text-emerald-400">✓ Done</span>}
                        {stStatus === 'in-progress' && <span className="text-[#5e6ad2] animate-pulse">● Running</span>}
                        {stStatus === 'failed' && <span className="text-red-400">✕ Failed</span>}
                        {stStatus === 'pending' && <span className="text-[#62666d]">○ Queued</span>}
                      </span>
                    </div>
                  );
                })}
              </div>

              {analysisData?.status === 'failed' && (
                <div className="mb-6 p-4 bg-red-500/10 border border-red-500/20 rounded">
                  <div className="text-sm font-medium text-red-400 mb-1">Analysis Stopped</div>
                  <div className="text-xs text-red-300">
                    {formatFriendlyError(analysisData.error || 'Verification encountered a transient issue.')}
                  </div>
                </div>
              )}

              <div className="flex justify-end pt-5 border-t border-white/[0.08]">
                {analysisData?.status === 'failed' ? (
                  <div className="flex items-center gap-3">
                    <button
                      type="button"
                      onClick={() => {
                        setAnalysisData(null);
                        setCandidate((prev: any) => ({ ...prev, analysis_status: 'not_started' }));
                        setResumeFile(null);
                        setUploadError('Please select a valid technical resume with Experience, Projects, Skills, and Education sections.');
                      }}
                      className="btn-secondary text-sm"
                    >
                      Upload Different Resume
                    </button>
                    <button
                      type="button"
                      onClick={handleRetryAnalysis}
                      className="btn-primary text-sm"
                    >
                      Retry Analysis
                    </button>
                  </div>
                ) : (
                  <div className="text-sm text-[#8a8f98] font-mono flex items-center gap-2">
                    <RefreshCw className="w-4 h-4 animate-spin text-[#5e6ad2]" />
                    Analyzing repository evidence...
                  </div>
                )}
              </div>
            </div>
          )}
        </main>
      </div>
    );
  }

  // ----------------------------------------------------
  // POST-ANALYSIS APP: Slim left rail (desktop) / bottom bar (phone)
  // ----------------------------------------------------
  return (
    <div
      className="min-h-screen bg-[#08090a] text-[#f7f8f8] flex flex-col md:flex-row font-sans selection:bg-[#5e6ad2]/20 selection:text-white"
      suppressHydrationWarning
    >
      {/* Slim Left Rail (Desktop: w-48 or w-52, thin 1px divider) */}
      <aside className="hidden md:flex flex-col w-56 border-r border-white/[0.08] bg-[#08090a] h-screen sticky top-0 z-20">
        <div className="h-14 px-4 border-b border-white/[0.08] flex items-center justify-between">
          <Link href="/" className="text-base font-semibold tracking-tight text-white">
            Knock
          </Link>
          <span className="tag-neutral text-xs font-mono">v1</span>
        </div>

        <nav className="flex-1 p-2 space-y-1">
          <button
            type="button"
            onClick={() => {
              setActiveTab('report');
              setSelectedStartupSlug(null);
            }}
            className={`w-full flex items-center gap-2.5 px-3.5 h-10 rounded text-sm transition-colors ${
              activeTab === 'report' ? 'bg-white/[0.08] text-white font-medium' : 'text-[#8a8f98] hover:text-white hover:bg-white/[0.03]'
            }`}
          >
            <FileText className="w-4 h-4 text-[#8a8f98]" />
            <span>Report</span>
          </button>

          <button
            type="button"
            onClick={() => {
              setActiveTab('startups');
              setSelectedStartupSlug(null);
            }}
            className={`w-full flex items-center gap-2.5 px-3.5 h-10 rounded text-sm transition-colors ${
              activeTab === 'startups' ? 'bg-white/[0.08] text-white font-medium' : 'text-[#8a8f98] hover:text-white hover:bg-white/[0.03]'
            }`}
          >
            <Building className="w-4 h-4 text-[#8a8f98]" />
            <span>Startups</span>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab('tests')}
            className={`w-full flex items-center justify-between px-3.5 h-10 rounded text-sm transition-colors ${
              activeTab === 'tests' ? 'bg-white/[0.08] text-white font-medium' : 'text-[#8a8f98] hover:text-white hover:bg-white/[0.03]'
            }`}
          >
            <span className="flex items-center gap-2.5">
              <Send className="w-4 h-4 text-[#8a8f98]" />
              <span>Knocks</span>
            </span>
            {unlockedList.length > 0 && (
              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-white/[0.08] text-white">
                {unlockedList.length}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => setActiveTab('settings')}
            className={`w-full flex items-center gap-2.5 px-3.5 h-10 rounded text-sm transition-colors ${
              activeTab === 'settings' ? 'bg-white/[0.08] text-white font-medium' : 'text-[#8a8f98] hover:text-white hover:bg-white/[0.03]'
            }`}
          >
            <SettingsIcon className="w-4 h-4 text-[#8a8f98]" />
            <span>Settings</span>
          </button>
        </nav>

        {/* User bar */}
        <div className="p-3 border-t border-white/[0.08] flex items-center justify-between text-xs text-[#8a8f98]">
          <span className="font-mono truncate">{candidate.github_username}</span>
          <button
            type="button"
            onClick={async () => {
              await fetch('/auth/logout', { method: 'POST' });
              window.location.href = '/';
            }}
            className="text-xs hover:text-white"
          >
            Log out
          </button>
        </div>
      </aside>

      {/* Main Content Area */}
      <main className="flex-1 pb-16 md:pb-6 overflow-y-auto">
        {toastBanner && (
          <div
            className={`fixed bottom-20 md:bottom-6 right-4 md:right-6 z-40 max-w-sm px-4 py-3 rounded border shadow-lg text-xs flex items-center justify-between gap-3 backdrop-blur ${
              toastBanner.type === 'error'
                ? 'bg-[#1a1012]/95 border-red-500/40 text-red-200'
                : 'bg-[#0f1915]/95 border-emerald-500/40 text-emerald-200'
            }`}
          >
            <span>{toastBanner.message}</span>
            <button type="button" onClick={() => setToastBanner(null)} className="text-current opacity-70 hover:opacity-100">
              ✕
            </button>
          </div>
        )}
        {/* Mobile Header */}
        <header className="md:hidden h-12 border-b border-white/[0.08] px-4 flex items-center justify-between sticky top-0 bg-[#08090a]/90 backdrop-blur z-20">
          <Link href="/" className="text-base font-semibold tracking-tight text-white">
            Knock
          </Link>
          <div className="flex items-center gap-3">
            <span className="text-xs font-mono text-[#8a8f98]">{candidate.github_username}</span>
            <button
              type="button"
              onClick={async () => {
                await fetch('/auth/logout', { method: 'POST' });
                window.location.href = '/';
              }}
              className="text-xs text-[#8a8f98] hover:text-white transition-colors"
            >
              Log out
            </button>
          </div>
        </header>

        {/* TAB 1: Report (Simplified view per user requirements) */}
        {activeTab === 'report' && (
          <div className="max-w-4xl mx-auto p-4 md:p-8 animate-fade-in space-y-6">
            {/* 1 & 7. Top Banner: One sentence on gate result & one primary button for next action */}
            <div className="linear-card p-6">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <div className="space-y-1">
                  <div className="text-xs font-mono uppercase tracking-wider text-[#8a8f98]">
                    Gate Result
                  </div>
                  <p className="text-base font-medium text-white leading-relaxed">
                    {analysisData?.evidence_gate_passed
                      ? 'Found public code matching your projects, unlocking startup challenges.'
                      : 'Not enough matching public code was found in your repositories to unlock startups yet.'}
                  </p>
                </div>

                <div className="flex-shrink-0 self-start sm:self-center">
                  {analysisData?.evidence_gate_passed ? (
                    <button
                      type="button"
                      onClick={() => setActiveTab('startups')}
                      className="btn-primary text-sm h-10 px-5 font-medium"
                    >
                      View Startups
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => {
                        setAnalysisData(null);
                        setCandidate((prev: any) => ({ ...prev, analysis_status: 'not_started' }));
                        setResumeFile(null);
                        setUploadError(null);
                      }}
                      className="btn-primary text-sm h-10 px-5 font-medium flex items-center gap-2"
                    >
                      <UploadCloud className="w-4 h-4" />
                      <span>Upload New Resume</span>
                    </button>
                  )}
                </div>
              </div>
            </div>

            {/* 3. Summary Strip: Counts only */}
            {(() => {
              const results = analysisData?.evidence_report?.results || [];
              const backedCount = results.filter((c: any) => c.verdict === 'STRONG').length;
              const partlyBackedCount = results.filter((c: any) => c.verdict === 'MODERATE').length;
              const noEvidenceCount = results.filter(
                (c: any) => c.verdict === 'INSUFFICIENT_EVIDENCE' || c.verdict === 'UNSUPPORTED'
              ).length;

              const groups: Record<string, any[]> = {};
              for (const r of results) {
                const p = r.project_name || 'Independent Claims';
                if (!groups[p]) groups[p] = [];
                groups[p].push(r);
              }
              const totalSources = Object.keys(groups).length;

              return (
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                  <div className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-3 text-center">
                    <div className="text-2xl font-semibold text-emerald-400 font-mono">{backedCount}</div>
                    <div className="text-xs text-[#8a8f98] mt-1">Backed by code</div>
                  </div>
                  <div className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-3 text-center">
                    <div className="text-2xl font-semibold text-teal-300 font-mono">{partlyBackedCount}</div>
                    <div className="text-xs text-[#8a8f98] mt-1">Partly backed</div>
                  </div>
                  <div className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-3 text-center">
                    <div className="text-2xl font-semibold text-slate-400 font-mono">{noEvidenceCount}</div>
                    <div className="text-xs text-[#8a8f98] mt-1">No evidence found</div>
                  </div>
                  <div className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-3 text-center">
                    <div className="text-2xl font-semibold text-white font-mono">{totalSources}</div>
                    <div className="text-xs text-[#8a8f98] mt-1">Sources evaluated</div>
                  </div>
                </div>
              );
            })()}

            {/* 1 & 6. Fixes: One sentence + one button each. Retitle & limit when gate passed */}
            {analysisData?.rejection_feedback && analysisData.rejection_feedback.length > 0 && (
              <div className="linear-card p-5 space-y-3">
                <div className="text-xs font-mono uppercase tracking-wider text-[#8a8f98]">
                  {analysisData?.evidence_gate_passed
                    ? 'Optional: strengthen your profile'
                    : `Recommended fixes (${analysisData.rejection_feedback.length})`}
                </div>

                <div className="space-y-2.5">
                  {analysisData.rejection_feedback
                    .slice(0, analysisData?.evidence_gate_passed ? 3 : 5)
                    .map((fix: any, idx: number) => {
                      const projectName = fix.project_name || 'Project';
                      const rawText = (fix.how_to_fix || fix.summary || '').trim();
                      const lowerUser = (candidate?.github_username || '').toLowerCase();
                      const lowerText = rawText.toLowerCase();

                      // Suggest linking if candidate's own repository is named or suggested
                      const suggestedRepo = fix.suggested_repo || '';
                      const isOwnRepoUnlinked =
                        (suggestedRepo && suggestedRepo.toLowerCase().includes(lowerUser)) ||
                        (lowerUser && lowerText.includes(lowerUser) && (lowerText.includes('link') || lowerText.includes('repo')));

                      let sentence = '';
                      let buttonLabel = '';
                      let actionType = 'dispute';
                      let cat = 'CHECKER_MISSED_CONTEXT';

                      if (isOwnRepoUnlinked) {
                        const repoName = suggestedRepo || projectName;
                        sentence = `Link your '${repoName}' repository on your resume to connect your public code.`;
                        buttonLabel = 'Link repository';
                        actionType = 'upload';
                        cat = 'DIFFERENT_ACCOUNT';
                      } else if (fix.dispute_category === 'CLIENT_WORK' || lowerText.includes('employer') || lowerText.includes('client work')) {
                        sentence = `This work comes from an employer or client role; share an overview of your architecture.`;
                        buttonLabel = 'Explain work';
                        actionType = 'dispute';
                        cat = 'CLIENT_WORK';
                      } else if (fix.dispute_category === 'PRIVATE_REPO' || lowerText.includes('private')) {
                        sentence = `This repository is private; share an overview of your system design and trade-offs.`;
                        buttonLabel = 'Explain architecture';
                        actionType = 'dispute';
                        cat = 'PRIVATE_REPO';
                      } else if (lowerText.includes('not under your account') || fix.action_type === 'link_repo' || fix.commit_share !== undefined) {
                        sentence = `This repository belongs to someone else; link a repository you authored or share your role.`;
                        buttonLabel = 'Explain role';
                        actionType = 'dispute';
                        cat = 'DIFFERENT_ACCOUNT';
                      } else if (lowerText.includes('metric') || lowerText.includes('benchmark')) {
                        sentence = `Performance numbers were not found in repository files; add benchmark outputs or explain.`;
                        buttonLabel = 'Explain metrics';
                        actionType = 'dispute';
                        cat = 'CHECKER_MISSED_CONTEXT';
                      } else {
                        sentence = `Additional details are needed to back up code claims in '${projectName}'.`;
                        buttonLabel = 'Explain details';
                        actionType = 'dispute';
                        cat = 'CHECKER_MISSED_CONTEXT';
                      }

                      const isDisputeOpen = activeDisputeKey === `fix-${idx}`;

                      return (
                        <div key={idx} className="bg-white/[0.02] border border-white/[0.06] rounded-lg p-3.5 space-y-3">
                          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                            <p className="text-xs text-[#c2c6cf] leading-relaxed">
                              {sentence}
                            </p>
                            <div className="flex-shrink-0 self-start sm:self-center">
                              {actionType === 'upload' ? (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setAnalysisData(null);
                                    setCandidate((prev: any) => ({ ...prev, analysis_status: 'not_started' }));
                                    setResumeFile(null);
                                    setUploadError(null);
                                  }}
                                  className="btn-secondary text-xs h-7 px-3 text-[#8a8f98] hover:text-white"
                                >
                                  {buttonLabel}
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setActiveDisputeKey(isDisputeOpen ? null : `fix-${idx}`);
                                    setDisputeCategory(cat);
                                    setDisputeExplanation('');
                                    setDisputeClaimedEmail('');
                                  }}
                                  className="btn-secondary text-xs h-7 px-3 text-[#8a8f98] hover:text-white"
                                >
                                  {isDisputeOpen ? 'Cancel' : buttonLabel}
                                </button>
                              )}
                            </div>
                          </div>

                          {/* Friendly inline explanation form (hides raw internal dispute category names) */}
                          {isDisputeOpen && (
                            <div className="pt-3 border-t border-white/[0.06] space-y-2.5 bg-black/20 p-3 rounded-md">
                              <div className="text-xs font-medium text-white">
                                Explain technical contribution for {projectName}
                              </div>
                              {cat === 'DIFFERENT_ACCOUNT' && (
                                <div>
                                  <label className="text-[11px] text-[#8a8f98] mb-1 block">
                                    Git commit email (used in your commits to this repository)
                                  </label>
                                  <input
                                    type="email"
                                    value={disputeClaimedEmail}
                                    onChange={(e) => setDisputeClaimedEmail(e.target.value)}
                                    placeholder="e.g. your-email@example.com"
                                    className="w-full bg-black/60 border border-white/10 rounded px-2.5 py-1.5 text-xs text-white placeholder:text-[#62666d]"
                                  />
                                </div>
                              )}
                              <textarea
                                rows={2}
                                value={disputeExplanation}
                                onChange={(e) => setDisputeExplanation(e.target.value)}
                                placeholder="Explain your design decisions, architecture, and code contributions..."
                                className="w-full bg-black/60 border border-white/10 rounded p-2 text-xs text-white"
                              />
                              <div className="flex justify-end gap-2">
                                <button
                                  type="button"
                                  onClick={() => setActiveDisputeKey(null)}
                                  className="btn-secondary text-xs h-7 px-3"
                                >
                                  Cancel
                                </button>
                                <button
                                  type="button"
                                  disabled={disputeSubmitting || !disputeExplanation.trim()}
                                  onClick={() => handleSubmitDispute(projectName)}
                                  className="btn-primary text-xs h-7 px-3.5"
                                >
                                  {disputeSubmitting ? 'Submitting...' : 'Submit explanation'}
                                </button>
                              </div>
                            </div>
                          )}
                        </div>
                      );
                    })}
                </div>
              </div>
            )}

            {/* 4 & 5. Group by Project in Collapsed Rows with Counts in Header */}
            <div className="space-y-3">
              {(() => {
                const results = analysisData?.evidence_report?.results || [];
                const groups: Record<string, any[]> = {};
                for (const r of results) {
                  const p = r.project_name || 'Independent Claims';
                  if (!groups[p]) groups[p] = [];
                  groups[p].push(r);
                }

                const groupEntries = Object.entries(groups);

                if (groupEntries.length === 0) {
                  return (
                    <div className="linear-card p-8 text-center text-sm text-[#8a8f98]">
                      No claims evaluated. Upload a resume to populate claims.
                    </div>
                  );
                }

                return groupEntries.map(([projName, claims]) => {
                  const isEmployerWork =
                    claims.some((c: any) => c.source_section === 'experience') ||
                    projName.toLowerCase().includes('intern') ||
                    projName.toLowerCase().includes('employer');

                  // 4. Default to collapsed rows
                  const isCollapsed = collapsedProjects[projName] ?? true;

                  // 5. Employer or client work: Show as a single collapsed row, not per claim
                  if (isEmployerWork) {
                    const isDisputeOpen = activeDisputeKey === `emp-${projName}`;
                    return (
                      <div key={projName} className="linear-card overflow-hidden">
                        <div
                          onClick={() =>
                            setCollapsedProjects((prev) => ({
                              ...prev,
                              [projName]: !isCollapsed,
                            }))
                          }
                          className="px-5 py-3.5 flex items-center justify-between bg-white/[0.02] cursor-pointer hover:bg-white/[0.04] transition-colors select-none"
                        >
                          <div className="flex items-center gap-2.5">
                            {isCollapsed ? (
                              <ChevronRight className="w-4 h-4 text-[#8a8f98] flex-shrink-0" />
                            ) : (
                              <ChevronDown className="w-4 h-4 text-[#8a8f98] flex-shrink-0" />
                            )}
                            <span className="font-semibold text-sm text-white">{projName}</span>
                            <span className="badge-pill badge-pill-neutral font-mono text-[11px]">
                              Employer work
                            </span>
                          </div>

                          <div className="text-xs text-[#8a8f98] font-mono">
                            {claims.length} claims
                          </div>
                        </div>

                        {!isCollapsed && (
                          <div className="p-5 border-t border-white/[0.04] bg-[#08090a]/40 space-y-3">
                            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                              <p className="text-xs text-[#8a8f98] leading-relaxed">
                                This work is from an employer or client role without a public code repository.
                              </p>
                              <button
                                type="button"
                                onClick={() => {
                                  setActiveDisputeKey(isDisputeOpen ? null : `emp-${projName}`);
                                  setDisputeCategory('CLIENT_WORK');
                                  setDisputeExplanation('');
                                  setDisputeClaimedEmail('');
                                }}
                                className="btn-secondary text-xs h-7 px-3 text-[#8a8f98] hover:text-white flex-shrink-0"
                              >
                                {isDisputeOpen ? 'Cancel' : 'Explain employer work'}
                              </button>
                            </div>

                            {/* Friendly explanation form */}
                            {isDisputeOpen && (
                              <div className="pt-3 border-t border-white/[0.06] space-y-2.5 bg-black/20 p-3 rounded-md">
                                <div className="text-xs font-medium text-white">
                                  Explain architectural decisions for {projName}
                                </div>
                                <textarea
                                  rows={2}
                                  value={disputeExplanation}
                                  onChange={(e) => setDisputeExplanation(e.target.value)}
                                  placeholder="Describe the system design, scaling, and architectural decisions you made..."
                                  className="w-full bg-black/60 border border-white/10 rounded p-2 text-xs text-white"
                                />
                                <div className="flex justify-end gap-2">
                                  <button
                                    type="button"
                                    onClick={() => setActiveDisputeKey(null)}
                                    className="btn-secondary text-xs h-7 px-3"
                                  >
                                    Cancel
                                  </button>
                                  <button
                                    type="button"
                                    disabled={disputeSubmitting || !disputeExplanation.trim()}
                                    onClick={() => handleSubmitDispute(projName)}
                                    className="btn-primary text-xs h-7 px-3.5"
                                  >
                                    {disputeSubmitting ? 'Submitting...' : 'Submit explanation'}
                                  </button>
                                </div>
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  }

                  // 4. Engineering Project: Group backed claims (collapsed), group numeric-result claims into one line
                  const backedClaims = claims.filter(
                    (c: any) => c.verdict === 'STRONG' || c.verdict === 'MODERATE'
                  );
                  const isNumeric = (text: string, type: string) =>
                    type === 'numeric_metric' ||
                    /\b(processed|achieved|accuracy|f1|qwk|latency|ms\/img|samples|dataset|twin rate)\b/i.test(text);

                  const numericClaims = claims.filter(
                    (c: any) =>
                      c.verdict !== 'STRONG' &&
                      c.verdict !== 'MODERATE' &&
                      isNumeric(c.claim_text, c.claim_type)
                  );
                  const otherUnbacked = claims.filter(
                    (c: any) =>
                      c.verdict !== 'STRONG' &&
                      c.verdict !== 'MODERATE' &&
                      !isNumeric(c.claim_text, c.claim_type)
                  );

                  const isBackedGroupOpen = !!expandedBackedClaims[projName];
                  const isNumericGroupOpen = !!expandedNumericClaims[projName];

                  return (
                    <div key={projName} className="linear-card overflow-hidden">
                      {/* Project Header with Counts */}
                      <div
                        onClick={() =>
                          setCollapsedProjects((prev) => ({
                            ...prev,
                            [projName]: !isCollapsed,
                          }))
                        }
                        className="px-5 py-3.5 flex items-center justify-between bg-white/[0.02] cursor-pointer hover:bg-white/[0.04] transition-colors select-none"
                      >
                        <div className="flex items-center gap-2.5">
                          {isCollapsed ? (
                            <ChevronRight className="w-4 h-4 text-[#8a8f98] flex-shrink-0" />
                          ) : (
                            <ChevronDown className="w-4 h-4 text-[#8a8f98] flex-shrink-0" />
                          )}
                          <span className="font-semibold text-sm text-white">{projName}</span>
                        </div>

                        <div className="text-xs text-[#8a8f98] font-mono">
                          {backedClaims.length > 0 && otherUnbacked.length + numericClaims.length > 0 ? (
                            <span>
                              <span className="text-emerald-400">{backedClaims.length} backed</span> ·{' '}
                              <span>{otherUnbacked.length + numericClaims.length} no evidence found</span>
                            </span>
                          ) : backedClaims.length > 0 ? (
                            <span className="text-emerald-400">{backedClaims.length} backed by code</span>
                          ) : (
                            <span>{claims.length} no evidence found</span>
                          )}
                        </div>
                      </div>

                      {/* Expanded Project Body */}
                      {!isCollapsed && (
                        <div className="divide-y divide-white/[0.04] bg-[#08090a]/40">
                          {/* Inside Group 1: Backed Claims (Collapsed) */}
                          {backedClaims.length > 0 && (
                            <div className="border-b border-white/[0.04]">
                              <div
                                onClick={() =>
                                  setExpandedBackedClaims((prev) => ({
                                    ...prev,
                                    [projName]: !isBackedGroupOpen,
                                  }))
                                }
                                className="px-5 py-2.5 bg-emerald-500/[0.03] hover:bg-emerald-500/[0.06] flex items-center justify-between cursor-pointer transition-colors"
                              >
                                <div className="flex items-center gap-2">
                                  {isBackedGroupOpen ? (
                                    <ChevronDown className="w-3.5 h-3.5 text-emerald-400" />
                                  ) : (
                                    <ChevronRight className="w-3.5 h-3.5 text-emerald-400" />
                                  )}
                                  <span className="text-xs font-medium text-emerald-300">
                                    Backed claims ({backedClaims.length})
                                  </span>
                                </div>
                                <span className="text-[11px] text-[#8a8f98]">
                                  {isBackedGroupOpen ? 'Click to fold' : 'Click to inspect'}
                                </span>
                              </div>

                              {isBackedGroupOpen && (
                                <div className="divide-y divide-white/[0.03] pl-4">
                                  {backedClaims.map((cl: any, bIdx: number) => {
                                    const isStrong = cl.verdict === 'STRONG';
                                    return (
                                      <div key={bIdx} className="px-5 py-2.5 flex items-center justify-between text-xs">
                                        <span className="text-white truncate pr-3">{cl.claim_text}</span>
                                        <span
                                          className={`badge-pill flex-shrink-0 ${
                                            isStrong ? 'badge-pill-verified' : 'badge-pill-supported'
                                          }`}
                                        >
                                          {isStrong ? 'Backed by code' : 'Partly backed'}
                                        </span>
                                      </div>
                                    );
                                  })}
                                </div>
                              )}
                            </div>
                          )}

                          {/* Inside Group 2: Numeric-result claims into one line with a count */}
                          {numericClaims.length > 0 && (
                            <div className="border-b border-white/[0.04]">
                              <div
                                onClick={() =>
                                  setExpandedNumericClaims((prev) => ({
                                    ...prev,
                                    [projName]: !isNumericGroupOpen,
                                  }))
                                }
                                className="px-5 py-2.5 hover:bg-white/[0.02] flex items-center justify-between cursor-pointer transition-colors"
                              >
                                <div className="flex items-center gap-2">
                                  {isNumericGroupOpen ? (
                                    <ChevronDown className="w-3.5 h-3.5 text-[#8a8f98]" />
                                  ) : (
                                    <ChevronRight className="w-3.5 h-3.5 text-[#8a8f98]" />
                                  )}
                                  <span className="text-xs text-[#8a8f98]">
                                    {numericClaims.length} numeric result claim{numericClaims.length > 1 ? 's' : ''} (metrics not found in public code)
                                  </span>
                                </div>
                                <span className="badge-pill badge-pill-neutral flex-shrink-0">
                                  No evidence found
                                </span>
                              </div>

                              {isNumericGroupOpen && (
                                <div className="divide-y divide-white/[0.03] pl-4 bg-black/10">
                                  {numericClaims.map((cl: any, nIdx: number) => (
                                    <div key={nIdx} className="px-5 py-2 text-xs text-[#8a8f98] flex items-center justify-between">
                                      <span>· {cl.claim_text}</span>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          )}

                          {/* Inside Group 3: Other unbacked feature claims */}
                          {otherUnbacked.map((cl: any, oIdx: number) => {
                            const claimKey = `${projName}-other-${oIdx}`;
                            const isDisputeOpen = activeDisputeKey === claimKey;
                            const isContradicted = cl.verdict === 'CONTRADICTED';

                            return (
                              <div key={oIdx} className="px-5 py-2.5 space-y-2">
                                <div className="flex items-center justify-between gap-3">
                                  <span className="text-xs text-[#c2c6cf] truncate">{cl.claim_text}</span>
                                  <div className="flex items-center gap-2 flex-shrink-0">
                                    <span
                                      className={`badge-pill ${
                                        isContradicted ? 'badge-pill-danger' : 'badge-pill-neutral'
                                      }`}
                                    >
                                      {isContradicted ? 'Code differs' : 'No evidence found'}
                                    </span>
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setActiveDisputeKey(isDisputeOpen ? null : claimKey);
                                        setDisputeCategory('CHECKER_MISSED_CONTEXT');
                                        setDisputeExplanation('');
                                      }}
                                      className="text-[11px] text-[#5e6ad2] hover:underline"
                                    >
                                      {isDisputeOpen ? 'Cancel' : 'Explain'}
                                    </button>
                                  </div>
                                </div>

                                {isDisputeOpen && (
                                  <div className="pt-2 border-t border-white/[0.04] space-y-2 bg-black/20 p-2.5 rounded">
                                    <textarea
                                      rows={2}
                                      value={disputeExplanation}
                                      onChange={(e) => setDisputeExplanation(e.target.value)}
                                      placeholder="Explain your contribution or architectural implementation..."
                                      className="w-full bg-black/60 border border-white/10 rounded p-2 text-xs text-white"
                                    />
                                    <div className="flex justify-end gap-2">
                                      <button
                                        type="button"
                                        onClick={() => setActiveDisputeKey(null)}
                                        className="btn-secondary text-[11px] h-6 px-2.5"
                                      >
                                        Cancel
                                      </button>
                                      <button
                                        type="button"
                                        disabled={disputeSubmitting || !disputeExplanation.trim()}
                                        onClick={() => handleSubmitDispute(projName)}
                                        className="btn-primary text-[11px] h-6 px-3"
                                      >
                                        {disputeSubmitting ? 'Submitting...' : 'Submit'}
                                      </button>
                                    </div>
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  );
                });
              })()}
            </div>
          </div>
        )}

        {/* TAB 2: Startups & Brief (Discovery Filters + Detail Panel) */}
        {activeTab === 'startups' && (
          <div className="max-w-4xl mx-auto p-4 md:p-8 animate-fade-in">
            {selectedStartupSlug && briefData ? (
              <StartupBriefPanel
                selectedStartupSlug={selectedStartupSlug}
                briefData={briefData}
                briefLoading={briefLoading}
                startupsList={startupsList}
                unlockedList={unlockedList}
                knocking={knocking}
                knockCustomNote={knockCustomNote}
                setKnockCustomNote={setKnockCustomNote}
                showBriefMoreDetails={showBriefMoreDetails}
                setShowBriefMoreDetails={setShowBriefMoreDetails}
                sessionError={sessionError}
                setSessionError={setSessionError}
                onBack={() => {
                  setSelectedStartupSlug(null);
                  setBriefData(null);
                  setShowBriefMoreDetails(false);
                }}
                onDirectKnock={handleDirectKnock}
                onOpenUnlocked={(payload) => {
                  applyUnlockedPayload(payload);
                  setActiveTab('tests');
                }}
              />
            ) : (
              <StartupDiscoveryList
                startupsList={startupsList}
                filterOptions={filterOptions}
                searchQuery={searchQuery}
                setSearchQuery={setSearchQuery}
                filterDomain={filterDomain}
                setFilterDomain={setFilterDomain}
                filterTech={filterTech}
                setFilterTech={setFilterTech}
                filterStage={filterStage}
                setFilterStage={setFilterStage}
                filterEra={filterEra}
                setFilterEra={setFilterEra}
                filterEligibility={filterEligibility}
                setFilterEligibility={setFilterEligibility}
                onSelectStartup={handleViewBrief}
                onReuploadResume={() => {
                  setAnalysisData(null);
                  setCandidate((prev: any) => ({ ...prev, analysis_status: 'not_started' }));
                  setResumeFile(null);
                  setUploadError(null);
                }}
                onViewReport={() => setActiveTab('report')}
                rejectionFeedback={analysisData?.rejection_feedback || []}
              />
            )}
          </div>
        )}

        {/* TAB 3: Knocks & Outreach (Direct filter-gated founder unlocks, Founder Inbox Preview, and Proof Cards) */}
        {activeTab === 'tests' && (
          <div className="max-w-3xl mx-auto p-4 md:p-8 animate-fade-in">
            <KnocksOutreachTab
              unlockedList={unlockedList}
              unlockedData={unlockedData}
              outreachSubject={outreachSubject}
              setOutreachSubject={setOutreachSubject}
              outreachDraft={outreachDraft}
              setOutreachDraft={setOutreachDraft}
              savingDraft={savingDraft}
              draftNotice={draftNotice}
              setDraftNotice={setDraftNotice}
              proofCard={proofCard}
              generatingCard={generatingCard}
              copiedLink={copiedLink}
              setCopiedLink={setCopiedLink}
              copiedEmail={copiedEmail}
              setCopiedEmail={setCopiedEmail}
              onSelectUnlocked={applyUnlockedPayload}
              onBrowseStartups={() => {
                setSelectedStartupSlug(null);
                setActiveTab('startups');
              }}
              onSaveDraft={handleSaveOutreachDraft}
              onGenerateProofCard={handleGenerateProofCard}
              onRevokeProofCard={handleRevokeProofCard}
            />
          </div>
        )}

        {/* TAB 4: Settings (Withdraw consent, revoke cards, delete all data with confirmation) */}
        {activeTab === 'settings' && (
          <div className="max-w-2xl mx-auto p-4 md:p-8 space-y-6 text-left animate-fade-in">
            <div className="linear-card p-6 sm:p-8 space-y-4">
              <h2 className="text-lg font-medium text-white">Account &amp; Consent</h2>
              <div className="text-sm text-[#8a8f98] space-y-1.5">
                <div>GitHub: <span className="text-white font-mono">{candidate.github_username}</span></div>
                <div>Data processing consent: <span className="text-white">{candidate.data_consent ? 'Active' : 'Withdrawn'}</span></div>
              </div>

              {settingsStatus && (
                <div className="p-3 bg-white/[0.04] border border-white/10 rounded text-xs text-[#8a8f98]">
                  {settingsStatus}
                </div>
              )}

              <div className="pt-4 border-t border-white/[0.06] flex items-center gap-3">
                <button
                  type="button"
                  onClick={handleWithdrawConsent}
                  className="btn-secondary text-xs h-8 px-3.5"
                >
                  Withdraw Processing Consent
                </button>
                <button
                  type="button"
                  onClick={async () => {
                    await fetch('/auth/logout', { method: 'POST' });
                    window.location.href = '/';
                  }}
                  className="btn-secondary text-xs h-8 px-3.5 text-rose-400 border-rose-500/20 hover:border-rose-500/40"
                >
                  Log out
                </button>
              </div>
            </div>

            {/* Delete All Data with Confirmation Step */}
            <div className="border border-red-500/20 rounded bg-red-500/[0.02] p-6 sm:p-8 space-y-4">
              <div className="flex items-center gap-2 text-red-400 text-sm font-medium">
                <Trash2 className="w-4 h-4" />
                Permanent Data Deletion
              </div>
              <p className="text-sm text-[#8a8f98] leading-relaxed">
                Permanently purge all resume text, repository claims, dispute logs, assessment answers, and founder unlock tokens. This action is irreversible.
              </p>

              {deleteConfirmOpen ? (
                <div className="space-y-3 pt-2">
                  <div className="text-xs text-white">
                    Type <strong className="font-mono text-red-400">DELETE</strong> to confirm permanent deletion:
                  </div>
                  <input
                    type="text"
                    value={deleteInputText}
                    onChange={(e) => setDeleteInputText(e.target.value)}
                    className="w-full bg-black/40 border border-red-500/30 rounded px-3 py-2 text-sm text-white"
                  />
                  <div className="flex gap-2.5">
                    <button
                      type="button"
                      onClick={() => setDeleteConfirmOpen(false)}
                      className="btn-secondary text-xs h-8 px-3.5"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      disabled={deleteInputText !== 'DELETE'}
                      onClick={handleDeleteAllData}
                      className="bg-red-600 hover:bg-red-700 text-white text-xs px-3.5 h-8 rounded disabled:opacity-40"
                    >
                      Permanently Delete All Data
                    </button>
                  </div>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => setDeleteConfirmOpen(true)}
                  className="bg-transparent border border-red-500/30 hover:bg-red-500/10 text-red-400 text-xs px-3.5 h-8 rounded"
                >
                  Delete all my data
                </button>
              )}
            </div>
          </div>
        )}
      </main>

      {/* Mobile Bottom Navigation Bar (< 768px / 375px) */}
      <nav className="md:hidden fixed bottom-0 left-0 right-0 h-14 border-t border-white/[0.08] bg-[#08090a]/95 backdrop-blur flex items-center justify-around px-2 z-30">
        <button
          type="button"
          onClick={() => {
            setActiveTab('report');
            setSelectedStartupSlug(null);
          }}
          className={`flex flex-col items-center gap-1 text-xs ${
            activeTab === 'report' ? 'text-[#5e6ad2]' : 'text-[#8a8f98]'
          }`}
        >
          <FileText className="w-4 h-4" />
          <span>Report</span>
        </button>

        <button
          type="button"
          onClick={() => {
            setActiveTab('startups');
            setSelectedStartupSlug(null);
          }}
          className={`flex flex-col items-center gap-1 text-xs ${
            activeTab === 'startups' ? 'text-[#5e6ad2]' : 'text-[#8a8f98]'
          }`}
        >
          <Building className="w-4 h-4" />
          <span>Startups</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('tests')}
          className={`flex flex-col items-center gap-1 text-xs ${
            activeTab === 'tests' ? 'text-[#5e6ad2]' : 'text-[#8a8f98]'
          }`}
        >
          <Send className="w-4 h-4" />
          <span>Knocks</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('settings')}
          className={`flex flex-col items-center gap-1 text-xs ${
            activeTab === 'settings' ? 'text-[#5e6ad2]' : 'text-[#8a8f98]'
          }`}
        >
          <SettingsIcon className="w-4 h-4" />
          <span>Settings</span>
        </button>
      </nav>
    </div>
  );
}
