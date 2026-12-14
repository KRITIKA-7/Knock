'use client';

import React, { useState, useEffect } from 'react';
import Link from 'next/link';

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

export default function LandingPage() {
  const [deferredPrompt, setDeferredPrompt] = useState<BeforeInstallPromptEvent | null>(null);
  const [showAndroidModal, setShowAndroidModal] = useState(false);
  const [activeFooterModal, setActiveFooterModal] = useState<string | null>(null);
  const [isStandalone, setIsStandalone] = useState(false);

  useEffect(() => {
    // Check if running as PWA
    if (window.matchMedia('(display-mode: standalone)').matches) {
      setIsStandalone(true);
    }

    const handler = (e: Event) => {
      e.preventDefault();
      setDeferredPrompt(e as BeforeInstallPromptEvent);
    };

    window.addEventListener('beforeinstallprompt', handler);
    return () => window.removeEventListener('beforeinstallprompt', handler);
  }, []);

  const handleAndroidClick = async () => {
    if (deferredPrompt) {
      deferredPrompt.prompt();
      const choice = await deferredPrompt.userChoice;
      if (choice.outcome === 'accepted') {
        setDeferredPrompt(null);
      }
    } else {
      setShowAndroidModal(true);
    }
  };

  return (
    <div className="min-h-screen bg-[#08090a] text-[#f7f8f8] flex flex-col font-sans selection:bg-[#5e6ad2]/20 selection:text-white">
      {/* Top Bar */}
      <header className="h-14 border-b border-white/[0.08] px-4 md:px-8 flex items-center justify-between sticky top-0 bg-[#08090a]/90 backdrop-blur z-30">
        <div className="flex items-center gap-2">
          <Link href="/" className="text-base font-semibold tracking-tight text-white focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[#5e6ad2]">
            Knock
          </Link>
        </div>
        <div className="flex items-center gap-4">
          <Link
            href="/app"
            className="text-sm font-medium text-[#8a8f98] hover:text-[#f7f8f8] transition-colors focus-visible:outline-none focus-visible:text-white"
          >
            Log in
          </Link>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 max-w-4xl mx-auto w-full px-4 md:px-8 py-16 md:py-24 flex flex-col items-center">
        {/* Hero */}
        <section className="text-center max-w-2xl mb-14 animate-fade-in-up">
          <h1 className="text-3xl sm:text-4xl font-semibold tracking-tight text-[#f7f8f8] mb-4">
            Get noticed by startups for what you&apos;ve actually built.
          </h1>
          <p className="text-base sm:text-lg text-[#8a8f98] mb-8 font-normal leading-relaxed">
            We verify the engineering claims in your resume against your public GitHub code, then connect you directly with founders.
          </p>

          <div className="flex flex-col sm:flex-row items-center justify-center gap-3">
            <Link
              href="/app"
              className="btn-primary w-full sm:w-auto"
            >
              Use web app
            </Link>
            <button
              type="button"
              onClick={handleAndroidClick}
              className="btn-secondary w-full sm:w-auto"
            >
              Get Android app
            </button>
          </div>
        </section>



        {/* Three Plain Steps */}
        <section className="w-full max-w-2xl mb-12 animate-fade-in-up">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
            <div className="linear-card p-6">
              <div className="text-xs font-mono text-[#8a8f98] mb-2.5 font-medium">01</div>
              <h3 className="text-base font-medium text-white mb-2">Connect GitHub and upload a resume</h3>
              <p className="text-sm text-[#8a8f98] leading-relaxed">
                Link your GitHub account and provide a resume PDF under 5 MB.
              </p>
            </div>

            <div className="linear-card p-6">
              <div className="text-xs font-mono text-[#8a8f98] mb-2.5 font-medium">02</div>
              <h3 className="text-base font-medium text-white mb-2">See what your code backs up</h3>
              <p className="text-sm text-[#8a8f98] leading-relaxed">
                Review backed claims, inspect exact line citations, or dispute unlinked work.
              </p>
            </div>

            <div className="linear-card p-6">
              <div className="text-xs font-mono text-[#8a8f98] mb-2.5 font-medium">03</div>
              <h3 className="text-base font-medium text-white mb-2">Earn the knock</h3>
              <p className="text-sm text-[#8a8f98] leading-relaxed">
                Answer technical questions on your decisions to unlock founder contact and outreach.
              </p>
            </div>
          </div>
        </section>
      </main>

      {/* Footer */}
      <footer className="border-t border-white/[0.08] py-8 px-4 md:px-8 mt-auto">
        <div className="max-w-4xl mx-auto flex flex-col sm:flex-row items-center justify-between gap-4 text-sm text-[#8a8f98]">
          <div className="flex items-center gap-1 font-mono text-xs">
            <span>Knock</span>
            <span>·</span>
            <span>Code-backed talent discovery</span>
          </div>
          <div className="flex items-center gap-6">
            <button
              type="button"
              onClick={() => setActiveFooterModal('privacy')}
              className="hover:text-white transition-colors focus-visible:outline-none focus-visible:underline"
            >
              Privacy
            </button>
            <button
              type="button"
              onClick={() => setActiveFooterModal('terms')}
              className="hover:text-white transition-colors focus-visible:outline-none focus-visible:underline"
            >
              Terms
            </button>
            <button
              type="button"
              onClick={() => setActiveFooterModal('delete')}
              className="hover:text-white transition-colors focus-visible:outline-none focus-visible:underline"
            >
              Delete my data
            </button>
            <button
              type="button"
              onClick={() => setActiveFooterModal('contact')}
              className="hover:text-white transition-colors focus-visible:outline-none focus-visible:underline"
            >
              Contact
            </button>
          </div>
        </div>
      </footer>

      {/* Android Modal (Honest PWA prompt / Coming Soon) */}
      {showAndroidModal && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 bg-black/70 backdrop-blur-sm z-50 flex items-center justify-center p-4"
        >
          <div className="bg-[#0f1013] border border-white/[0.12] rounded max-w-sm w-full p-6 text-left">
            <h3 className="text-base font-medium text-white mb-2">Android App (PWA)</h3>
            <p className="text-sm text-[#8a8f98] mb-4 leading-relaxed">
              Knock runs as an installable Progressive Web App (PWA). If your mobile browser didn&apos;t prompt automatically, open this page in Chrome, tap the menu (⋮), and select <strong className="text-white">Install app</strong> or <strong className="text-white">Add to Home screen</strong>.
            </p>
            <div className="text-xs font-mono text-[#8a8f98] bg-white/[0.03] p-3 rounded border border-white/[0.05] mb-5">
              Native APK: Coming soon. Trusted Web Activity wrapper is in progress.
            </div>
            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => setShowAndroidModal(false)}
                className="btn-secondary text-sm px-4 h-9"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Footer Info Modals */}
      {activeFooterModal && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 bg-black/70 backdrop-blur-sm z-50 flex items-center justify-center p-4"
        >
          <div className="bg-[#0f1013] border border-white/[0.12] rounded max-w-md w-full p-6 text-left">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-base font-medium text-white capitalize">{activeFooterModal.replace('-', ' ')}</h3>
              <button
                type="button"
                onClick={() => setActiveFooterModal(null)}
                className="text-[#8a8f98] hover:text-white text-sm"
              >
                ✕
              </button>
            </div>

            <div className="text-sm text-[#8a8f98] space-y-3 leading-relaxed mb-6">
              {activeFooterModal === 'privacy' && (
                <>
                  <p>
                    Knock audits only the public repositories and commits you author. We do not inspect private repositories without your explicit per-case dispute explanation.
                  </p>
                  <p>
                    Resume PDFs are parsed for technical claims and are never sold or shared with third-party recruiters.
                  </p>
                </>
              )}
              {activeFooterModal === 'terms' && (
                <>
                  <p>
                    Knock connects candidates directly with startup founders based purely on public code evidence and honest answers to design trade-offs.
                  </p>
                  <p>
                    Passing an assessment grants founder contact and share card sharing permissions under candidate rate limits.
                  </p>
                </>
              )}
              {activeFooterModal === 'delete' && (
                <>
                  <p>
                    You have total ownership of your data. You can withdraw your data processing consent, revoke all generated Share Cards, and permanently purge all stored claims, resumes, and assessment sessions at any time from your account Settings.
                  </p>
                  <p>
                    If you are logged in, go to the <Link href="/app" className="text-[#5e6ad2] hover:underline">Settings</Link> tab to delete your data immediately.
                  </p>
                </>
              )}
              {activeFooterModal === 'contact' && (
                <>
                  <p>
                    For founders looking to add technical challenges or candidates with questions:
                  </p>
                  <p className="font-mono text-white">
                    contact@knock.dev
                  </p>
                </>
              )}
            </div>

            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => setActiveFooterModal(null)}
                className="btn-secondary text-sm px-4 h-9"
              >
                Done
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
