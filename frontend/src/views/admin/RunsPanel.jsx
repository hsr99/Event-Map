import { useEffect, useState } from 'react';
import { AlertCircle, ChevronDown, ExternalLink, Loader2 } from 'lucide-react';
import { adminRequest } from '../../lib/api';

const STATUS_STYLE = {
  queued: 'border-amber-600/50 text-amber-700 dark:text-amber-400',
  running: 'border-sky-600/50 text-sky-700 dark:text-sky-400',
  done: 'border-teal-600/50 text-teal-700 dark:text-teal-400',
  failed: 'border-rose-500/60 text-rose-700 dark:text-rose-300',
  blocked: 'border-rose-500/60 bg-rose-500/5 text-rose-700 dark:text-rose-300',
  cancelled: 'border-line text-muted',
};

const OUTCOME_STYLE = {
  published: 'text-teal-700 dark:text-teal-400',
  added: 'text-yellow-700 dark:text-yellow-400',
  retry: 'text-amber-700 dark:text-amber-400',
  skipped: 'text-muted',
  blocked: 'text-rose-700 dark:text-rose-300',
  failed: 'text-rose-700 dark:text-rose-300',
};

const timeAgo = (iso) => {
  if (!iso) return '';
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
};

const durationText = (startIso, endIso) => {
  if (!startIso || !endIso) return '';
  const secs = Math.max(1, Math.round((new Date(endIso) - new Date(startIso)) / 1000));
  if (secs < 60) return `${secs}s`;
  const mins = Math.floor(secs / 60);
  const rem = secs % 60;
  return rem ? `${mins}m ${rem}s` : `${mins}m`;
};

export default function RunsPanel({ token, reloadKey, onAuthError }) {
  const [runs, setRuns] = useState([]);
  const [filter, setFilter] = useState('all'); // all | web | instagram
  const [openId, setOpenId] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const [pollTick, setPollTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    const qs = filter === 'all' ? '' : `&kind=${filter}`;
    adminRequest(token, `/api/admin/runs?limit=50${qs}`)
      .then((list) => {
        if (cancelled) return;
        setRuns(list);
        setError('');
      })
      .catch((err) => {
        if (cancelled) return;
        if (err.status === 401) onAuthError();
        else setError(err.status ? err.message : "Couldn't load run history.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token, filter, onAuthError, reloadKey, pollTick]);

  const hasActive = runs.some((r) => r.status === 'queued' || r.status === 'running');

  // Auto-refresh every 15s while a run is queued or running.
  useEffect(() => {
    if (!hasActive) return undefined;
    const id = setInterval(() => setPollTick((n) => n + 1), 15000);
    return () => clearInterval(id);
  }, [hasActive]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-xs">
          {[
            ['all', 'All runs'],
            ['web', 'Websites'],
            ['instagram', 'Instagram'],
          ].map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setFilter(id)}
              className={`cursor-pointer border px-3 py-1.5 uppercase tracking-wider transition-colors ${
                filter === id
                  ? 'border-ink bg-ink text-ivory dark:border-bone dark:bg-bone dark:text-ink'
                  : 'border-line text-muted hover:border-ink/40 dark:hover:border-bone/40'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {hasActive && (
          <p className="flex items-center gap-2 text-xs italic text-muted">
            <Loader2 className="size-3.5 animate-spin" />
            Refreshing every 15s while active
          </p>
        )}
      </div>

      {error && (
        <p role="alert" className="flex items-start gap-2 border border-rose-500/40 bg-rose-500/5 p-3 text-sm text-rose-700 dark:text-rose-300">
          <AlertCircle className="mt-0.5 size-4 shrink-0" />
          <span>{error}</span>
        </p>
      )}

      {loading && runs.length === 0 ? (
        <p className="flex items-center gap-2 py-8 text-muted">
          <Loader2 className="size-4 animate-spin" /> Loading run history...
        </p>
      ) : runs.length === 0 ? (
        <p className="py-12 text-center italic text-muted">No scrape runs recorded yet.</p>
      ) : (
        <ul className="space-y-2.5">
          {runs.map((run) => {
            const open = openId === run.id;
            const title =
              run.source_name || (run.kind === 'web' ? 'All enabled websites' : 'All enabled Instagram accounts');
            const dur = durationText(run.started_at, run.finished_at);
            const entries = Array.isArray(run.log) ? run.log : [];

            return (
              <li key={run.id} className="border border-line">
                <button
                  type="button"
                  onClick={() => setOpenId(open ? null : run.id)}
                  aria-expanded={open}
                  className="flex w-full cursor-pointer items-start justify-between gap-4 p-4 text-left transition-colors hover:bg-ink/[0.03] dark:hover:bg-bone/[0.03]"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`border px-1.5 py-0.5 text-[10px] uppercase tracking-wider ${
                          STATUS_STYLE[run.status] || 'border-line text-muted'
                        }`}
                      >
                        {run.status}
                      </span>
                      <span className="border border-line px-1.5 py-0.5 text-[10px] uppercase tracking-wider text-muted">
                        {run.kind}
                      </span>
                      <span className="text-[10px] uppercase tracking-wider text-muted">{run.trigger}</span>
                      <span className="font-medium">{title}</span>
                    </div>

                    <p className="mt-1.5 text-xs text-muted">
                      #{run.id} · {timeAgo(run.queued_at)}
                      {dur ? ` · ${dur}` : ''} · found {run.found}, published {run.published}, to review {run.added},
                      skipped {run.skipped}
                    </p>
                  </div>

                  <ChevronDown className={`mt-1 size-4 shrink-0 text-muted transition-transform ${open ? 'rotate-180' : ''}`} />
                </button>

                {open && (
                  <div className="space-y-3 border-t border-line p-4 text-xs">
                    {run.error && (
                      <p className="border border-rose-500/40 bg-rose-500/5 p-2.5 text-rose-700 dark:text-rose-300">
                        {run.error}
                      </p>
                    )}

                    {entries.length === 0 ? (
                      <p className="italic text-muted">No per-URL log entries recorded for this run.</p>
                    ) : (
                      <ul className="divide-y divide-line">
                        {entries.map((item, idx) => (
                          <li key={idx} className="flex flex-col gap-1 py-2 sm:flex-row sm:items-baseline sm:gap-3">
                            <span
                              className={`w-20 shrink-0 uppercase tracking-wider font-semibold ${
                                OUTCOME_STYLE[item.outcome] || 'text-muted'
                              }`}
                            >
                              {item.outcome}
                            </span>
                            <div className="min-w-0 flex-1">
                              {item.url && (
                                <a
                                  href={item.url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex max-w-full items-center gap-1 truncate text-ink/85 hover:text-teal-700 dark:text-bone/85 dark:hover:text-teal-400"
                                >
                                  <span className="truncate">{item.url}</span>
                                  <ExternalLink className="size-3 shrink-0" />
                                </a>
                              )}
                              <p className="italic text-muted">
                                {item.source ? `[${item.source}] ` : ''}
                                {item.reason}
                              </p>
                            </div>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
