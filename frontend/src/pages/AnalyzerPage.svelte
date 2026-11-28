<script lang="ts">
  import { untrack } from 'svelte';
  import type {
    AnalyzeResponse,
    CreateDownloadRequest,
    DownloadTaskResponse,
  } from '../types/api';
  import {
    ApiError,
    analyzeUrl,
    createDownload,
    listDownloads,
  } from '../services/api';
  import UrlAnalyzerForm from '../components/UrlAnalyzerForm.svelte';
  import MediaPreviewCard from '../components/MediaPreviewCard.svelte';
  import FormatSelector from '../components/FormatSelector.svelte';

  let url = $state('');
  let analyzing = $state(false);
  let analyzeError = $state<string | null>(null);
  let analysisResult = $state<AnalyzeResponse | null>(null);

  let submitting = $state(false);
  let submitError = $state<string | null>(null);
  let queuedTask = $state<DownloadTaskResponse | null>(null);

  let recentTasks = $state<DownloadTaskResponse[]>([]);
  let tasksLoading = $state(false);
  let tasksError = $state<string | null>(null);

  const visibleTasks = $derived(recentTasks.slice(0, 10));

  let analyzeController: AbortController | null = null;
  let submitController: AbortController | null = null;
  let tasksController: AbortController | null = null;

  function isAbortError(err: unknown): boolean {
    return (
      (err instanceof DOMException && err.name === 'AbortError') ||
      (err instanceof Error && err.name === 'AbortError')
    );
  }

  function getErrorMessage(err: unknown, fallback: string): string {
    if (err instanceof ApiError) {
      return err.detail || err.message || fallback;
    }
    if (err instanceof Error && err.message.trim()) {
      return err.message;
    }
    return fallback;
  }

  function abortInFlightAnalysis() {
    if (analyzeController) {
      analyzeController.abort();
      analyzeController = null;
    }
  }

  function handleUrlChange(nextUrl: string) {
    url = nextUrl;
    if (analyzeError) {
      analyzeError = null;
    }
  }

  async function handleAnalyze(targetUrl: string) {
    const trimmedUrl = targetUrl.trim();
    url = trimmedUrl;

    abortInFlightAnalysis();

    if (!trimmedUrl) {
      analyzing = false;
      analyzeError = 'Please enter a valid media URL.';
      return;
    }

    const controller = new AbortController();
    analyzeController = controller;
    analyzing = true;
    analyzeError = null;
    submitError = null;
    queuedTask = null;
    analysisResult = null;

    try {
      const response = await analyzeUrl(trimmedUrl, controller.signal);
      if (analyzeController !== controller || controller.signal.aborted) {
        return;
      }
      analysisResult = response;
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      if (analyzeController === controller) {
        analyzeError = getErrorMessage(err, 'Failed to analyze URL.');
      }
    } finally {
      if (analyzeController === controller) {
        analyzeController = null;
        analyzing = false;
      }
    }
  }

  function handleReset() {
    abortInFlightAnalysis();
    if (submitController) {
      submitController.abort();
      submitController = null;
    }
    url = '';
    analyzing = false;
    analyzeError = null;
    analysisResult = null;
    submitting = false;
    submitError = null;
    queuedTask = null;
  }

  async function handleSubmit(payload: CreateDownloadRequest) {
    if (submitController) {
      submitController.abort();
      submitController = null;
    }

    const controller = new AbortController();
    submitController = controller;
    submitting = true;
    submitError = null;

    try {
      const task = await createDownload(payload, controller.signal);
      if (submitController !== controller || controller.signal.aborted) {
        return;
      }
      queuedTask = task;
      void refreshRecentTasks();
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      if (submitController === controller) {
        submitError = getErrorMessage(err, 'Failed to queue download task.');
      }
    } finally {
      if (submitController === controller) {
        submitController = null;
        submitting = false;
      }
    }
  }

  async function refreshRecentTasks() {
    if (tasksController) {
      tasksController.abort();
      tasksController = null;
    }

    const controller = new AbortController();
    tasksController = controller;
    tasksLoading = true;
    tasksError = null;

    try {
      const tasks = await listDownloads(controller.signal);
      if (tasksController !== controller || controller.signal.aborted) {
        return;
      }
      recentTasks = tasks;
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      if (tasksController === controller) {
        tasksError = getErrorMessage(err, 'Failed to load queued tasks.');
      }
    } finally {
      if (tasksController === controller) {
        tasksController = null;
        tasksLoading = false;
      }
    }
  }

  function statusBadgeClass(status: DownloadTaskResponse['status']): string {
    switch (status) {
      case 'completed':
        return 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300';
      case 'downloading':
      case 'processing':
        return 'border-amber-500/40 bg-amber-500/15 text-amber-300';
      case 'failed':
        return 'border-rose-500/40 bg-rose-500/15 text-rose-300';
      case 'cancelling':
      case 'cancelled':
        return 'border-slate-600/60 bg-slate-800 text-slate-300';
      case 'queued':
      default:
        return 'border-sky-500/40 bg-sky-500/15 text-sky-300';
    }
  }

  function formatTimestamp(isoString: string): string {
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) {
      return isoString;
    }
    return new Intl.DateTimeFormat(undefined, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    }).format(date);
  }

  $effect(() => {
    untrack(() => {
      void refreshRecentTasks();
    });

    return () => {
      abortInFlightAnalysis();
      if (submitController) {
        submitController.abort();
        submitController = null;
      }
      if (tasksController) {
        tasksController.abort();
        tasksController = null;
      }
    };
  });
