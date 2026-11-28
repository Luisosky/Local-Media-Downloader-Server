<script lang="ts">
  import { untrack } from 'svelte';
  import type {
    DownloadTaskResponse,
    StorageStatsResponse,
    TaskStatus,
  } from '../types/api';
  import {
    ApiError,
    clearDownloadHistory,
    deleteDownload,
    getFileDownloadUrl,
    getStorageStats,
    listDownloadsHistory,
    pruneStorage,
    runStorageCleanup,
  } from '../services/api';
  import {
    formatBytes,
    formatDateTime,
    isTaskTerminal,
  } from '../services/formatters';

  interface Props {
    active?: boolean;
    refreshTrigger?: number;
    onDataMutated?: () => void;
  }

  let { active = true, refreshTrigger = 0, onDataMutated }: Props = $props();

  const HISTORY_PAGE_SIZE = 15;

  let stats = $state<StorageStatsResponse | null>(null);
  let statsLoading = $state(false);
  let statsError = $state<string | null>(null);

  let cleanupRunning = $state(false);
  let cleanTemporary = $state(true);
  let cleanOrphans = $state(false);
  let pruneMissingRecords = $state(false);

  let pruneMode = $state<'keep_latest' | 'older_than_days' | 'target_free_mb'>('keep_latest');
  let pruneValue = $state<number | string | null>(20);
  let confirmPrune = $state(false);
  let pruneRunning = $state(false);

  let feedbackMessage = $state<string | null>(null);
  let actionError = $state<string | null>(null);

  let historyTasks = $state<DownloadTaskResponse[]>([]);
  let historyTotal = $state(0);
  let historyLoading = $state(false);
  let historyStatusFilter = $state<'all' | TaskStatus>('all');
  let historySearch = $state('');
  let historyPage = $state(0);
  let clearingHistory = $state(false);
  let confirmClearMode = $state<'none' | 'all' | 'failed' | 'cancelled'>('none');
  let deletingTaskIds = $state<Set<string>>(new Set());

  let statsController: AbortController | null = null;
  let historyController: AbortController | null = null;
  let searchTimer: ReturnType<typeof setTimeout> | null = null;

  const historyTotalPages = $derived(
    Math.max(1, Math.ceil(historyTotal / HISTORY_PAGE_SIZE)),
  );

  const pruneBounds = $derived.by(() => {
    switch (pruneMode) {
      case 'keep_latest':
        return { min: 0, max: 10000 };
      case 'older_than_days':
        return { min: 0, max: 3650 };
      case 'target_free_mb':
        return { min: 1, max: 1048576 };
    }
  });

  function parsePruneValue(raw: number | string | null | undefined): number | null {
    if (raw === null || raw === undefined) {
      return null;
    }
    const text = String(raw).trim();
    if (!text) {
      return null;
    }
    const parsed = Number(text);
    if (!Number.isFinite(parsed) || !Number.isInteger(parsed)) {
      return null;
    }
    if (parsed < pruneBounds.min || parsed > pruneBounds.max) {
      return null;
    }
    return parsed;
  }

  const parsedPruneValue = $derived(parsePruneValue(pruneValue));

  function formatSweepDuration(seconds: number): string {
    if (seconds < 60) {
      return `${seconds}s`;
    }
    const minutes = Math.round(seconds / 60);
    return `${minutes} min`;
  }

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

  function statusPillClass(status: StorageStatsResponse['status']): string {
    switch (status) {
      case 'critical':
        return 'border-rose-500/45 bg-rose-500/15 text-rose-200';
      case 'warning':
        return 'border-amber-500/45 bg-amber-500/15 text-amber-200';
      case 'ok':
      default:
        return 'border-emerald-500/45 bg-emerald-500/15 text-emerald-200';
    }
  }

  function taskBadgeClass(status: TaskStatus): string {
    switch (status) {
      case 'completed':
        return 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300';
      case 'failed':
        return 'border-rose-500/40 bg-rose-500/15 text-rose-300';
      case 'cancelled':
      case 'cancelling':
        return 'border-slate-600/60 bg-slate-800 text-slate-300';
      case 'downloading':
      case 'processing':
        return 'border-sky-500/40 bg-sky-500/15 text-sky-200';
      case 'queued':
      default:
        return 'border-amber-500/40 bg-amber-500/15 text-amber-200';
    }
  }

  function barColorClass(percent: number): string {
    if (percent >= 90) {
      return 'bg-rose-500';
    }
    if (percent >= 75) {
      return 'bg-amber-400';
    }
    return 'bg-sky-500';
  }

  async function fetchStats() {
    if (statsController) {
      statsController.abort();
      statsController = null;
    }

    const controller = new AbortController();
    statsController = controller;
    statsLoading = true;
    statsError = null;

    try {
      const response = await getStorageStats(controller.signal);
      if (statsController !== controller || controller.signal.aborted) {
        return;
      }
      stats = response;
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      if (statsController === controller) {
        statsError = getErrorMessage(err, 'Failed to load storage statistics.');
      }
    } finally {
      if (statsController === controller) {
        statsController = null;
        statsLoading = false;
      }
    }
  }

  async function fetchHistory() {
    if (historyController) {
      historyController.abort();
      historyController = null;
    }

    const controller = new AbortController();
    historyController = controller;
    historyLoading = true;
    actionError = null;

    try {
      const result = await listDownloadsHistory(
        {
          status: historyStatusFilter === 'all' ? undefined : historyStatusFilter,
          q: historySearch.trim() || undefined,
          limit: HISTORY_PAGE_SIZE,
          offset: historyPage * HISTORY_PAGE_SIZE,
        },
        controller.signal,
      );

      if (historyController !== controller || controller.signal.aborted) {
        return;
      }

      if (historyPage > 0 && result.items.length === 0 && result.total > 0) {
        historyTotal = result.total;
        historyPage = Math.max(0, Math.ceil(result.total / HISTORY_PAGE_SIZE) - 1);
        historyController = null;
        historyLoading = false;
        void fetchHistory();
        return;
      }

      historyTasks = result.items;
      historyTotal = result.total;
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      if (historyController === controller) {
        actionError = getErrorMessage(err, 'Failed to load SQLite download history.');
      }
    } finally {
      if (historyController === controller) {
        historyController = null;
        historyLoading = false;
      }
    }
  }

  async function refreshAll() {
    await Promise.all([fetchStats(), fetchHistory()]);
  }

  async function handleRunCleanup(overrides?: {
    clean_temporary?: boolean;
    clean_orphans?: boolean;
    prune_missing_records?: boolean;
  }) {
    if (cleanupRunning) {
      return;
    }

    const payload = overrides ?? {
      clean_temporary: cleanTemporary,
      clean_orphans: cleanOrphans,
      prune_missing_records: pruneMissingRecords,
    };

    cleanupRunning = true;
    actionError = null;
    feedbackMessage = null;

    try {
      const res = await runStorageCleanup(payload);
      stats = res.storage;
      feedbackMessage = `Cleanup complete: ${res.removed_temp_items} temp item(s), ${res.removed_orphan_files} orphan file(s), ${res.pruned_missing_records} missing DB record(s) removed (${formatBytes(res.freed_bytes)} freed).`;
      onDataMutated?.();
      await fetchHistory();
    } catch (err) {
      actionError = getErrorMessage(err, 'Storage cleanup failed.');
    } finally {
      cleanupRunning = false;
    }
  }

  async function handlePruneSubmit() {
    if (pruneRunning) {
      return;
    }

    const numericValue = parsePruneValue(pruneValue);
    if (numericValue === null) {
      confirmPrune = false;
      actionError = `Enter a whole number between ${pruneBounds.min} and ${pruneBounds.max}.`;
      return;
    }

    pruneRunning = true;
    actionError = null;
    feedbackMessage = null;

    try {
      const payload =
        pruneMode === 'keep_latest'
          ? { keep_latest: numericValue }
          : pruneMode === 'older_than_days'
            ? { older_than_days: numericValue }
            : { target_free_mb: numericValue };

      const res = await pruneStorage(payload);
      stats = res.storage;
      confirmPrune = false;
      feedbackMessage = `Pruned ${res.deleted_files} media file(s), reclaiming ${formatBytes(res.freed_bytes)}.`;
      onDataMutated?.();
      await fetchHistory();
    } catch (err) {
      actionError = getErrorMessage(err, 'Library prune failed.');
    } finally {
      pruneRunning = false;
    }
  }

  async function handleDeleteHistoryTask(taskId: string) {
    if (deletingTaskIds.has(taskId)) {
      return;
    }
    const next = new Set(deletingTaskIds);
    next.add(taskId);
    deletingTaskIds = next;
    actionError = null;

    try {
      await deleteDownload(taskId);
      onDataMutated?.();
      await refreshAll();
    } catch (err) {
      actionError = getErrorMessage(err, 'Failed to delete history entry.');
    } finally {
      const cleaned = new Set(deletingTaskIds);
      cleaned.delete(taskId);
      deletingTaskIds = cleaned;
    }
  }

  async function handleClearHistory(mode: 'all' | 'failed' | 'cancelled') {
    if (clearingHistory) {
      return;
    }
    clearingHistory = true;
    actionError = null;
    feedbackMessage = null;

    try {
      const status = mode === 'all' ? undefined : mode;
      const res = await clearDownloadHistory(status);
      confirmClearMode = 'none';
      feedbackMessage = `Cleared ${res.deleted_count} history record(s) from SQLite.`;
      onDataMutated?.();
      historyPage = 0;
      await refreshAll();
    } catch (err) {
      actionError = getErrorMessage(err, 'Failed to clear history.');
    } finally {
      clearingHistory = false;
    }
  }

  function handleHistorySearchInput(event: Event) {
    const target = event.currentTarget as HTMLInputElement;
    historySearch = target.value;
    historyPage = 0;
    if (searchTimer !== null) {
      clearTimeout(searchTimer);
    }
    searchTimer = setTimeout(() => {
      searchTimer = null;
      void fetchHistory();
    }, 220);
  }

  function handleHistoryStatusChange(event: Event) {
    const target = event.currentTarget as HTMLSelectElement;
    historyStatusFilter = target.value as 'all' | TaskStatus;
    historyPage = 0;
    void fetchHistory();
  }

  $effect(() => {
    const isActive = active;
    const trigger = refreshTrigger;
    if (isActive) {
      untrack(() => {
        void trigger;
        void refreshAll();
      });
    }
  });

  $effect(() => {
    return () => {
      if (statsController) {
        statsController.abort();
        statsController = null;
      }
      if (historyController) {
        historyController.abort();
        historyController = null;
      }
      if (searchTimer !== null) {
        clearTimeout(searchTimer);
        searchTimer = null;
      }
    };
  });
