<script lang="ts">
  import { untrack } from 'svelte';
  import type {
    FileSortOrder,
    MediaFileResponse,
    MediaType,
  } from '../types/api';
  import {
    ApiError,
    deleteFile,
    getFileDownloadUrl,
    getFileStreamUrl,
    getFileThumbnailUrl,
    listFiles,
  } from '../services/api';
  import {
    formatBytes,
    formatDateTime,
    formatDuration,
    formatResolutionLabel,
  } from '../services/formatters';

  interface Props {
    active?: boolean;
    refreshTrigger?: number;
    onLibraryMutated?: () => void;
  }

  let { active = true, refreshTrigger = 0, onLibraryMutated }: Props = $props();

  const PAGE_SIZE = 18;

  let files = $state<MediaFileResponse[]>([]);
  let totalFiles = $state(0);
  let loading = $state(false);
  let error = $state<string | null>(null);
  let actionBanner = $state<string | null>(null);

  let searchQuery = $state('');
  let mediaFilter = $state<'all' | MediaType>('all');
  let sortOrder = $state<FileSortOrder>('newest');
  let currentPage = $state(0);

  let confirmingDeleteId = $state<string | null>(null);
  let deletingIds = $state<Set<string>>(new Set());
  let previewFile = $state<MediaFileResponse | null>(null);
  let brokenThumbIds = $state<Set<string>>(new Set());

  let fetchController: AbortController | null = null;
  let searchDebounceTimer: ReturnType<typeof setTimeout> | null = null;

  const totalPages = $derived(Math.max(1, Math.ceil(totalFiles / PAGE_SIZE)));
  const pageStart = $derived(totalFiles === 0 ? 0 : currentPage * PAGE_SIZE + 1);
  const pageEnd = $derived(Math.min(totalFiles, (currentPage + 1) * PAGE_SIZE));
  const visibleBytes = $derived(
    files.reduce((sum, item) => sum + Math.max(0, item.size_bytes), 0),
  );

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

  async function fetchLibrary() {
    if (fetchController) {
      fetchController.abort();
      fetchController = null;
    }

    const controller = new AbortController();
    fetchController = controller;
    loading = true;
    error = null;

    try {
      const result = await listFiles(
        {
          media_type: mediaFilter === 'all' ? undefined : mediaFilter,
          q: searchQuery.trim() || undefined,
          sort: sortOrder,
          limit: PAGE_SIZE,
          offset: currentPage * PAGE_SIZE,
        },
        controller.signal,
      );

      if (fetchController !== controller || controller.signal.aborted) {
        return;
      }

      if (currentPage > 0 && result.items.length === 0 && result.total > 0) {
        totalFiles = result.total;
        currentPage = Math.max(0, Math.ceil(result.total / PAGE_SIZE) - 1);
        fetchController = null;
        loading = false;
        void fetchLibrary();
        return;
      }

      files = result.items;
      totalFiles = result.total;
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      if (fetchController === controller) {
        error = getErrorMessage(err, 'Failed to load media library.');
      }
    } finally {
      if (fetchController === controller) {
        fetchController = null;
        loading = false;
      }
    }
  }

  function handleFilterChange(nextFilter: 'all' | MediaType) {
    mediaFilter = nextFilter;
    currentPage = 0;
    void fetchLibrary();
  }

  function handleSortChange(event: Event) {
    const target = event.currentTarget as HTMLSelectElement;
    sortOrder = target.value as FileSortOrder;
    currentPage = 0;
    void fetchLibrary();
  }

  function handleSearchInput(event: Event) {
    const target = event.currentTarget as HTMLInputElement;
    searchQuery = target.value;
    currentPage = 0;

    if (searchDebounceTimer !== null) {
      clearTimeout(searchDebounceTimer);
    }
    searchDebounceTimer = setTimeout(() => {
      searchDebounceTimer = null;
      void fetchLibrary();
    }, 220);
  }

  function handleClearSearch() {
    searchQuery = '';
    currentPage = 0;
    if (searchDebounceTimer !== null) {
      clearTimeout(searchDebounceTimer);
      searchDebounceTimer = null;
    }
    void fetchLibrary();
  }

  function handlePageChange(nextPage: number) {
    if (nextPage < 0 || nextPage >= totalPages || nextPage === currentPage) {
      return;
    }
    currentPage = nextPage;
    void fetchLibrary();
  }

  function markThumbBroken(fileId: string) {
    const next = new Set(brokenThumbIds);
    next.add(fileId);
    brokenThumbIds = next;
  }

  async function handleConfirmDelete(file: MediaFileResponse) {
    if (deletingIds.has(file.id)) {
      return;
    }

    const nextDeleting = new Set(deletingIds);
    nextDeleting.add(file.id);
    deletingIds = nextDeleting;
    error = null;
    actionBanner = null;

    try {
      const result = await deleteFile(file.id);
      if (previewFile?.id === file.id) {
        previewFile = null;
      }
      confirmingDeleteId = null;
      actionBanner = `Deleted "${file.title}" (${formatBytes(result.freed_bytes)} reclaimed).`;
      onLibraryMutated?.();
      await fetchLibrary();
    } catch (err) {
      error = getErrorMessage(err, 'Failed to delete media file.');
    } finally {
      const cleaned = new Set(deletingIds);
      cleaned.delete(file.id);
      deletingIds = cleaned;
    }
  }

  function handleModalKeydown(event: KeyboardEvent) {
    if (event.key === 'Escape' && previewFile) {
      previewFile = null;
    }
  }

  $effect(() => {
    const isActive = active;
    const trigger = refreshTrigger;
    if (isActive) {
      untrack(() => {
        void trigger;
        void fetchLibrary();
      });
    }
  });

  $effect(() => {
    return () => {
      if (fetchController) {
        fetchController.abort();
        fetchController = null;
      }
      if (searchDebounceTimer !== null) {
        clearTimeout(searchDebounceTimer);
        searchDebounceTimer = null;
      }
    };
  });
