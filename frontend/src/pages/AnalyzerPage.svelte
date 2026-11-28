<script lang="ts">
  import { untrack } from 'svelte';
  import type {
    AnalyzeResponse,
    CreateDownloadRequest,
    DownloadTaskResponse,
    QueueStats,
    SseConnectionState,
  } from '../types/api';
  import {
    ApiError,
    analyzeUrl,
    cancelDownload,
    createDownload,
    deleteDownload,
    getFileDownloadUrl,
    listDownloads,
  } from '../services/api';
  import { subscribeToDownloads, upsertDownloadTask } from '../services/sse';
  import {
    formatEta,
    formatSpeed,
    isTaskCancellable,
    isTaskTerminal,
  } from '../services/formatters';
  import UrlAnalyzerForm from '../components/UrlAnalyzerForm.svelte';
  import MediaPreviewCard from '../components/MediaPreviewCard.svelte';
  import FormatSelector from '../components/FormatSelector.svelte';
  import DownloadQueuePanel from '../components/DownloadQueuePanel.svelte';

  interface Props {
    onQueueStatsChange?: (stats: QueueStats) => void;
    onTaskSettled?: () => void;
  }

  let { onQueueStatsChange, onTaskSettled }: Props = $props();

  let url = $state('');
  let analyzing = $state(false);
  let analyzeError = $state<string | null>(null);
  let analysisResult = $state<AnalyzeResponse | null>(null);

  let submitting = $state(false);
  let submitError = $state<string | null>(null);
  let queuedTaskId = $state<string | null>(null);
  let lastCreatedTask = $state<DownloadTaskResponse | null>(null);

  let tasks = $state<DownloadTaskResponse[]>([]);
  let queueStats = $state<QueueStats | null>(null);
  let connectionState = $state<SseConnectionState>('connecting');
  let tasksLoading = $state(false);
  let tasksError = $state<string | null>(null);
  let sseError = $state<string | null>(null);
  let cancelError = $state<string | null>(null);
  let cancellingIds = $state<Set<string>>(new Set());
  let deletingIds = $state<Set<string>>(new Set());

  const queuedTask = $derived(
    queuedTaskId
      ? tasks.find((task) => task.id === queuedTaskId) ?? lastCreatedTask
      : null
  );
  const queueError = $derived(tasksError ?? cancelError ?? sseError);

  let hasSseSnapshot = false;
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
    queuedTaskId = null;
    lastCreatedTask = null;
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
    queuedTaskId = null;
    lastCreatedTask = null;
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
      lastCreatedTask = task;
      queuedTaskId = task.id;
      const existing = tasks.find((entry) => entry.id === task.id);
      if (!existing) {
        tasks = upsertDownloadTask(tasks, task);
      }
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

  async function handleCancelTask(taskId: string) {
    if (cancellingIds.has(taskId)) {
      return;
    }

    const nextStarting = new Set(cancellingIds);
    nextStarting.add(taskId);
    cancellingIds = nextStarting;
    cancelError = null;

    try {
      const updatedTask = await cancelDownload(taskId);
      const existing = tasks.find((entry) => entry.id === updatedTask.id);
      if (
        !existing ||
        (existing.status !== 'completed' &&
          existing.status !== 'failed' &&
          existing.status !== 'cancelled')
      ) {
        tasks = upsertDownloadTask(tasks, updatedTask);
      }
    } catch (err) {
      if (!isAbortError(err)) {
        cancelError = getErrorMessage(err, 'Failed to cancel download task.');
      }
    } finally {
      const nextDone = new Set(cancellingIds);
      nextDone.delete(taskId);
      cancellingIds = nextDone;
    }
  }

  async function handleDeleteTask(taskId: string) {
    if (deletingIds.has(taskId)) {
      return;
    }

    const nextDeleting = new Set(deletingIds);
    nextDeleting.add(taskId);
    deletingIds = nextDeleting;
    cancelError = null;

    try {
      await deleteDownload(taskId);
      tasks = tasks.filter((entry) => entry.id !== taskId);
      if (queuedTaskId === taskId) {
        queuedTaskId = null;
        lastCreatedTask = null;
      }
      onTaskSettled?.();
    } catch (err) {
      if (!isAbortError(err)) {
        cancelError = getErrorMessage(err, 'Failed to remove history entry.');
      }
    } finally {
      const cleaned = new Set(deletingIds);
      cleaned.delete(taskId);
      deletingIds = cleaned;
    }
  }

  async function refreshTasks(options: { initialHydration?: boolean } = {}) {
    if (tasksController) {
      tasksController.abort();
      tasksController = null;
    }

    const controller = new AbortController();
    tasksController = controller;
    tasksLoading = true;
    tasksError = null;
    cancelError = null;

    try {
      const fetchedTasks = await listDownloads(controller.signal);
      if (tasksController !== controller || controller.signal.aborted) {
        return;
      }
      if (options.initialHydration && hasSseSnapshot) {
        return;
      }
      tasks = fetchedTasks;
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

  function bannerContainerClass(status: DownloadTaskResponse['status']): string {
    switch (status) {
      case 'failed':
        return 'border-rose-500/40 bg-rose-950/30 shadow-rose-950/20';
      case 'cancelled':
      case 'cancelling':
        return 'border-slate-700 bg-slate-900/85 shadow-slate-950/30';
      case 'downloading':
      case 'processing':
        return 'border-sky-500/40 bg-sky-950/30 shadow-sky-950/20';
      case 'completed':
      case 'queued':
      default:
        return 'border-emerald-500/40 bg-emerald-950/35 shadow-emerald-950/20';
    }
  }

  function bannerHeading(status: DownloadTaskResponse['status']): string {
    switch (status) {
      case 'downloading':
        return 'Downloading Media...';
      case 'processing':
        return 'Processing Media...';
      case 'completed':
        return 'Download Completed';
      case 'cancelling':
        return 'Cancelling Download...';
      case 'cancelled':
        return 'Download Cancelled';
      case 'failed':
        return 'Download Failed';
      case 'queued':
      default:
        return 'Download Queued Successfully';
    }
  }

  function clampProgress(progress: number): number {
    if (!Number.isFinite(progress)) {
      return 0;
    }
    return Math.min(100, Math.max(0, progress));
  }

  $effect(() => {
    const unsubscribe = untrack(() => {
      void refreshTasks({ initialHydration: true });

      return subscribeToDownloads({
        onSnapshot: (event) => {
          hasSseSnapshot = true;
          tasks = event.tasks;
          queueStats = event.queue;
          sseError = null;
          tasksError = null;
          if (
            queuedTaskId !== null &&
            !event.tasks.some((entry) => entry.id === queuedTaskId)
          ) {
            queuedTaskId = null;
            lastCreatedTask = null;
          }
          onQueueStatsChange?.(event.queue);
        },
        onTaskUpdate: (event) => {
          const previous = tasks.find((entry) => entry.id === event.task.id);
          tasks = upsertDownloadTask(tasks, event.task);
          queueStats = event.queue;
          sseError = null;
          onQueueStatsChange?.(event.queue);
          if (
            previous !== undefined &&
            !isTaskTerminal(previous.status) &&
            isTaskTerminal(event.task.status)
          ) {
            onTaskSettled?.();
          }
        },
        onStateChange: (state) => {
          connectionState = state;
          if (state === 'connected') {
            sseError = null;
          }
        },
        onError: (message) => {
          sseError = message;
        },
      });
    });

    return () => {
      unsubscribe();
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
        Paste a supported media link to inspect metadata, choose a preset or exact stream, and monitor live download progress.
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
    {@const progressPct = clampProgress(queuedTask.progress)}
    {@const isCancellingCurrent =
      cancellingIds.has(queuedTask.id) || queuedTask.status === 'cancelling'}
    <section
      role="status"
      aria-live="polite"
      class={`rounded-2xl border p-5 shadow-lg ${bannerContainerClass(queuedTask.status)}`}
    >
      <div class="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div class="min-w-0 flex-1 space-y-3">
          <div class="flex flex-wrap items-center gap-2.5">
            <h3 class="text-base font-semibold text-slate-100">
              {bannerHeading(queuedTask.status)}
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

          <div class="space-y-1.5">
            <div class="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-300 tabular-nums">
              <span>Progress: <strong class="text-slate-100">{Math.round(progressPct)}%</strong></span>
              <div class="flex items-center gap-3 text-slate-400">
                <span>Speed: <strong class="text-slate-200">{formatSpeed(queuedTask.speed_bytes_per_sec)}</strong></span>
                <span>ETA: <strong class="text-slate-200">{formatEta(queuedTask.eta_seconds)}</strong></span>
              </div>
            </div>
            <div
              role="progressbar"
              aria-label="Current download progress"
              aria-valuenow={Math.round(progressPct)}
              aria-valuemin={0}
              aria-valuemax={100}
              class="h-2 w-full overflow-hidden rounded-full bg-slate-950/80 ring-1 ring-slate-800"
            >
              <div
                class={`h-full rounded-full transition-[width] duration-300 ${
                  queuedTask.status === 'failed'
                    ? 'bg-rose-500'
                    : queuedTask.status === 'completed'
                      ? 'bg-emerald-500'
                      : queuedTask.status === 'cancelled' || queuedTask.status === 'cancelling'
                        ? 'bg-slate-500'
                        : 'bg-sky-500'
                }`}
                style={`width: ${progressPct}%`}
              ></div>
            </div>
          </div>

          {#if queuedTask.error_message}
            <p class="text-xs text-rose-300">
              {queuedTask.error_message}
            </p>
          {/if}

          <dl class="grid grid-cols-1 gap-2 pt-1 text-xs sm:grid-cols-2 lg:grid-cols-5">
            <div class="rounded-lg border border-slate-700/60 bg-slate-950/55 px-3 py-2">
              <dt class="text-slate-400">Task ID</dt>
              <dd class="mt-0.5 truncate font-mono text-slate-100" title={queuedTask.id}>
                {queuedTask.id}
              </dd>
            </div>
            <div class="rounded-lg border border-slate-700/60 bg-slate-950/55 px-3 py-2">
              <dt class="text-slate-400">Status</dt>
              <dd class="mt-0.5 font-medium capitalize text-slate-100">
                {queuedTask.status}
              </dd>
            </div>
            <div class="rounded-lg border border-slate-700/60 bg-slate-950/55 px-3 py-2">
              <dt class="text-slate-400">Media Type</dt>
              <dd class="mt-0.5 font-medium capitalize text-slate-100">
                {queuedTask.media_type}
              </dd>
            </div>
            <div class="rounded-lg border border-slate-700/60 bg-slate-950/55 px-3 py-2">
              <dt class="text-slate-400">Quality / Format</dt>
              <dd class="mt-0.5 truncate font-medium text-slate-100">
                {queuedTask.format_id
                  ? `${queuedTask.format_id} (${queuedTask.quality})`
                  : queuedTask.quality}
              </dd>
            </div>
            <div class="rounded-lg border border-slate-700/60 bg-slate-950/55 px-3 py-2">
              <dt class="text-slate-400">Container</dt>
              <dd class="mt-0.5 font-medium uppercase text-slate-100">
                {queuedTask.container ?? 'Auto'}
              </dd>
            </div>
          </dl>
        </div>

        <div class="flex flex-wrap items-center gap-2 lg:shrink-0 lg:flex-col lg:items-stretch">
          {#if queuedTask.status === 'completed' && queuedTask.file_id}
            <a
              href={getFileDownloadUrl(queuedTask.file_id)}
              download
              class="inline-flex items-center justify-center gap-2 rounded-xl bg-emerald-500 px-4 py-2.5 text-sm font-semibold text-slate-950 shadow-sm shadow-emerald-500/20 transition hover:bg-emerald-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
            >
              Download file
            </a>
          {/if}

          {#if isTaskCancellable(queuedTask.status) || queuedTask.status === 'cancelling'}
            <button
              type="button"
              onclick={() => void handleCancelTask(queuedTask.id)}
              disabled={isCancellingCurrent}
              aria-label={`Cancel download ${queuedTask.title || queuedTask.id}`}
              class="inline-flex items-center justify-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/15 px-4 py-2.5 text-sm font-medium text-rose-200 transition hover:bg-rose-500/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {#if isCancellingCurrent}
                <span
                  class="h-3.5 w-3.5 animate-spin rounded-full border-2 border-rose-300 border-t-transparent"
                  aria-hidden="true"
                ></span>
                <span>Cancelling...</span>
              {:else}
                <span>Cancel</span>
              {/if}
            </button>
          {/if}

          <button
            type="button"
            onclick={handleReset}
            class="inline-flex items-center justify-center rounded-xl border border-slate-600/70 bg-slate-800/80 px-4 py-2.5 text-sm font-medium text-slate-200 transition hover:bg-slate-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
          >
            Reset / New URL
          </button>
        </div>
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

  <DownloadQueuePanel
    {tasks}
    {queueStats}
    {connectionState}
    loading={tasksLoading}
    error={queueError}
    {cancellingIds}
    {deletingIds}
    onCancel={handleCancelTask}
    onDelete={handleDeleteTask}
    onRefresh={() => void refreshTasks()}
    getDownloadUrl={getFileDownloadUrl}
  />
</div>