</script>

<div class="space-y-6">
  <section class="rounded-2xl border border-slate-800 bg-slate-900/75 p-4 shadow-lg shadow-slate-950/35 sm:p-6">
    <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div>
        <div class="flex flex-wrap items-center gap-2.5">
          <h2 class="text-lg font-semibold tracking-tight text-slate-100">
            Storage &amp; Space Control
          </h2>
          {#if stats}
            <span
              class={`rounded-full border px-2.5 py-0.5 text-xs font-semibold capitalize ${statusPillClass(stats.status)}`}
            >
              {stats.status === 'ok' ? 'Healthy' : stats.status}
            </span>
          {/if}
        </div>
        <p class="mt-1 text-xs text-slate-400">
          Monitor host disk usage, managed folder sizes, storage quotas, temporary cleanup, and SQLite history.
        </p>
      </div>

      <button
        type="button"
        onclick={() => void refreshAll()}
        disabled={statsLoading || historyLoading}
        class="inline-flex items-center gap-1.5 self-start rounded-xl border border-slate-700 bg-slate-800/80 px-3 py-2 text-xs font-medium text-slate-200 transition hover:bg-slate-800 disabled:opacity-60 sm:self-auto"
      >
        <span class={statsLoading ? 'inline-block animate-spin' : ''}>↻</span>
        <span>Refresh metrics</span>
      </button>
    </div>

    {#if feedbackMessage}
      <div
        role="status"
        class="mt-4 flex items-center justify-between gap-3 rounded-xl border border-emerald-500/35 bg-emerald-950/35 px-3.5 py-2.5 text-xs text-emerald-200"
      >
        <span>{feedbackMessage}</span>
        <button
          type="button"
          onclick={() => (feedbackMessage = null)}
          class="text-emerald-300/80 hover:text-emerald-100"
          aria-label="Dismiss message"
        >
          ✕
        </button>
      </div>
    {/if}

    {#if statsError || actionError}
      <div
        role="alert"
        class="mt-4 rounded-xl border border-rose-500/40 bg-rose-950/40 px-3.5 py-2.5 text-xs text-rose-200"
      >
        {actionError ?? statsError}
      </div>
    {/if}

    {#if stats && stats.warnings.length > 0}
      <ul class="mt-4 space-y-2">
        {#each stats.warnings as warning (warning)}
          <li class="rounded-xl border border-amber-500/35 bg-amber-950/35 px-3.5 py-2 text-xs text-amber-200">
            ⚠ {warning}
          </li>
        {/each}
      </ul>
    {/if}

    {#if stats}
      <div class="mt-5 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div class="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
          <div class="flex items-center justify-between text-xs">
            <span class="font-medium text-slate-300">Host Disk Partition</span>
            <span class="font-semibold text-slate-100 tabular-nums">
              {stats.disk.used_percent.toFixed(1)}% used
            </span>
          </div>
          <div class="mt-2.5 h-2.5 w-full overflow-hidden rounded-full bg-slate-800">
            <div
              class={`h-full rounded-full transition-all ${barColorClass(stats.disk.used_percent)}`}
              style={`width: ${Math.min(100, Math.max(0, stats.disk.used_percent))}%`}
            ></div>
          </div>
          <div class="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400 tabular-nums">
            <span>Free: <strong class="text-slate-200">{formatBytes(stats.disk.free_bytes)}</strong></span>
            <span>Used: {formatBytes(stats.disk.used_bytes)} / {formatBytes(stats.disk.total_bytes)}</span>
          </div>
          <p class="mt-1.5 text-[11px] text-slate-500">
            Minimum required free disk floor: {stats.limits.min_free_disk_mb} MB
          </p>
        </div>

        <div class="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
          <div class="flex items-center justify-between text-xs">
            <span class="font-medium text-slate-300">Managed Storage Quota</span>
            <span class="font-semibold text-slate-100 tabular-nums">
              {#if stats.limits.max_storage_mb > 0 && stats.quota_used_percent !== null}
                {stats.quota_used_percent.toFixed(1)}% of {stats.limits.max_storage_mb} MB
              {:else}
                Unlimited
              {/if}
            </span>
          </div>

          {#if stats.limits.max_storage_mb > 0 && stats.quota_used_percent !== null}
            <div class="mt-2.5 h-2.5 w-full overflow-hidden rounded-full bg-slate-800">
              <div
                class={`h-full rounded-full transition-all ${barColorClass(stats.quota_used_percent)}`}
                style={`width: ${Math.min(100, Math.max(0, stats.quota_used_percent))}%`}
              ></div>
            </div>
          {:else}
            <div class="mt-2.5 h-2.5 w-full overflow-hidden rounded-full bg-slate-800">
              <div class="h-full w-1/4 rounded-full bg-emerald-500/60"></div>
            </div>
          {/if}

          <div class="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400 tabular-nums">
            <span>Managed total: <strong class="text-slate-200">{formatBytes(stats.managed_total_bytes)}</strong></span>
            <span>Per-file cap: {stats.limits.max_filesize_mb > 0 ? `${stats.limits.max_filesize_mb} MB` : 'Unlimited'}</span>
          </div>
          <p class="mt-1.5 text-[11px] text-slate-500">
            Auto temp sweep: {stats.limits.temp_cleanup_interval_seconds > 0
              ? `every ${formatSweepDuration(stats.limits.temp_cleanup_interval_seconds)}`
              : 'disabled'} · Max temp age: {formatSweepDuration(stats.limits.temp_file_max_age_seconds)}
          </p>
        </div>
      </div>

      <div class="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {#each [
          { label: 'Downloads', data: stats.directories.downloads, accent: 'text-sky-300' },
          { label: 'Temporary', data: stats.directories.temporary, accent: 'text-amber-300' },
          { label: 'Thumbnails', data: stats.directories.thumbnails, accent: 'text-violet-300' },
          { label: 'SQLite DB', data: stats.directories.database, accent: 'text-emerald-300' },
        ] as dir (dir.label)}
          <div class="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5">
            <p class="text-xs text-slate-400">{dir.label}</p>
            <p class={`mt-1 text-base font-semibold tabular-nums ${dir.accent}`}>
              {formatBytes(dir.data.bytes)}
            </p>
            <p class="mt-0.5 text-[11px] text-slate-500 tabular-nums">
              {dir.data.file_count} {dir.data.file_count === 1 ? 'file' : 'files'}
            </p>
          </div>
        {/each}
      </div>
    {:else if statsLoading}
      <div class="mt-5 h-32 animate-pulse rounded-xl border border-slate-800 bg-slate-950/50"></div>
    {/if}
  </section>

  <section class="grid grid-cols-1 gap-6 lg:grid-cols-2">
    <div class="rounded-2xl border border-slate-800 bg-slate-900/75 p-4 shadow-lg shadow-slate-950/35 sm:p-5">
      <h3 class="text-sm font-semibold text-slate-100">Temporary &amp; Orphan Cleanup</h3>
      <p class="mt-1 text-xs text-slate-400">
        Safely cleans idle temporary directories without touching active downloads.
      </p>

      <div class="mt-4 space-y-2.5 text-xs text-slate-300">
        <label class="flex items-start gap-2.5">
          <input
            type="checkbox"
            bind:checked={cleanTemporary}
            class="mt-0.5 rounded border-slate-700 bg-slate-950 text-sky-500"
          />
          <span>
            <strong class="text-slate-200">Clean temporary files</strong>
            <span class="block text-slate-500">Removes idle files/folders in storage/temporary/ and stale .tmp staging files.</span>
          </span>
        </label>

        <label class="flex items-start gap-2.5">
          <input
            type="checkbox"
            bind:checked={cleanOrphans}
            class="mt-0.5 rounded border-slate-700 bg-slate-950 text-sky-500"
          />
          <span>
            <strong class="text-slate-200">Clean untracked orphan files</strong>
            <span class="block text-slate-500">Deletes files in downloads/ or thumbnails/ that are no longer referenced in SQLite.</span>
          </span>
        </label>

        <label class="flex items-start gap-2.5">
          <input
            type="checkbox"
            bind:checked={pruneMissingRecords}
            class="mt-0.5 rounded border-slate-700 bg-slate-950 text-sky-500"
          />
          <span>
            <strong class="text-slate-200">Prune missing database records</strong>
            <span class="block text-slate-500">Removes SQLite rows whose physical media files were deleted outside the app.</span>
          </span>
        </label>
      </div>

      <div class="mt-4 flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={cleanupRunning || (!cleanTemporary && !cleanOrphans && !pruneMissingRecords)}
          onclick={() => void handleRunCleanup()}
          class="rounded-xl bg-sky-500 px-4 py-2 text-xs font-semibold text-slate-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {cleanupRunning ? 'Cleaning...' : 'Run selected cleanup'}
        </button>

        <button
          type="button"
          disabled={cleanupRunning}
          onclick={() =>
            void handleRunCleanup({
              clean_temporary: true,
              clean_orphans: false,
              prune_missing_records: false,
            })
          }
          class="rounded-xl border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 transition hover:bg-slate-700 disabled:opacity-50"
        >
          Quick temp sweep
        </button>
      </div>
    </div>

    <div class="rounded-2xl border border-slate-800 bg-slate-900/75 p-4 shadow-lg shadow-slate-950/35 sm:p-5">
      <h3 class="text-sm font-semibold text-slate-100">Space Recovery (Prune Oldest Files)</h3>
      <p class="mt-1 text-xs text-slate-400">
        Reclaim disk space by removing the oldest completed files from the media library.
      </p>

      <div class="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label class="text-xs text-slate-300">
          <span class="mb-1 block text-slate-400">Policy</span>
          <select
            bind:value={pruneMode}
            onchange={() => (confirmPrune = false)}
            class="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
          >
            <option value="keep_latest">Keep latest N files</option>
            <option value="older_than_days">Delete older than N days</option>
            <option value="target_free_mb">Free at least N MB</option>
          </select>
        </label>

        <label class="text-xs text-slate-300">
          <span class="mb-1 block text-slate-400">
            {pruneMode === 'keep_latest'
              ? 'Files to keep'
              : pruneMode === 'older_than_days'
                ? 'Age threshold (days)'
                : 'Target to free (MB)'}
          </span>
          <input
            type="number"
            min={pruneBounds.min}
            max={pruneBounds.max}
            step="1"
            bind:value={pruneValue}
            oninput={() => (confirmPrune = false)}
            class="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
          />
        </label>
      </div>

      {#if parsedPruneValue === null}
        <p class="mt-2 text-[11px] text-amber-300">
          Enter a whole number between {pruneBounds.min} and {pruneBounds.max}.
        </p>
      {/if}

      <div class="mt-4">
        {#if confirmPrune}
          <div class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-rose-500/40 bg-rose-950/40 px-3.5 py-2.5 text-xs">
            <span class="text-rose-200">
              Permanently delete matching oldest files
              ({pruneMode === 'keep_latest'
                ? `keeping ${parsedPruneValue}`
                : pruneMode === 'older_than_days'
                  ? `older than ${parsedPruneValue} day(s)`
                  : `freeing ≥ ${parsedPruneValue} MB`})?
            </span>
            <div class="flex items-center gap-2">
              <button
                type="button"
                disabled={pruneRunning || parsedPruneValue === null}
                onclick={() => void handlePruneSubmit()}
                class="rounded-lg bg-rose-500 px-3 py-1.5 font-semibold text-white hover:bg-rose-400 disabled:opacity-60"
              >
                {pruneRunning ? 'Pruning...' : 'Confirm prune'}
              </button>
              <button
                type="button"
                disabled={pruneRunning}
                onclick={() => (confirmPrune = false)}
                class="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-slate-200 hover:bg-slate-700"
              >
                Cancel
              </button>
            </div>
          </div>
        {:else}
          <button
            type="button"
            disabled={pruneRunning || parsedPruneValue === null}
            onclick={() => (confirmPrune = true)}
            class="rounded-xl border border-amber-500/40 bg-amber-500/15 px-4 py-2 text-xs font-semibold text-amber-200 transition hover:bg-amber-500/25 disabled:cursor-not-allowed disabled:opacity-50"
          >
            Prune library files...
          </button>
        {/if}
      </div>
    </div>
  </section>

  <section class="rounded-2xl border border-slate-800 bg-slate-900/75 p-4 shadow-lg shadow-slate-950/35 sm:p-6">
    <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div>
        <div class="flex flex-wrap items-center gap-2">
          <h3 class="text-base font-semibold text-slate-100">SQLite Download History</h3>
          <span class="rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-xs text-slate-300 tabular-nums">
            {historyTotal} {historyTotal === 1 ? 'record' : 'records'}
          </span>
        </div>
        <p class="mt-1 text-xs text-slate-400">
          Persistent record of completed, failed, cancelled, and active tasks stored in SQLite.
        </p>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        {#if confirmClearMode !== 'none'}
          <div class="flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-950/40 px-3 py-1.5 text-xs">
            <span class="text-rose-200">
              Clear {confirmClearMode === 'all' ? 'all finished' : confirmClearMode} history?
            </span>
            <button
              type="button"
              disabled={clearingHistory}
              onclick={() => void handleClearHistory(confirmClearMode as 'all' | 'failed' | 'cancelled')}
              class="rounded-lg bg-rose-500 px-2.5 py-1 font-semibold text-white hover:bg-rose-400 disabled:opacity-60"
            >
              {clearingHistory ? 'Clearing...' : 'Confirm'}
            </button>
            <button
              type="button"
              disabled={clearingHistory}
              onclick={() => (confirmClearMode = 'none')}
              class="rounded-lg border border-slate-700 bg-slate-800 px-2 py-1 text-slate-300 disabled:opacity-50"
            >
              Cancel
            </button>
          </div>
        {:else}
          <button
            type="button"
            onclick={() => (confirmClearMode = 'failed')}
            class="rounded-xl border border-slate-700 bg-slate-800/80 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
          >
            Clear failed
          </button>
          <button
            type="button"
            onclick={() => (confirmClearMode = 'all')}
            class="rounded-xl border border-rose-500/35 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/20"
          >
            Clear finished history
          </button>
        {/if}
      </div>
    </div>

    <div class="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center">
      <input
        type="search"
        value={historySearch}
        oninput={handleHistorySearchInput}
        placeholder="Filter history by title or URL..."
        aria-label="Filter download history"
        class="flex-1 rounded-xl border border-slate-700/80 bg-slate-950/80 px-3.5 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
      />

      <select
        value={historyStatusFilter}
        onchange={handleHistoryStatusChange}
        aria-label="Filter history by status"
        class="rounded-xl border border-slate-700/80 bg-slate-950/80 px-3 py-2 text-xs font-medium text-slate-200 focus:border-sky-500 focus:outline-none"
      >
        <option value="all">All statuses</option>
        <option value="completed">Completed</option>
        <option value="failed">Failed</option>
        <option value="cancelled">Cancelled</option>
        <option value="downloading">Downloading</option>
        <option value="processing">Processing</option>
        <option value="cancelling">Cancelling</option>
        <option value="queued">Queued</option>
      </select>
    </div>

    {#if historyTasks.length === 0}
      <div class="mt-4 rounded-xl border border-dashed border-slate-800 bg-slate-950/40 px-4 py-10 text-center text-xs text-slate-400">
        {historyLoading ? 'Loading history...' : 'No download history entries match this filter.'}
      </div>
    {:else}
      <div class="mt-4 overflow-x-auto">
        <table class="w-full min-w-[640px] border-collapse text-left text-xs">
          <thead>
            <tr class="border-b border-slate-800 text-[11px] uppercase tracking-wider text-slate-400">
              <th class="py-2.5 pr-3 font-medium">Title / URL</th>
              <th class="px-3 py-2.5 font-medium">Type</th>
              <th class="px-3 py-2.5 font-medium">Status</th>
              <th class="px-3 py-2.5 font-medium">Created</th>
              <th class="py-2.5 pl-3 text-right font-medium">Actions</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-800/70">
            {#each historyTasks as task (task.id)}
              <tr class="hover:bg-slate-800/30">
                <td class="max-w-xs py-3 pr-3">
                  <p class="truncate font-medium text-slate-100" title={task.title || task.url}>
                    {task.title || task.url}
                  </p>
                  <p class="truncate text-[11px] text-slate-500" title={task.url}>
                    {task.url}
                  </p>
                  {#if task.error_message}
                    <p class="mt-0.5 truncate text-[11px] text-rose-300" title={task.error_message}>
                      {task.error_message}
                    </p>
                  {/if}
                </td>
                <td class="px-3 py-3 capitalize text-slate-300">
                  {task.media_type}
                  {#if task.container}
                    <span class="uppercase text-slate-500">· {task.container}</span>
                  {/if}
                </td>
                <td class="px-3 py-3">
                  <span class={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-medium capitalize ${taskBadgeClass(task.status)}`}>
                    {task.status}
                  </span>
                </td>
                <td class="whitespace-nowrap px-3 py-3 text-slate-400 tabular-nums">
                  {formatDateTime(task.created_at)}
                </td>
                <td class="whitespace-nowrap py-3 pl-3 text-right">
                  <div class="inline-flex items-center gap-2">
                    {#if task.status === 'completed' && task.file_id}
                      <a
                        href={getFileDownloadUrl(task.file_id)}
                        download
                        class="rounded-lg bg-emerald-500/20 px-2.5 py-1 font-semibold text-emerald-300 hover:bg-emerald-500/30"
                      >
                        Download
                      </a>
                    {/if}
                    {#if isTaskTerminal(task.status)}
                      <button
                        type="button"
                        disabled={deletingTaskIds.has(task.id)}
                        onclick={() => void handleDeleteHistoryTask(task.id)}
                        class="rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-50"
                      >
                        Remove
                      </button>
                    {/if}
                  </div>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>

      {#if historyTotalPages > 1}
        <div class="mt-4 flex items-center justify-between border-t border-slate-800 pt-3 text-xs text-slate-400">
          <span class="tabular-nums">Page {historyPage + 1} of {historyTotalPages}</span>
          <div class="flex items-center gap-2">
            <button
              type="button"
              disabled={historyPage <= 0 || historyLoading}
              onclick={() => {
                historyPage -= 1;
                void fetchHistory();
              }}
              class="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-slate-200 disabled:opacity-40"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={historyPage >= historyTotalPages - 1 || historyLoading}
              onclick={() => {
                historyPage += 1;
                void fetchHistory();
              }}
              class="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-slate-200 disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </div>
      {/if}
    {/if}
  </section>
</div>