</script>

<svelte:window onkeydown={handleModalKeydown} />

<div class="space-y-6">
  <section class="rounded-2xl border border-slate-800 bg-slate-900/75 p-4 shadow-lg shadow-slate-950/35 sm:p-6">
    <div class="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
      <div>
        <div class="flex flex-wrap items-center gap-2.5">
          <h2 class="text-lg font-semibold tracking-tight text-slate-100">
            Media Library
          </h2>
          <span class="rounded-full border border-slate-700 bg-slate-800/90 px-2.5 py-0.5 text-xs font-medium text-slate-300 tabular-nums">
            {totalFiles} {totalFiles === 1 ? 'file' : 'files'}
          </span>
          {#if visibleBytes > 0}
            <span class="text-xs text-slate-400 tabular-nums">
              {formatBytes(visibleBytes)} on page
            </span>
          {/if}
        </div>
        <p class="mt-1 text-xs text-slate-400">
          Browse, stream inline, download to any LAN device, or remove saved media files.
        </p>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onclick={() => {
            brokenThumbIds = new Set();
            void fetchLibrary();
          }}
          disabled={loading}
          class="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800/80 px-3 py-2 text-xs font-medium text-slate-200 transition hover:bg-slate-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 disabled:opacity-60"
        >
          <span class={loading ? 'inline-block animate-spin' : ''}>↻</span>
          <span>{loading ? 'Refreshing...' : 'Refresh'}</span>
        </button>
      </div>
    </div>

    <div class="mt-4 flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
      <div class="relative flex-1">
        <input
          type="search"
          value={searchQuery}
          oninput={handleSearchInput}
          placeholder="Search by title or filename..."
          aria-label="Search media library"
          class="w-full rounded-xl border border-slate-700/80 bg-slate-950/80 px-3.5 py-2 pr-9 text-sm text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/30"
        />
        {#if searchQuery}
          <button
            type="button"
            onclick={handleClearSearch}
            aria-label="Clear search"
            class="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md px-1.5 py-0.5 text-xs text-slate-400 hover:bg-slate-800 hover:text-slate-200"
          >
            ✕
          </button>
        {/if}
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <div
          class="inline-flex rounded-xl border border-slate-800 bg-slate-950/80 p-1"
          role="group"
          aria-label="Filter by media type"
        >
          {#each [
            { id: 'all' as const, label: 'All' },
            { id: 'video' as const, label: 'Video' },
            { id: 'audio' as const, label: 'Audio' },
          ] as option (option.id)}
            <button
              type="button"
              onclick={() => handleFilterChange(option.id)}
              class={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                mediaFilter === option.id
                  ? 'bg-sky-500/20 text-sky-200 shadow-sm'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              {option.label}
            </button>
          {/each}
        </div>

        <label class="flex items-center gap-2 text-xs text-slate-400">
          <span class="sr-only">Sort files</span>
          <select
            value={sortOrder}
            onchange={handleSortChange}
            class="rounded-xl border border-slate-700/80 bg-slate-950/80 px-3 py-2 text-xs font-medium text-slate-200 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/30"
          >
            <option value="newest">Newest first</option>
            <option value="oldest">Oldest first</option>
            <option value="largest">Largest first</option>
            <option value="smallest">Smallest first</option>
            <option value="title">Title (A–Z)</option>
          </select>
        </label>
      </div>
    </div>

    {#if actionBanner}
      <div
        role="status"
        class="mt-4 flex items-center justify-between gap-3 rounded-xl border border-emerald-500/35 bg-emerald-950/35 px-3.5 py-2.5 text-xs text-emerald-200"
      >
        <span>{actionBanner}</span>
        <button
          type="button"
          onclick={() => (actionBanner = null)}
          class="text-emerald-300/80 hover:text-emerald-100"
          aria-label="Dismiss notification"
        >
          ✕
        </button>
      </div>
    {/if}

    {#if error}
      <div
        role="alert"
        class="mt-4 rounded-xl border border-rose-500/40 bg-rose-950/40 px-3.5 py-2.5 text-xs text-rose-200"
      >
        {error}
      </div>
    {/if}
  </section>

  {#if loading && files.length === 0}
    <div class="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {#each [0, 1, 2] as idx (idx)}
        <div class="h-64 animate-pulse rounded-2xl border border-slate-800 bg-slate-900/60"></div>
      {/each}
    </div>
  {:else if files.length === 0}
    <section class="rounded-2xl border border-dashed border-slate-800 bg-slate-900/40 px-6 py-14 text-center">
      <p class="text-sm font-medium text-slate-200">
        {searchQuery || mediaFilter !== 'all'
          ? 'No files match your current filters.'
          : 'Your media library is empty.'}
      </p>
      <p class="mt-1.5 text-xs text-slate-400">
        {searchQuery || mediaFilter !== 'all'
          ? 'Try clearing the search term or switching the media type filter.'
          : 'Completed downloads from the Downloads tab will appear here automatically and persist across restarts.'}
      </p>
    </section>
  {:else}
    <section
      aria-label="Saved media files"
      class="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3"
    >
      {#each files as file (file.id)}
        {@const resolution = formatResolutionLabel(file.width, file.height)}
        {@const isDeleting = deletingIds.has(file.id)}
        {@const showThumb = file.has_thumbnail && !brokenThumbIds.has(file.id)}

        <article class="flex flex-col overflow-hidden rounded-2xl border border-slate-800 bg-slate-900/80 shadow-md shadow-slate-950/35 transition hover:border-slate-700">
          <div class="relative aspect-video w-full overflow-hidden bg-slate-950">
            {#if showThumb}
              <img
                src={getFileThumbnailUrl(file.id)}
                alt={file.title}
                loading="lazy"
                onerror={() => markThumbBroken(file.id)}
                class="h-full w-full object-cover"
              />
            {:else}
              <div class="flex h-full w-full flex-col items-center justify-center gap-2 bg-gradient-to-br from-slate-900 to-slate-950 text-slate-500">
                <span class="rounded-full border border-slate-800 bg-slate-900/90 px-3 py-1 text-xs font-semibold uppercase tracking-wider text-slate-300">
                  {file.media_type}
                </span>
                <span class="text-xs uppercase text-slate-500">.{file.extension}</span>
              </div>
            {/if}

            <div class="absolute left-2.5 top-2.5 flex flex-wrap items-center gap-1.5">
              <span
                class={`rounded-md border px-2 py-0.5 text-[11px] font-semibold uppercase backdrop-blur-sm ${
                  file.media_type === 'audio'
                    ? 'border-violet-500/40 bg-violet-950/75 text-violet-200'
                    : 'border-sky-500/40 bg-sky-950/75 text-sky-200'
                }`}
              >
                {file.extension}
              </span>
              {#if resolution}
                <span class="rounded-md border border-slate-700/80 bg-slate-950/75 px-2 py-0.5 text-[11px] font-medium text-slate-200 backdrop-blur-sm">
                  {resolution}
                </span>
              {/if}
            </div>

            {#if file.duration_seconds !== null}
              <span class="absolute bottom-2 right-2 rounded-md bg-slate-950/85 px-2 py-0.5 text-[11px] font-semibold text-slate-100 tabular-nums">
                {formatDuration(file.duration_seconds)}
              </span>
            {/if}

            {#if !file.file_exists}
              <div class="absolute inset-0 flex items-center justify-center bg-slate-950/75 px-4 text-center">
                <span class="rounded-lg border border-amber-500/50 bg-amber-950/80 px-3 py-1.5 text-xs font-medium text-amber-200">
                  File missing on disk
                </span>
              </div>
            {/if}
          </div>

          <div class="flex flex-1 flex-col justify-between gap-3 p-4">
            <div class="space-y-1.5">
              <h3
                class="line-clamp-2 text-sm font-semibold leading-snug text-slate-100"
                title={file.title}
              >
                {file.title}
              </h3>
              <p class="truncate font-mono text-[11px] text-slate-500" title={file.filename}>
                {file.filename}
              </p>

              <div class="flex flex-wrap items-center gap-x-3 gap-y-1 pt-1 text-xs text-slate-400 tabular-nums">
                <span class="font-medium text-slate-300">{formatBytes(file.size_bytes)}</span>
                {#if file.video_codec || file.audio_codec}
                  <span class="truncate text-slate-500">
                    {[file.video_codec, file.audio_codec].filter(Boolean).join(' / ')}
                  </span>
                {/if}
                <span class="text-slate-500">{formatDateTime(file.created_at)}</span>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-2 border-t border-slate-800/80 pt-3">
              <button
                type="button"
                disabled={!file.file_exists}
                onclick={() => (previewFile = file)}
                class="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl border border-sky-500/35 bg-sky-500/15 px-3 py-2 text-xs font-semibold text-sky-200 transition hover:bg-sky-500/25 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <span>▶ Play</span>
              </button>

              {#if file.file_exists}
                <a
                  href={getFileDownloadUrl(file.id)}
                  download={file.filename}
                  class="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-emerald-500 px-3 py-2 text-xs font-semibold text-slate-950 transition hover:bg-emerald-400"
                >
                  <span>Download</span>
                </a>
              {:else}
                <span class="inline-flex flex-1 cursor-not-allowed items-center justify-center rounded-xl border border-slate-700 bg-slate-800/60 px-3 py-2 text-xs font-medium text-slate-500">
                  Unavailable
                </span>
              {/if}

              {#if confirmingDeleteId === file.id}
                <div class="flex w-full items-center justify-between gap-2 rounded-xl border border-rose-500/40 bg-rose-950/40 px-2.5 py-1.5">
                  <span class="text-[11px] font-medium text-rose-200">Delete permanently?</span>
                  <div class="flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={isDeleting}
                      onclick={() => void handleConfirmDelete(file)}
                      class="rounded-lg bg-rose-500 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-rose-400 disabled:opacity-60"
                    >
                      {isDeleting ? 'Deleting...' : 'Confirm'}
                    </button>
                    <button
                      type="button"
                      disabled={isDeleting}
                      onclick={() => (confirmingDeleteId = null)}
                      class="rounded-lg border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-700"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              {:else}
                <button
                  type="button"
                  onclick={() => (confirmingDeleteId = file.id)}
                  aria-label={`Delete ${file.title}`}
                  class="inline-flex items-center justify-center rounded-xl border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs font-medium text-rose-300 transition hover:bg-rose-500/20"
                >
                  Delete
                </button>
              {/if}
            </div>
          </div>
        </article>
      {/each}
    </section>

    {#if totalPages > 1}
      <nav
        aria-label="Library pagination"
        class="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-900/60 px-4 py-3 text-xs text-slate-400"
      >
        <span class="tabular-nums">
          Showing {pageStart}–{pageEnd} of {totalFiles}
        </span>
        <div class="flex items-center gap-2">
          <button
            type="button"
            disabled={currentPage <= 0 || loading}
            onclick={() => handlePageChange(currentPage - 1)}
            class="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 font-medium text-slate-200 transition hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Previous
          </button>
          <span class="px-2 tabular-nums text-slate-300">
            Page {currentPage + 1} / {totalPages}
          </span>
          <button
            type="button"
            disabled={currentPage >= totalPages - 1 || loading}
            onclick={() => handlePageChange(currentPage + 1)}
            class="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 font-medium text-slate-200 transition hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Next
          </button>
        </div>
      </nav>
    {/if}
  {/if}
</div>

{#if previewFile}
  <!-- svelte-ignore a11y_click_events_have_key_events -->
  <div
    role="dialog"
    tabindex="-1"
    aria-modal="true"
    aria-label={`Playing ${previewFile.title}`}
    onclick={(event) => {
      if (event.target === event.currentTarget) {
        previewFile = null;
      }
    }}
    class="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/85 p-4 backdrop-blur-sm"
  >
    <div class="w-full max-w-3xl overflow-hidden rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl">
      <div class="flex items-center justify-between gap-4 border-b border-slate-800 px-5 py-3.5">
        <div class="min-w-0">
          <h3 class="truncate text-sm font-semibold text-slate-100">
            {previewFile.title}
          </h3>
          <p class="truncate text-xs text-slate-400">
            {previewFile.filename} · {formatBytes(previewFile.size_bytes)}
          </p>
        </div>
        <button
          type="button"
          onclick={() => (previewFile = null)}
          aria-label="Close media player"
          class="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-700"
        >
          Close
        </button>
      </div>

      <div class="bg-black p-4">
        {#if previewFile.media_type === 'audio'}
          <div class="flex flex-col items-center gap-4 py-6">
            {#if previewFile.has_thumbnail && !brokenThumbIds.has(previewFile.id)}
              <img
                src={getFileThumbnailUrl(previewFile.id)}
                alt={previewFile.title}
                class="h-44 w-44 rounded-xl object-cover shadow-lg"
              />
            {/if}
            <audio
              controls
              autoplay
              src={getFileStreamUrl(previewFile.id)}
              class="w-full max-w-xl"
            ></audio>
          </div>
        {:else}
          <!-- svelte-ignore a11y_media_has_caption -->
          <video
            controls
            autoplay
            playsinline
            poster={
              previewFile.has_thumbnail && !brokenThumbIds.has(previewFile.id)
                ? getFileThumbnailUrl(previewFile.id)
                : undefined
            }
            src={getFileStreamUrl(previewFile.id)}
            class="max-h-[70vh] w-full rounded-lg bg-black"
          ></video>
        {/if}
      </div>

      <div class="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3">
        <a
          href={getFileDownloadUrl(previewFile.id)}
          download={previewFile.filename}
          class="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
        >
          Download file
        </a>
      </div>
    </div>
  </div>
{/if}
