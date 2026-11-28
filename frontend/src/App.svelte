<script lang="ts">
  import { untrack } from 'svelte';
  import type { HealthResponse, QueueStats } from './types/api';
  import { ApiError, getHealth } from './services/api';
  import ServerStatusBadge from './components/ServerStatusBadge.svelte';
  import AnalyzerPage from './pages/AnalyzerPage.svelte';
  import LibraryPage from './pages/LibraryPage.svelte';
  import AdminPage from './pages/AdminPage.svelte';

  type AppTab = 'downloads' | 'library' | 'admin';

  let activeTab = $state<AppTab>('downloads');
  let libraryRefreshTrigger = $state(0);
  let adminRefreshTrigger = $state(0);

  let health = $state<HealthResponse | null>(null);
  let healthLoading = $state(false);
  let healthError = $state<string | null>(null);
  let liveQueueStats = $state<QueueStats | null>(null);

  let queueEpoch = 0;
  let healthController: AbortController | null = null;

  function isAbortError(err: unknown): boolean {
    return (
      (err instanceof DOMException && err.name === 'AbortError') ||
      (err instanceof Error && err.name === 'AbortError')
    );
  }

  function onQueueStatsChange(stats: QueueStats) {
    queueEpoch += 1;
    liveQueueStats = stats;
    if (health) {
      health = {
        ...health,
        queue: stats,
      };
    }
  }

  function onTaskSettled() {
    libraryRefreshTrigger += 1;
    adminRefreshTrigger += 1;
  }

  function onLibraryMutated() {
    adminRefreshTrigger += 1;
  }

  function onAdminMutated() {
    libraryRefreshTrigger += 1;
  }

  async function fetchHealth() {
    if (healthController) {
      healthController.abort();
      healthController = null;
    }

    const controller = new AbortController();
    const epochAtStart = queueEpoch;
    healthController = controller;
    healthLoading = true;
    healthError = null;

    try {
      const response = await getHealth(controller.signal);
      if (healthController !== controller || controller.signal.aborted) {
        return;
      }
      const useLiveQueue = liveQueueStats !== null && queueEpoch > epochAtStart;
      health =
        useLiveQueue && liveQueueStats
          ? { ...response, queue: liveQueueStats }
          : response;
      if (!useLiveQueue) {
        liveQueueStats = null;
      }
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      if (healthController === controller) {
        health = null;
        healthError =
          err instanceof ApiError
            ? err.detail || err.message
            : err instanceof Error && err.message.trim()
              ? err.message
              : 'Unable to reach local server.';
      }
    } finally {
      if (healthController === controller) {
        healthController = null;
        healthLoading = false;
      }
    }
  }

  $effect(() => {
    untrack(() => {
      void fetchHealth();
    });

    return () => {
      if (healthController) {
        healthController.abort();
        healthController = null;
      }
    };
  });
</script>

<div class="flex min-h-screen flex-col bg-slate-950 text-slate-100 antialiased">
  <header class="sticky top-0 z-30 border-b border-slate-800/80 bg-slate-950/90 backdrop-blur-md">
    <div class="mx-auto flex max-w-6xl flex-col gap-3 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
      <div class="flex items-center gap-3">
        <div
          class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-sky-500/30 bg-sky-500/15 text-sky-400"
          aria-hidden="true"
        >
          <svg
            class="h-5 w-5"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path
              stroke-linecap="round"
              stroke-linejoin="round"
              d="M4 16v2a2 2 0 002 2h12a2 2 0 002-2v-2M7 10l5 5 5-5M12 15V3"
            />
          </svg>
        </div>
        <div>
          <h1 class="text-base font-semibold tracking-tight text-slate-100 sm:text-lg">
            Local Media Downloader
          </h1>
          <p class="text-xs text-slate-400">
            LAN media analyzer, live SSE queue, library &amp; storage control
          </p>
        </div>
      </div>

      <ServerStatusBadge
        {health}
        loading={healthLoading}
        error={healthError}
        onRefresh={() => void fetchHealth()}
      />
    </div>

    <div class="border-t border-slate-800/60 bg-slate-950/75">
      <nav
        aria-label="Primary sections"
        class="mx-auto flex max-w-6xl items-center gap-1.5 overflow-x-auto px-4 py-2 sm:px-6 lg:px-8"
      >
        {#each [
          { id: 'downloads' as const, label: 'Downloads & Queue' },
          { id: 'library' as const, label: 'Media Library' },
          { id: 'admin' as const, label: 'Storage & Admin' },
        ] as tab (tab.id)}
          <button
            type="button"
            onclick={() => (activeTab = tab.id)}
            aria-current={activeTab === tab.id ? 'page' : undefined}
            class={`whitespace-nowrap rounded-xl px-3.5 py-2 text-xs font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 ${
              activeTab === tab.id
                ? 'border border-sky-500/40 bg-sky-500/15 text-sky-200 shadow-sm'
                : 'border border-transparent text-slate-400 hover:bg-slate-900 hover:text-slate-200'
            }`}
          >
            {tab.label}
          </button>
        {/each}
      </nav>
    </div>
  </header>

  <main class="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 sm:py-8 lg:px-8">
    <div class={activeTab === 'downloads' ? '' : 'hidden'}>
      <AnalyzerPage {onQueueStatsChange} {onTaskSettled} />
    </div>

    {#if activeTab === 'library'}
      <LibraryPage
        active={activeTab === 'library'}
        refreshTrigger={libraryRefreshTrigger}
        {onLibraryMutated}
      />
    {/if}

    {#if activeTab === 'admin'}
      <AdminPage
        active={activeTab === 'admin'}
        refreshTrigger={adminRefreshTrigger}
        onDataMutated={onAdminMutated}
      />
    {/if}
  </main>

  <footer class="border-t border-slate-800/70 bg-slate-950/60">
    <div class="mx-auto flex max-w-6xl flex-col gap-1 px-4 py-4 text-xs text-slate-400 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
      <p>
        Local Media Downloader · Operating on your local LAN server (yt-dlp + FFmpeg + SQLite).
      </p>
      <p class="text-slate-500">
        Phase 4 · SQLite history, media library, temporary cleanup &amp; storage control
      </p>
    </div>
  </footer>
</div>
