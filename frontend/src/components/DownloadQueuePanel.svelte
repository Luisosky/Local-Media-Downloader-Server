<script lang="ts">
  import type {
    DownloadTaskResponse,
    QueueStats,
    SseConnectionState,
    TaskStatus
  } from '../types/api';
  import {
    formatBytes,
    formatEta,
    formatSpeed,
    isTaskCancellable,
    isTaskTerminal
  } from '../services/formatters';

  type FilterTab = 'all' | 'active' | 'completed' | 'stopped';

  interface Props {
    tasks: DownloadTaskResponse[];
    queueStats?: QueueStats | null;
    connectionState: SseConnectionState;
    loading?: boolean;
    error?: string | null;
    cancellingIds?: ReadonlySet<string>;
    deletingIds?: ReadonlySet<string>;
    onCancel: (taskId: string) => void;
    onDelete?: (taskId: string) => void;
    onRefresh: () => void;
    getDownloadUrl: (fileId: string) => string;
  }

  let {
    tasks,
    queueStats = null,
    connectionState,
    loading = false,
    error = null,
    cancellingIds = new Set<string>(),
    deletingIds = new Set<string>(),
    onCancel,
    onDelete,
    onRefresh,
    getDownloadUrl
  }: Props = $props();

  let activeFilter = $state<FilterTab>('all');

  function matchesFilter(task: DownloadTaskResponse, filter: FilterTab): boolean {
    switch (filter) {
      case 'active':
        return (
          task.status === 'queued' ||
          task.status === 'downloading' ||
          task.status === 'processing' ||
          task.status === 'cancelling'
        );
      case 'completed':
        return task.status === 'completed';
      case 'stopped':
        return task.status === 'failed' || task.status === 'cancelled';
      case 'all':
      default:
        return true;
    }
  }

  let activeCount = $derived(
    tasks.filter((task) => matchesFilter(task, 'active')).length
  );
  let completedCount = $derived(
    tasks.filter((task) => matchesFilter(task, 'completed')).length
  );
  let stoppedCount = $derived(
    tasks.filter((task) => matchesFilter(task, 'stopped')).length
  );

  let filterTabs = $derived([
    { id: 'all' as const, label: 'All', count: tasks.length },
    { id: 'active' as const, label: 'Active', count: activeCount },
    { id: 'completed' as const, label: 'Completed', count: completedCount },
    { id: 'stopped' as const, label: 'Stopped', count: stoppedCount }
  ]);

  let filteredTasks = $derived(
    tasks.filter((task) => matchesFilter(task, activeFilter))
  );

  let connectionMeta = $derived.by(() => {
    switch (connectionState) {
      case 'connected':
        return {
          label: 'Live (SSE)',
          pillClass: 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300',
          dotClass: 'bg-emerald-400'
        };
      case 'connecting':
        return {
          label: 'Connecting',
          pillClass: 'border-sky-500/35 bg-sky-500/10 text-sky-300',
          dotClass: 'bg-sky-400 animate-pulse'
        };
      case 'reconnecting':
        return {
          label: 'Reconnecting',
          pillClass: 'border-amber-500/35 bg-amber-500/10 text-amber-300',
          dotClass: 'bg-amber-400 animate-pulse'
        };
      case 'disconnected':
      default:
        return {
          label: 'Disconnected',
          pillClass: 'border-slate-700 bg-slate-800/80 text-slate-300',
          dotClass: 'bg-slate-400'
        };
    }
  });

  function statusBadgeClass(status: TaskStatus): string {
    switch (status) {
      case 'completed':
        return 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300';
      case 'downloading':
        return 'border-sky-500/40 bg-sky-500/15 text-sky-200';
      case 'processing':
        return 'border-amber-500/40 bg-amber-500/15 text-amber-300';
      case 'cancelling':
        return 'border-amber-500/30 bg-amber-500/10 text-amber-200';
      case 'failed':
        return 'border-rose-500/40 bg-rose-500/15 text-rose-300';
      case 'cancelled':
        return 'border-slate-600/60 bg-slate-800 text-slate-300';
      case 'queued':
      default:
        return 'border-sky-500/30 bg-sky-500/10 text-sky-300';
    }
  }

  function progressBarClass(status: TaskStatus): string {
    switch (status) {
      case 'completed':
        return 'bg-emerald-500';
      case 'failed':
        return 'bg-rose-500';
      case 'cancelled':
      case 'cancelling':
        return 'bg-slate-500';
      case 'processing':
        return 'bg-amber-400';
      case 'downloading':
      case 'queued':
      default:
        return 'bg-sky-500';
    }
  }

  function statusLabel(status: TaskStatus): string {
    switch (status) {
      case 'queued':
        return 'Queued';
      case 'downloading':
        return 'Downloading';
      case 'processing':
        return 'Processing';
      case 'cancelling':
        return 'Cancelling';
      case 'completed':
        return 'Completed';
      case 'failed':
        return 'Failed';
      case 'cancelled':
        return 'Cancelled';
    }
  }

  function clampProgress(value: number, status: TaskStatus): number {
    if (status === 'completed') {
      return 100;
    }
    if (!Number.isFinite(value)) {
      return 0;
    }
    return Math.min(100, Math.max(0, value));
  }

  function formatProgressPercent(progress: number): string {
    if (progress === 0 || progress === 100) {
      return `${Math.round(progress)}%`;
    }
    return `${progress.toFixed(1).replace(/\.0$/, '')}%`;
  }

  function formatTaskBytes(task: DownloadTaskResponse): string {
    const downloaded = task.downloaded_bytes;
    const total = task.total_bytes;

    if (task.status === 'completed' && total != null) {
      return formatBytes(total);
    }
    if (downloaded != null && total != null) {
      return `${formatBytes(downloaded)} / ${formatBytes(total)}`;
    }
    if (downloaded != null) {
      return `${formatBytes(downloaded)} downloaded`;
    }
    if (total != null) {
      return `0 B / ${formatBytes(total)}`;
    }
    return '--';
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
      minute: '2-digit'
    }).format(date);
  }
