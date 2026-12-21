import { useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  Camera,
  ExternalLink,
  Globe,
  Loader2,
  Play,
  Plus,
  Trash2,
} from 'lucide-react';
import { adminRequest } from '../../lib/api';

const timeAgo = (iso) => {
  if (!iso) return 'never';
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
};

const inputClass =
  'w-full border-b border-line bg-transparent py-2 font-serif text-sm outline-none transition-colors focus:border-teal-700 dark:focus:border-teal-400';
const labelClass = 'mb-1 block text-[11px] uppercase tracking-widest text-muted';

function SourceRow({ source, busyId, onToggle, onRun, onDelete }) {
  const [confirmDelete, setConfirmDelete] = useState(false);
  const run = source.last_run;
  const href = source.kind === 'instagram' ? `https://www.instagram.com/${source.target}/` : source.target;
  const isBusy = busyId === `run-${source.id}` || busyId === `edit-${source.id}` || busyId === `del-${source.id}`;

  return (
    <li className="border border-line p-4">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <p className="font-display text-2xl leading-none tracking-[0.02em]">{source.name}</p>
            <span
              className={`border px-1.5 py-0.5 text-[10px] uppercase tracking-wider ${
                source.enabled
                  ? 'border-teal-600/50 text-teal-700 dark:text-teal-400'
                  : 'border-line text-muted'
              }`}
            >
              {source.enabled ? 'On' : 'Paused'}
            </span>
            {source.auto_publish && (
              <span className="border border-yellow-600/50 px-1.5 py-0.5 text-[10px] uppercase tracking-wider text-yellow-700 dark:text-yellow-400">
                Auto-publish
              </span>
            )}
          </div>

          <a
            href={href}
            target="_blank"
            rel="noreferrer"
            className="mt-1 inline-flex max-w-full items-center gap-1 truncate text-xs text-muted hover:text-teal-700 dark:hover:text-teal-400"
          >
            <span className="truncate">{source.kind === 'instagram' ? `@${source.target}` : source.target}</span>
            <ExternalLink className="size-3 shrink-0" />
          </a>

          {source.notes && <p className="mt-1.5 text-xs italic text-muted">{source.notes}</p>}

          <p className="mt-2 text-xs text-muted">
            {run ? (
              <>
                Last run {timeAgo(run.finished_at || run.queued_at)} ·{' '}
                <span
                  className={
                    run.status === 'blocked' || run.status === 'failed'
                      ? 'text-rose-700 dark:text-rose-300'
                      : 'text-ink/80 dark:text-bone/80'
                  }
                >
                  {run.status}
                </span>
                {' · '}
                {run.published > 0 ? `${run.published} live, ` : ''}
                {run.added} to review, {run.skipped} skipped
              </>
            ) : source.last_run_at ? (
              `Last checked ${timeAgo(source.last_run_at)}`
            ) : (
              'Not scraped yet'
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 sm:shrink-0">
          <button
            type="button"
            disabled={isBusy}
            onClick={() => onToggle(source, { enabled: !source.enabled })}
            className="cursor-pointer border border-line px-3 py-1.5 text-xs uppercase tracking-wider transition-colors hover:border-ink/40 disabled:opacity-50 dark:hover:border-bone/40"
          >
            {source.enabled ? 'Pause' : 'Enable'}
          </button>

          <label className="flex cursor-pointer items-center gap-1.5 border border-line px-2.5 py-1.5 text-xs text-muted hover:border-ink/40 dark:hover:border-bone/40">
            <input
              type="checkbox"
              disabled={isBusy}
              checked={Boolean(source.auto_publish)}
              onChange={(e) => onToggle(source, { auto_publish: e.target.checked })}
              className="size-3.5 accent-teal-600 cursor-pointer"
            />
            <span>Auto</span>
          </label>

          <button
            type="button"
            disabled={isBusy}
            onClick={() => onRun(source)}
            className="cursor-pointer inline-flex items-center gap-1.5 bg-ink px-3 py-1.5 text-xs uppercase tracking-wider text-ivory transition-colors hover:bg-teal-700 disabled:opacity-50 dark:bg-bone dark:text-ink dark:hover:bg-teal-400"
          >
            {busyId === `run-${source.id}` ? (
              <Loader2 className="size-3.5 animate-spin" />
            ) : (
              <Play className="size-3" />
            )}
            Scrape now
          </button>

          {confirmDelete ? (
            <span className="inline-flex items-center gap-1.5 text-xs">
              <button
                type="button"
                disabled={isBusy}
                onClick={() => onDelete(source.id)}
                className="cursor-pointer bg-rose-700 px-2.5 py-1.5 text-white hover:bg-rose-600 disabled:opacity-50"
              >
                Remove
              </button>
              <button
                type="button"
                onClick={() => setConfirmDelete(false)}
                className="cursor-pointer px-1.5 py-1.5 text-muted"
              >
                Cancel
              </button>
            </span>
          ) : (
            <button
              type="button"
              onClick={() => setConfirmDelete(true)}
              aria-label={`Remove ${source.name}`}
              className="cursor-pointer p-1.5 text-muted transition-colors hover:text-rose-600"
            >
              <Trash2 className="size-4" />
            </button>
          )}
        </div>
      </div>
    </li>
  );
}

export default function SourcesPanel({ token, reloadKey, onNotice, onAuthError, onJumpToRuns }) {
  const [data, setData] = useState({ sources: [], suggested_instagram: [], agent: null, instagram_cooldown: null });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busyId, setBusyId] = useState('');
  const [showAdd, setShowAdd] = useState(false);
  const [form, setForm] = useState({
    kind: 'web',
    name: '',
    target: '',
    link_pattern: '',
    enabled: false,
    auto_publish: false,
    notes: '',
  });

  const [refreshTick, setRefreshTick] = useState(0);
  const load = useCallback(() => setRefreshTick((n) => n + 1), []);

  useEffect(() => {
    let cancelled = false;
    adminRequest(token, '/api/admin/sources')
      .then((res) => {
        if (cancelled) return;
        setData(res);
        setError('');
      })
      .catch((err) => {
        if (cancelled) return;
        if (err.status === 401) onAuthError();
        else setError(err.status ? err.message : "Couldn't load sources. Check that the new Supabase tables are created.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token, onAuthError, reloadKey, refreshTick]);

  const websites = data.sources.filter((s) => s.kind === 'web');
  const instagrams = data.sources.filter((s) => s.kind === 'instagram');

  const handleToggle = async (source, patch) => {
    setBusyId(`edit-${source.id}`);
    setError('');
    try {
      const updated = await adminRequest(token, `/api/admin/sources/${source.id}`, {
        method: 'PATCH',
        body: patch,
      });
      setData((prev) => ({
        ...prev,
        sources: prev.sources.map((s) => (s.id === updated.id ? updated : s)),
      }));
      onNotice(`Updated "${updated.name}".`);
    } catch (err) {
      if (err.status === 401) onAuthError();
      else setError(err.message);
    } finally {
      setBusyId('');
    }
  };

  const handleRunSource = async (source) => {
    setBusyId(`run-${source.id}`);
    setError('');
    try {
      const res = await adminRequest(token, `/api/admin/sources/${source.id}/run`, { method: 'POST' });
      onNotice(res.message || `Queued "${source.name}".`);
      load();
    } catch (err) {
      if (err.status === 401) onAuthError();
      else setError(err.message);
    } finally {
      setBusyId('');
    }
  };

  const handleRunAll = async (kind) => {
    setBusyId(`all-${kind}`);
    setError('');
    try {
      const res = await adminRequest(token, '/api/admin/runs', { method: 'POST', body: { kind } });
      onNotice(res.message || `Queued ${kind} scrape.`);
      load();
    } catch (err) {
      if (err.status === 401) onAuthError();
      else setError(err.message);
    } finally {
      setBusyId('');
    }
  };

  const handleDelete = async (sourceId) => {
    setBusyId(`del-${sourceId}`);
    setError('');
    try {
      await adminRequest(token, `/api/admin/sources/${sourceId}`, { method: 'DELETE' });
      setData((prev) => ({
        ...prev,
        sources: prev.sources.filter((s) => s.id !== sourceId),
      }));
      onNotice('Source removed.');
    } catch (err) {
      if (err.status === 401) onAuthError();
      else setError(err.message);
    } finally {
      setBusyId('');
    }
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    setBusyId('create');
    setError('');
    try {
      await adminRequest(token, '/api/admin/sources', { method: 'POST', body: form });
      setForm({ kind: form.kind, name: '', target: '', link_pattern: '', enabled: false, auto_publish: false, notes: '' });
      setShowAdd(false);
      onNotice('Source added.');
      load();
    } catch (err) {
      if (err.status === 401) onAuthError();
      else setError(err.message);
    } finally {
      setBusyId('');
    }
  };

  const handleWatchSuggested = async (handle) => {
    setBusyId(`suggest-${handle}`);
    setError('');
    try {
      await adminRequest(token, '/api/admin/sources', {
        method: 'POST',
        body: {
          kind: 'instagram',
          name: `@${handle}`,
          target: handle,
          enabled: true,
          auto_publish: false,
          notes: 'Added from organiser handles on existing events',
        },
      });
      onNotice(`Now watching @${handle}.`);
      load();
    } catch (err) {
      if (err.status === 401) onAuthError();
      else setError(err.message);
    } finally {
      setBusyId('');
    }
  };

  return (
    <div className="space-y-8">
      {/* Top status & bulk actions bar */}
      <div className="flex flex-wrap items-center justify-between gap-4 border border-line p-4">
        <div className="space-y-1 text-sm">
          <div className="flex items-center gap-2.5">
            <span
              className={`size-2 rounded-full ${
                data.agent?.online ? 'bg-teal-500' : 'bg-muted/50'
              }`}
            />
            <span>
              Instagram helper:{' '}
              <strong className="font-medium">
                {data.agent?.online ? 'online' : 'offline'}
              </strong>
              {data.agent?.last_seen && (
                <span className="text-xs italic text-muted"> (last seen {timeAgo(data.agent.last_seen)})</span>
              )}
            </span>
          </div>
          {data.instagram_cooldown && (
            <p className="text-xs text-amber-700 dark:text-amber-400">
              {data.instagram_cooldown.reason} ({data.instagram_cooldown.label} left)
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busyId === 'all-web'}
            onClick={() => handleRunAll('web')}
            className="cursor-pointer inline-flex items-center gap-1.5 border border-line px-3 py-2 text-xs uppercase tracking-wider transition-colors hover:border-ink/40 disabled:opacity-50 dark:hover:border-bone/40"
          >
            {busyId === 'all-web' ? <Loader2 className="size-3.5 animate-spin" /> : <Globe className="size-3.5" />}
            Scrape all websites
          </button>
          <button
            type="button"
            disabled={busyId === 'all-instagram'}
            onClick={() => handleRunAll('instagram')}
            className="cursor-pointer inline-flex items-center gap-1.5 bg-ink px-3.5 py-2 text-xs uppercase tracking-wider text-ivory transition-colors hover:bg-teal-700 disabled:opacity-50 dark:bg-bone dark:text-ink dark:hover:bg-teal-400"
          >
            {busyId === 'all-instagram' ? (
              <Loader2 className="size-3.5 animate-spin" />
            ) : (
              <Camera className="size-3.5" />
            )}
            Scrape all Instagram
          </button>
          <button
            type="button"
            onClick={() => setShowAdd((v) => !v)}
            className="cursor-pointer inline-flex items-center gap-1.5 border border-line px-3 py-2 text-xs uppercase tracking-wider transition-colors hover:border-teal-700 hover:text-teal-700 dark:hover:border-teal-400 dark:hover:text-teal-400"
          >
            <Plus className="size-3.5" />
            Add source
          </button>
        </div>
      </div>

      {error && (
        <p role="alert" className="flex items-start gap-2 border border-rose-500/40 bg-rose-500/5 p-3 text-sm text-rose-700 dark:text-rose-300">
          <AlertCircle className="mt-0.5 size-4 shrink-0" />
          <span>{error}</span>
        </p>
      )}

      {/* Add Source form */}
      {showAdd && (
        <form onSubmit={handleCreate} className="space-y-4 border border-line p-5">
          <div className="flex items-center justify-between">
            <h2 className="font-display text-2xl tracking-[0.02em]">Add a source</h2>
            <button
              type="button"
              onClick={() => setShowAdd(false)}
              className="cursor-pointer text-xs uppercase tracking-wider text-muted hover:text-ink dark:hover:text-bone"
            >
              Close
            </button>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div>
              <label className={labelClass} htmlFor="src-kind">Type</label>
              <select
                id="src-kind"
                value={form.kind}
                onChange={(e) => setForm((f) => ({ ...f, kind: e.target.value }))}
                className={`${inputClass} cursor-pointer bg-ivory dark:bg-ink`}
              >
                <option value="web">Website</option>
                <option value="instagram">Instagram account</option>
              </select>
            </div>

            <div>
              <label className={labelClass} htmlFor="src-name">Name</label>
              <input
                id="src-name"
                required
                value={form.name}
                onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
                placeholder={form.kind === 'web' ? 'e.g. Luma Chennai' : 'e.g. @thebackyard'}
                className={inputClass}
              />
            </div>

            <div>
              <label className={labelClass} htmlFor="src-target">
                {form.kind === 'web' ? 'Listing URL' : 'Instagram handle'}
              </label>
              <input
                id="src-target"
                required
                value={form.target}
                onChange={(e) => setForm((f) => ({ ...f, target: e.target.value }))}
                placeholder={form.kind === 'web' ? 'https://...' : '@handle'}
                className={inputClass}
              />
            </div>
          </div>

          {form.kind === 'web' && (
            <div>
              <label className={labelClass} htmlFor="src-pattern">Event link regex (optional)</label>
              <input
                id="src-pattern"
                value={form.link_pattern}
                onChange={(e) => setForm((f) => ({ ...f, link_pattern: e.target.value }))}
                placeholder="e.g. https?://example\.com/events/[a-z0-9-]+"
                className={inputClass}
              />
            </div>
          )}

          <div>
            <label className={labelClass} htmlFor="src-notes">Notes (optional)</label>
            <input
              id="src-notes"
              value={form.notes}
              onChange={(e) => setForm((f) => ({ ...f, notes: e.target.value }))}
              placeholder="Any notes about this source"
              className={inputClass}
            />
          </div>

          <div className="flex flex-wrap items-center gap-6 pt-1 text-sm">
            <label className="flex cursor-pointer items-center gap-2">
              <input
                type="checkbox"
                checked={form.enabled}
                onChange={(e) => setForm((f) => ({ ...f, enabled: e.target.checked }))}
                className="size-4 accent-teal-600"
              />
              Enable immediately
            </label>
            <label className="flex cursor-pointer items-center gap-2">
              <input
                type="checkbox"
                checked={form.auto_publish}
                onChange={(e) => setForm((f) => ({ ...f, auto_publish: e.target.checked }))}
                className="size-4 accent-teal-600"
              />
              Auto-publish (JSON-LD only on websites)
            </label>
            <button
              type="submit"
              disabled={busyId === 'create'}
              className="ml-auto cursor-pointer bg-ink px-5 py-2 font-display text-lg tracking-[0.12em] text-ivory transition-colors hover:bg-teal-700 disabled:opacity-50 dark:bg-bone dark:text-ink dark:hover:bg-teal-400"
            >
              {busyId === 'create' ? 'Saving...' : 'Save source'}
            </button>
          </div>
        </form>
      )}

      {loading && data.sources.length === 0 ? (
        <p className="flex items-center gap-2 py-8 text-muted">
          <Loader2 className="size-4 animate-spin" /> Loading sources...
        </p>
      ) : (
        <>
          {/* Websites */}
          <section className="space-y-3">
            <div className="flex items-baseline justify-between">
              <h2 className="font-display text-3xl tracking-[0.02em]">
                Websites <span className="text-lg text-muted">{websites.length}</span>
              </h2>
              <p className="text-xs italic text-muted">
                Scheduled every 6 hours on GitHub Actions. Auto-publish applies only to JSON-LD events.
              </p>
            </div>
            {websites.length === 0 ? (
              <p className="border border-dashed border-line p-6 text-center text-sm italic text-muted">
                No websites added yet. Run python tools/seed_sources.py or click Add source.
              </p>
            ) : (
              <ul className="space-y-2.5">
                {websites.map((src) => (
                  <SourceRow
                    key={src.id}
                    source={src}
                    busyId={busyId}
                    onToggle={handleToggle}
                    onRun={handleRunSource}
                    onDelete={handleDelete}
                  />
                ))}
              </ul>
            )}
          </section>

          {/* Instagram */}
          <section className="space-y-3">
            <div className="flex items-baseline justify-between">
              <h2 className="font-display text-3xl tracking-[0.02em]">
                Instagram <span className="text-lg text-muted">{instagrams.length}</span>
              </h2>
              <p className="text-xs italic text-muted">
                Runs on your computer via the local helper. 4-hour safety cooldown between runs.
              </p>
            </div>
            {instagrams.length === 0 ? (
              <p className="border border-dashed border-line p-6 text-center text-sm italic text-muted">
                No Instagram accounts watched yet. Run python tools/seed_sources.py or add one above.
              </p>
            ) : (
              <ul className="space-y-2.5">
                {instagrams.map((src) => (
                  <SourceRow
                    key={src.id}
                    source={src}
                    busyId={busyId}
                    onToggle={handleToggle}
                    onRun={handleRunSource}
                    onDelete={handleDelete}
                  />
                ))}
              </ul>
            )}
          </section>

          {/* Suggested Instagram accounts */}
          {data.suggested_instagram.length > 0 && (
            <section className="space-y-3 border-t border-line pt-6">
              <div>
                <h2 className="font-display text-2xl tracking-[0.02em]">Suggested Instagram accounts</h2>
                <p className="text-xs italic text-muted">
                  Organiser handles already found on your events that aren&apos;t watched yet.
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                {data.suggested_instagram.map((item) => (
                  <div
                    key={item.handle}
                    className="inline-flex items-center gap-2.5 border border-line px-3 py-1.5 text-xs"
                  >
                    <a
                      href={`https://www.instagram.com/${item.handle}/`}
                      target="_blank"
                      rel="noreferrer"
                      className="hover:text-teal-700 dark:hover:text-teal-400"
                    >
                      @{item.handle}
                    </a>
                    <span className="text-muted">({item.event_count})</span>
                    <button
                      type="button"
                      disabled={busyId === `suggest-${item.handle}`}
                      onClick={() => handleWatchSuggested(item.handle)}
                      className="cursor-pointer font-semibold uppercase tracking-wider text-teal-700 hover:underline disabled:opacity-50 dark:text-teal-400"
                    >
                      Watch
                    </button>
                  </div>
                ))}
              </div>
            </section>
          )}

          <p className="text-right text-xs text-muted">
            <button
              type="button"
              onClick={onJumpToRuns}
              className="cursor-pointer underline decoration-line underline-offset-4 hover:text-teal-700 dark:hover:text-teal-400"
            >
              View run history
            </button>
          </p>
        </>
      )}
    </div>
  );
}