</script>

<div class="space-y-8">
  <section aria-label="Media URL analyzer" class="space-y-4">
    <div class="space-y-1">
      <h2 class="text-xl font-semibold tracking-tight text-slate-100 sm:text-2xl">
        Analyze &amp; Queue Media
      </h2>
      <p class="text-sm text-slate-400">
        Paste a supported media link to inspect metadata, choose a preset or exact stream, and queue the download on your local server.
      </p>
    </div>

    <UrlAnalyzerForm
      {url}
      loading={analyzing}
      error={analyzeError}
      onUrlChange={handleUrlChange}
      onAnalyze={handleAnalyze}
      onReset={handleReset}
    />
  </section>

  {#if analyzing && !analysisResult}
    <section
      aria-live="polite"
      class="rounded-2xl border border-slate-800 bg-slate-900/80 p-6 shadow-xl shadow-slate-950/50"
    >
      <div class="flex items-center gap-3">
        <span
          class="h-5 w-5 shrink-0 animate-spin rounded-full border-2 border-sky-400 border-t-transparent"
          aria-hidden="true"
        ></span>
        <div>
          <p class="text-sm font-medium text-slate-100">Analyzing media URL...</p>
          <p class="text-xs text-slate-400">
            Extracting title, thumbnail, and available formats from the local server.
          </p>
        </div>
      </div>
    </section>
  {/if}

  {#if queuedTask}
    <section
      role="status"
      aria-live="polite"
      class="rounded-2xl border border-emerald-500/40 bg-emerald-950/35 p-5 shadow-lg shadow-emerald-950/20"
    >
      <div class="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div class="min-w-0 space-y-2">
          <div class="flex flex-wrap items-center gap-2.5">
            <span
              class="inline-flex h-6 w-6 items-center justify-center rounded-full bg-emerald-500/20 text-emerald-300"
              aria-hidden="true"
            >
              <svg class="h-4 w-4" viewBox="0 0 20 20" fill="currentColor">
                <path
                  fill-rule="evenodd"
                  d="M16.704 5.29a1 1 0 010 1.414l-7.25 7.25a1 1 0 01-1.414 0l-3.25-3.25a1 1 0 111.414-1.414L8.75 11.836l6.54-6.546a1 1 0 011.414 0z"
                  clip-rule="evenodd"
                />
              </svg>
            </span>
            <h3 class="text-base font-semibold text-emerald-200">
              Download Queued Successfully
            </h3>
            <span
              class={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium capitalize ${statusBadgeClass(queuedTask.status)}`}
            >
              {queuedTask.status}
            </span>
          </div>

          {#if queuedTask.title}
            <p class="truncate text-sm font-medium text-slate-100">
              {queuedTask.title}
            </p>
          {/if}

          <dl class="grid grid-cols-1 gap-2 pt-1 text-xs sm:grid-cols-2 lg:grid-cols-5">
            <div class="rounded-lg border border-emerald-500/20 bg-slate-950/50 px-3 py-2">
              <dt class="text-slate-400">Task ID</dt>
              <dd class="mt-0.5 truncate font-mono text-slate-100" title={queuedTask.id}>
                {queuedTask.id}
              </dd>
            </div>
            <div class="rounded-lg border border-emerald-500/20 bg-slate-950/50 px-3 py-2">
              <dt class="text-slate-400">Status</dt>
              <dd class="mt-0.5 font-medium capitalize text-emerald-300">
                {queuedTask.status}
              </dd>
            </div>
            <div class="rounded-lg border border-emerald-500/20 bg-slate-950/50 px-3 py-2">
              <dt class="text-slate-400">Media Type</dt>
              <dd class="mt-0.5 font-medium capitalize text-slate-100">
                {queuedTask.media_type}
              </dd>
            </div>
            <div class="rounded-lg border border-emerald-500/20 bg-slate-950/50 px-3 py-2">
              <dt class="text-slate-400">Quality / Format</dt>
              <dd class="mt-0.5 truncate font-medium text-slate-100">
                {queuedTask.format_id
                  ? `${queuedTask.format_id} (${queuedTask.quality})`
                  : queuedTask.quality}
              </dd>
            </div>
            <div class="rounded-lg border border-emerald-500/20 bg-slate-950/50 px-3 py-2">
              <dt class="text-slate-400">Container</dt>
              <dd class="mt-0.5 font-medium uppercase text-slate-100">
                {queuedTask.container ?? 'Auto'}
              </dd>
            </div>
          </dl>
        </div>

        <button
          type="button"
          onclick={handleReset}
          class="inline-flex shrink-0 items-center justify-center rounded-xl border border-emerald-400/40 bg-emerald-500/15 px-4 py-2.5 text-sm font-medium text-emerald-200 transition hover:bg-emerald-500/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
        >
          Reset / New URL
        </button>
      </div>
    </section>
  {/if}

  {#if analysisResult}
    <section
      aria-label="Media preview and format selection"
      class="grid grid-cols-1 items-start gap-6 lg:grid-cols-12"
    >
      <div class="lg:col-span-5">
        <MediaPreviewCard media={analysisResult} />
      </div>
      <div class="lg:col-span-7">
        <FormatSelector
          media={analysisResult}
          {submitting}
          {submitError}
          onSubmit={handleSubmit}
        />
      </div>
    </section>
  {/if}

  <!-- TODO(Phase 3): Subscribe to SSE stream for live download progress, speed/ETA updates, and cancel controls. -->
  <section
    aria-labelledby="recent-tasks-heading"
    class="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 shadow-xl shadow-slate-950/50 sm:p-6"
  >
    <div class="flex flex-col gap-3 border-b border-slate-800 pb-4 sm:flex-row sm:items-center sm:justify-between">
      <div class="space-y-1">
        <div class="flex items-center gap-2.5">
          <h3 id="recent-tasks-heading" class="text-base font-semibold text-slate-100">
            Recent Queued Tasks
          </h3>
          <span class="rounded-full border border-slate-700 bg-slate-800 px-2 py-0.5 text-xs font-medium text-slate-300">
            {recentTasks.length}
          </span>
        </div>
        <p class="text-xs text-slate-400">
          Queue snapshot from the server. Live SSE progress streaming and task cancellation will be added in Phase 3.
        </p>
      </div>

      <button
        type="button"
        onclick={() => void refreshRecentTasks()}
        disabled={tasksLoading}
        aria-label="Refresh recent queued tasks"
        class="inline-flex shrink-0 items-center justify-center gap-2 self-start rounded-xl border border-slate-700 bg-slate-800/80 px-3.5 py-2 text-xs font-medium text-slate-200 transition hover:border-slate-600 hover:bg-slate-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900 disabled:cursor-not-allowed disabled:opacity-60 sm:self-auto"
      >
        <svg
          class={`h-3.5 w-3.5 ${tasksLoading ? 'animate-spin text-sky-400' : 'text-slate-400'}`}
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          aria-hidden="true"
        >
          <path
            stroke-linecap="round"
            stroke-linejoin="round"
            d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
          />
        </svg>
        {tasksLoading ? 'Refreshing...' : 'Refresh'}
      </button>
    </div>

    {#if tasksError}
      <div
        role="alert"
        class="mt-4 rounded-xl border border-rose-500/40 bg-rose-950/35 px-4 py-3 text-sm text-rose-200"
      >
        {tasksError}
      </div>
    {/if}

    {#if tasksLoading && recentTasks.length === 0}
      <div class="py-8 text-center text-sm text-slate-400">
        Loading recent queued tasks...
      </div>
    {:else if recentTasks.length === 0 && !tasksError}
      <div class="mt-4 rounded-xl border border-dashed border-slate-800 bg-slate-950/40 px-4 py-8 text-center">
        <p class="text-sm font-medium text-slate-300">No download tasks queued yet.</p>
        <p class="mt-1 text-xs text-slate-500">
          Analyze a URL above and click Queue Download to add a task.
        </p>
      </div>
    {:else if visibleTasks.length > 0}
      <ul class="mt-4 divide-y divide-slate-800/80">
        {#each visibleTasks as task (task.id)}
          <li class="py-3.5 first:pt-1 last:pb-1">
            <div class="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <div class="min-w-0 space-y-1">
                <div class="flex flex-wrap items-center gap-2">
                  <span
                    class={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium capitalize ${statusBadgeClass(task.status)}`}
                  >
                    {task.status}
                  </span>
                  <p class="truncate text-sm font-medium text-slate-100">
                    {task.title || task.url}
                  </p>
                </div>
                {#if task.title}
                  <p class="truncate text-xs text-slate-500">{task.url}</p>
                {/if}
                {#if task.error_message}
                  <p class="text-xs text-rose-300">{task.error_message}</p>
                {/if}
              </div>

              <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-400 sm:shrink-0 sm:justify-end">
                <span class="rounded bg-slate-800/80 px-2 py-0.5 font-mono text-slate-300" title={task.id}>
                  {task.id.slice(0, 8)}
                </span>
                <span class="capitalize">{task.media_type}</span>
                <span>
                  {task.format_id ? `${task.format_id} (${task.quality})` : task.quality}
                </span>
                <span class="uppercase">{task.container ?? 'auto'}</span>
                <span class="tabular-nums text-slate-300">
                  {Math.round(task.progress)}%
                </span>
                <span class="text-slate-500">{formatTimestamp(task.created_at)}</span>
              </div>
            </div>
          </li>
        {/each}
      </ul>

      {#if recentTasks.length > visibleTasks.length}
        <p class="mt-3 border-t border-slate-800/80 pt-3 text-xs text-slate-500">
          Showing {visibleTasks.length} most recent tasks out of {recentTasks.length}.
        </p>
      {/if}
    {/if}
  </section>
</div>
