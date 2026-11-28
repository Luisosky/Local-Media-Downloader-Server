<script lang="ts">
  import { isValidHttpUrl } from '../services/formatters';

  interface Props {
    url: string;
    loading?: boolean;
    error?: string | null;
    onUrlChange: (nextUrl: string) => void;
    onAnalyze: (url: string) => void;
    onReset?: () => void;
  }

  let {
    url,
    loading = false,
    error = null,
    onUrlChange,
    onAnalyze,
    onReset
  }: Props = $props();

  let hasAttemptedSubmit = $state(false);

  const inputId = 'media-url-input';
  const hintId = 'media-url-hint';
  const errorId = 'media-url-error';

  let trimmedUrl = $derived(url.trim());
  let isValidUrl = $derived(isValidHttpUrl(trimmedUrl));
  let showValidationHint = $derived(
    (trimmedUrl.length > 0 && !isValidUrl) || (hasAttemptedSubmit && !isValidUrl)
  );

  let validationMessage = $derived(
    trimmedUrl.length === 0
      ? 'Please enter a media URL starting with http:// or https://.'
      : 'Enter a valid http:// or https:// URL with a valid hostname.'
  );

  let describedBy = $derived(
    [showValidationHint ? hintId : null, error ? errorId : null].filter(Boolean).join(' ') || undefined
  );

  function handleInput(event: Event) {
    const target = event.currentTarget as HTMLInputElement;
    onUrlChange(target.value);
  }

  function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    hasAttemptedSubmit = true;
    const candidate = url.trim();
    if (!isValidHttpUrl(candidate)) {
      return;
    }
    if (candidate !== url) {
      onUrlChange(candidate);
    }
    onAnalyze(candidate);
  }

  async function handlePaste() {
    if (typeof navigator === 'undefined' || typeof navigator.clipboard?.readText !== 'function') {
      return;
    }
    try {
      const clipboardText = await navigator.clipboard.readText();
      const trimmed = clipboardText.trim();
      if (trimmed) {
        hasAttemptedSubmit = false;
        onUrlChange(trimmed);
      }
    } catch {
      // Clipboard API readText may fail on HTTP LAN origins or when permission is denied.
    }
  }

  function handleReset() {
    hasAttemptedSubmit = false;
    onUrlChange('');
    onReset?.();
  }
</script>

<section
  aria-label="Analyze media URL"
  class="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 shadow-xl shadow-slate-950/50 sm:p-6"
>
  <form onsubmit={handleSubmit} novalidate class="space-y-3">
    <div class="flex flex-wrap items-baseline justify-between gap-2">
      <label for={inputId} class="text-sm font-medium text-slate-200">
        Media URL
      </label>
      <span class="text-xs text-slate-400">
        Supports YouTube, Vimeo, SoundCloud, and other yt-dlp sites
      </span>
    </div>

    <div class="flex flex-col gap-2.5 sm:flex-row">
      <div class="relative flex-1">
        <input
          id={inputId}
          name="url"
          type="url"
          value={url}
          oninput={handleInput}
          placeholder="https://www.youtube.com/watch?v=..."
          autocomplete="off"
          spellcheck={false}
          inputmode="url"
          aria-invalid={showValidationHint ? 'true' : undefined}
          aria-describedby={describedBy}
          class="w-full rounded-xl border bg-slate-950/90 px-4 py-3 text-sm text-slate-100 placeholder:text-slate-500 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900 {showValidationHint
            ? 'border-amber-500/60 focus-visible:border-amber-400'
            : 'border-slate-700/80 hover:border-slate-600 focus-visible:border-sky-500'}"
        />
      </div>

      <div class="flex flex-wrap items-center gap-2 sm:flex-nowrap">
        <button
          type="button"
          onclick={handlePaste}
          disabled={loading}
          title="Paste URL from clipboard"
          class="inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800/80 px-3.5 py-3 text-sm font-medium text-slate-200 transition-colors hover:border-slate-600 hover:bg-slate-800 hover:text-white disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
        >
          <svg
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
            class="h-4 w-4 text-slate-400"
            aria-hidden="true"
          >
            <rect width="8" height="4" x="8" y="2" rx="1" ry="1" />
            <path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2" />
          </svg>
          <span>Paste</span>
        </button>

        <button
          type="button"
          onclick={handleReset}
          disabled={!url && !error && !loading && !onReset}
          title="Clear URL and reset results"
          class="inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800/60 px-3.5 py-3 text-sm font-medium text-slate-300 transition-colors hover:border-slate-600 hover:bg-slate-800 hover:text-slate-100 disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
        >
          <svg
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
            class="h-4 w-4 text-slate-400"
            aria-hidden="true"
          >
            <path d="M18 6 6 18" />
            <path d="m6 6 12 12" />
          </svg>
          <span>Clear</span>
        </button>

        <button
          type="submit"
          disabled={loading}
          aria-busy={loading}
          class="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-sky-500 px-5 py-3 text-sm font-semibold text-slate-950 shadow-sm shadow-sky-500/20 transition-colors hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-60 sm:flex-initial focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
        >
          {#if loading}
            <svg
              xmlns="http://www.w3.org/2000/svg"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2.5"
              class="h-4 w-4 animate-spin"
              aria-hidden="true"
            >
              <circle cx="12" cy="12" r="10" class="opacity-25" />
              <path d="M12 2a10 10 0 0 1 10 10" class="opacity-90" />
            </svg>
            <span>Analyzing…</span>
          {:else}
            <svg
              xmlns="http://www.w3.org/2000/svg"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-4 w-4"
              aria-hidden="true"
            >
              <circle cx="11" cy="11" r="8" />
              <path d="m21 21-4.3-4.3" />
            </svg>
            <span>Analyze</span>
          {/if}
        </button>
      </div>
    </div>

    {#if showValidationHint}
      <p id={hintId} role="status" class="flex items-center gap-1.5 text-xs text-amber-300">
        <svg
          xmlns="http://www.w3.org/2000/svg"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
          class="h-3.5 w-3.5 shrink-0"
          aria-hidden="true"
        >
          <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" />
          <path d="M12 9v4" />
          <path d="M12 17h.01" />
        </svg>
        <span>{validationMessage}</span>
      </p>
    {/if}

    {#if error}
      <div
        id={errorId}
        role="alert"
        class="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-950/50 px-4 py-3 text-sm text-rose-200"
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
  </form>
</section>
