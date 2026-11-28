<script lang="ts">
  import { untrack } from 'svelte';
  import type { HealthResponse } from './types/api';
  import { ApiError, getHealth } from './services/api';
  import ServerStatusBadge from './components/ServerStatusBadge.svelte';
  import AnalyzerPage from './pages/AnalyzerPage.svelte';

  let health = $state<HealthResponse | null>(null);
  let healthLoading = $state(false);
  let healthError = $state<string | null>(null);

  let healthController: AbortController | null = null;

  function isAbortError(err: unknown): boolean {
    return (
      (err instanceof DOMException && err.name === 'AbortError') ||
      (err instanceof Error && err.name === 'AbortError')
    );
  }

  async function fetchHealth() {
    if (healthController) {
      healthController.abort();
      healthController = null;
    }

    const controller = new AbortController();
    healthController = controller;
    healthLoading = true;
    healthError = null;

    try {
      const response = await getHealth(controller.signal);
      if (healthController !== controller || controller.signal.aborted) {
        return;
      }
      health = response;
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
            LAN media analyzer &amp; download queue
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
  </header>

  <main class="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 sm:py-8 lg:px-8">
    <AnalyzerPage />
  </main>

  <footer class="border-t border-slate-800/70 bg-slate-950/60">
    <div class="mx-auto flex max-w-6xl flex-col gap-1 px-4 py-4 text-xs text-slate-400 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
      <p>
        Local Media Downloader · Operating on your local LAN server (yt-dlp + FFmpeg).
      </p>
      <p class="text-slate-500">
        Phase 2 UI · Live SSE download progress arrives in Phase 3
      </p>
    </div>
  </footer>
</div>