</script>

<section
  aria-labelledby="download-queue-heading"
  class="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 shadow-xl shadow-slate-950/50 sm:p-6"
>
  <div
    class="flex flex-col gap-4 border-b border-slate-800 pb-4 sm:flex-row sm:items-center sm:justify-between"
  >
    <div class="space-y-1.5">
      <div class="flex flex-wrap items-center gap-2.5">
        <h3 id="download-queue-heading" class="text-base font-semibold text-slate-100">
          Download Queue
        </h3>

        <span
          class="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium {connectionMeta.pillClass}"
          aria-live="polite"
        >
          <span class="h-1.5 w-1.5 rounded-full {connectionMeta.dotClass}" aria-hidden="true"></span>
          <span>{connectionMeta.label}</span>
        </span>
      </div>

      <p class="text-xs text-slate-400 tabular-nums">
        {#if queueStats}
          {queueStats.active} / {queueStats.max_concurrent_downloads} active · {queueStats.queued} queued
        {:else}
          -- / -- active · -- queued
        {/if}
      </p>
    </div>

    <button
      type="button"
      onclick={onRefresh}
      disabled={loading}
      aria-label="Refresh download queue"
      class="inline-flex shrink-0 items-center justify-center gap-2 self-start rounded-xl border border-slate-700 bg-slate-800/80 px-3.5 py-2 text-xs font-medium text-slate-200 transition-colors hover:border-slate-600 hover:bg-slate-800 hover:text-white disabled:cursor-not-allowed disabled:opacity-60 sm:self-auto focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
    >
      <svg
        xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2"
        stroke-linecap="round"
        stroke-linejoin="round"
        class="h-3.5 w-3.5 {loading ? 'animate-spin text-sky-400' : 'text-slate-400'}"
        aria-hidden="true"
      >
        <path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8" />
        <path d="M21 3v5h-5" />
      </svg>
      <span>{loading ? 'Refreshing…' : 'Refresh'}</span>
    </button>
  </div>

  <div class="mt-4 flex flex-wrap items-center justify-between gap-3">
    <div
      role="tablist"
      aria-label="Filter download tasks"
      class="inline-flex flex-wrap gap-1 rounded-xl border border-slate-800 bg-slate-950/75 p-1"
    >
      {#each filterTabs as tab (tab.id)}
        {@const isSelected = activeFilter === tab.id}
        <button
          type="button"
          role="tab"
          aria-selected={isSelected}
          onclick={() => {
            activeFilter = tab.id;
          }}
          class="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 {isSelected
            ? 'bg-slate-800 text-slate-100 shadow-sm'
            : 'text-slate-400 hover:text-slate-200'}"
        >
          <span>{tab.label}</span>
          <span
            class="rounded-full px-1.5 py-0.5 text-[11px] tabular-nums {isSelected
              ? 'bg-slate-700 text-slate-200'
              : 'bg-slate-900 text-slate-500'}"
          >
            {tab.count}
          </span>
        </button>
      {/each}
    </div>
  </div>

  {#if error}
    <div
      role="alert"
      class="mt-4 flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-950/45 px-4 py-3 text-sm text-rose-200"
    >
      <svg
        xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2"
        stroke-linecap="round"
        stroke-linejoin="round"
        class="mt-0.5 h-4 w-4 shrink-0 text-rose-400"
        aria-hidden="true"
      >
        <circle cx="12" cy="12" r="10" />
        <path d="m15 9-6 6" />
        <path d="m9 9 6 6" />
      </svg>
      <p class="leading-relaxed break-words">{error}</p>
    </div>
  {/if}

  {#if loading && tasks.length === 0}
    <div class="flex items-center justify-center gap-2.5 py-10 text-sm text-slate-400">
      <span
        class="h-4 w-4 animate-spin rounded-full border-2 border-sky-400 border-t-transparent"
        aria-hidden="true"
      ></span>
      <span>Loading download queue…</span>
    </div>
  {:else if tasks.length === 0 && !error}
    <div
      class="mt-4 rounded-xl border border-dashed border-slate-800 bg-slate-950/40 px-4 py-9 text-center"
    >
      <p class="text-sm font-medium text-slate-300">No download tasks yet.</p>
      <p class="mt-1 text-xs text-slate-500">
        Analyze a media URL above and click Queue Download to watch live progress here.
      </p>
    </div>
  {:else if filteredTasks.length === 0}
    <div
      class="mt-4 rounded-xl border border-dashed border-slate-800 bg-slate-950/40 px-4 py-8 text-center"
    >
      <p class="text-sm font-medium text-slate-300">
        No tasks match the {activeFilter} filter.
      </p>
      <button
        type="button"
        onclick={() => {
          activeFilter = 'all';
        }}
        class="mt-3 inline-flex items-center rounded-lg border border-slate-700 bg-slate-800/80 px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-slate-600 hover:bg-slate-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400"
      >
        Show all tasks
      </button>
    </div>
  {:else}
    <ul class="mt-4 space-y-3">
      {#each filteredTasks as task (task.id)}
        {@const progress = clampProgress(task.progress, task.status)}
        {@const isTerminal = isTaskTerminal(task.status)}
        {@const isCancelling = cancellingIds.has(task.id) || task.status === 'cancelling'}
        {@const showCancel = !isTerminal && (isTaskCancellable(task.status) || isCancelling)}

        <li class="rounded-xl border border-slate-800/90 bg-slate-950/65 p-4 transition-colors">
          <div class="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
            <div class="min-w-0 flex-1 space-y-1.5">
              <div class="flex flex-wrap items-center gap-2">
                <span
                  class="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium {statusBadgeClass(task.status)}"
                >
                  {#if task.status === 'downloading' || task.status === 'processing'}
                    <span
                      class="h-1.5 w-1.5 rounded-full bg-current animate-pulse"
                      aria-hidden="true"
                    ></span>
                  {/if}
                  <span>{statusLabel(task.status)}</span>
                </span>

                <h4 class="min-w-0 max-w-full truncate text-sm font-semibold text-slate-100" title={task.title || task.url}>
                  {task.title || task.url}
                </h4>
              </div>

              {#if task.title}
                <p class="truncate text-xs text-slate-500" title={task.url}>
                  {task.url}
                </p>
              {/if}

              <div class="flex flex-wrap items-center gap-1.5 pt-0.5 text-[11px] text-slate-300">
                <span
                  class="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 font-mono text-slate-400"
                  title={task.id}
                >
                  {task.id.slice(0, 8)}
                </span>
                <span
                  class="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 capitalize"
                >
                  {task.media_type}
                </span>
                <span class="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5">
                  {task.format_id ? `${task.format_id} (${task.quality})` : task.quality}
                </span>
                <span class="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 uppercase">
                  {task.container ?? 'auto'}
                </span>
                <span class="px-1 text-slate-500">
                  {formatTimestamp(task.created_at)}
                </span>
              </div>
            </div>

            <div class="flex shrink-0 flex-wrap items-center gap-2">
              {#if showCancel}
                <button
                  type="button"
                  onclick={() => onCancel(task.id)}
                  disabled={isCancelling}
                  aria-busy={isCancelling}
                  aria-label={isCancelling
                    ? `Cancelling ${task.title || task.url}`
                    : `Cancel ${task.title || task.url}`}
                  class="inline-flex items-center gap-1.5 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-200 transition-colors hover:border-rose-400/60 hover:bg-rose-500/20 disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-950"
                >
                  {#if isCancelling}
                    <svg
                      xmlns="http://www.w3.org/2000/svg"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="2.5"
                      class="h-3.5 w-3.5 animate-spin"
                      aria-hidden="true"
                    >
                      <circle cx="12" cy="12" r="10" class="opacity-25" />
                      <path d="M12 2a10 10 0 0 1 10 10" class="opacity-90" />
                    </svg>
                    <span>Cancelling…</span>
                  {:else}
                    <svg
                      xmlns="http://www.w3.org/2000/svg"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="2"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      class="h-3.5 w-3.5"
                      aria-hidden="true"
                    >
                      <path d="M18 6 6 18" />
                      <path d="m6 6 12 12" />
                    </svg>
                    <span>Cancel</span>
                  {/if}
                </button>
              {/if}

              {#if task.status === 'completed' && task.file_id}
                <a
                  href={getDownloadUrl(task.file_id)}
                  download
                  class="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 py-1.5 text-xs font-semibold text-slate-950 shadow-sm shadow-emerald-500/20 transition-colors hover:bg-emerald-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-950"
                >
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="2"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    class="h-3.5 w-3.5"
                    aria-hidden="true"
                  >
                    <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                    <polyline points="7 10 12 15 17 10" />
                    <line x1="12" x2="12" y1="15" y2="3" />
                  </svg>
                  <span>Download file</span>
                </a>
              {/if}

              {#if isTerminal && onDelete}
                <button
                  type="button"
                  onclick={() => onDelete(task.id)}
                  disabled={deletingIds.has(task.id)}
                  aria-label={`Remove ${task.title || task.id} from history`}
                  class="inline-flex items-center gap-1 rounded-xl border border-slate-700 bg-slate-800/80 px-2.5 py-1.5 text-xs font-medium text-slate-300 transition-colors hover:border-rose-500/40 hover:bg-rose-500/15 hover:text-rose-200 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <span>{deletingIds.has(task.id) ? 'Removing...' : 'Remove'}</span>
                </button>
              {/if}
            </div>
          </div>

          <div class="mt-3 space-y-1.5">
            <div
              role="progressbar"
              aria-label={`Download progress for ${task.title || task.url}`}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(progress)}
              class="h-2 w-full overflow-hidden rounded-full bg-slate-800/90"
            >
              <div
                class="h-full rounded-full transition-[width] duration-200 ease-out {progressBarClass(task.status)}"
                style={`width: ${progress}%`}
              ></div>
            </div>

            <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-xs text-slate-400 tabular-nums">
              <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span class="font-semibold text-slate-200">{formatProgressPercent(progress)}</span>
                <span>{formatTaskBytes(task)}</span>
              </div>

              {#if !isTerminal}
                <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span>Speed: <strong class="font-medium text-slate-200">{formatSpeed(task.speed_bytes_per_sec)}</strong></span>
                  <span>ETA: <strong class="font-medium text-slate-200">{formatEta(task.eta_seconds)}</strong></span>
                </div>
              {/if}
            </div>
          </div>

          {#if task.error_message}
            <div
              role="alert"
              class="mt-3 rounded-lg border border-rose-500/35 bg-rose-950/40 px-3 py-2 text-xs text-rose-200"
            >
              {task.error_message}
            </div>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
</section>
