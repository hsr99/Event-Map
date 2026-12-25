import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import {
  AlertCircle,
  CheckCircle2,
  Copy,
  ChevronDown,
  Eye,
  EyeOff,
  ExternalLink,
  Loader2,
  Lock,
  LogOut,
  MapPin,
  Plus,
  RefreshCw,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import ChennaiMap from '../components/ChennaiMap';
import SourcesPanel from './admin/SourcesPanel';
import RunsPanel from './admin/RunsPanel';
import { adminRequest } from '../lib/api';
import { formatDate, formatTime } from '../lib/format';

const TOKEN_KEY = 'jarvis-admin-token';

const CATEGORIES = [
  { id: 'concerts', name: 'Concerts & Gigs' },
  { id: 'tech-events', name: 'Tech Events' },
  { id: 'social-gatherings', name: 'Social Gatherings' },
  { id: 'college-culturals', name: 'College Culturals' },
  { id: 'movies', name: 'Movies & Screenings' },
];

const TABS = [
  { id: 'review', label: 'To review' },
  { id: 'published', label: 'Live' },
  { id: 'hidden', label: 'Hidden' },
  { id: 'sources', label: 'Sources' },
  { id: 'runs', label: 'Runs' },
];
const EVENT_TABS = new Set(['review', 'published', 'hidden']);

const FIELD_LABELS = {
  title: 'title',
  category: 'category',
  venue: 'venue',
  area: 'area',
  date: 'date',
  lat: 'map pin',
  lng: 'map pin',
};

const STATUS_NAMES = { published: 'Live', review: 'In review', hidden: 'Hidden', expired: 'Expired' };

const IST_OFFSET_MS = 330 * 60 * 1000;
const DAY_MS = 24 * 60 * 60 * 1000;

// Classify an event's schedule in Chennai time: 'live' | 'upcoming' | 'ended' | 'undated'
const eventTiming = (event, now = Date.now()) => {
  if (!event?.date) return 'undated';
  const start = new Date(event.date).getTime();
  if (Number.isNaN(start)) return 'undated';
  if (start > now) return 'upcoming';
  const explicitEnd = event.end_date ? new Date(event.end_date).getTime() : Number.NaN;
  const end = Number.isNaN(explicitEnd)
    ? Math.floor((start + IST_OFFSET_MS) / DAY_MS) * DAY_MS + DAY_MS - IST_OFFSET_MS
    : explicitEnd;
  return now <= end ? 'live' : 'ended';
};

const TIMING_BADGES = {
  live: {
    label: 'Happening now',
    className: 'border-emerald-600/60 bg-emerald-500/10 text-emerald-700 dark:border-emerald-400/60 dark:text-emerald-300',
    dot: true,
  },
  upcoming: {
    label: 'Upcoming',
    className: 'border-sky-600/50 text-sky-700 dark:border-sky-400/50 dark:text-sky-300',
  },
  ended: {
    label: 'Ended',
    className: 'border-line text-muted',
  },
};

const TIMING_FILTERS = [
  { id: 'all', label: 'All' },
  { id: 'live', label: 'Happening now' },
  { id: 'upcoming', label: 'Upcoming' },
  { id: 'ended', label: 'Ended' },
];

const PRECISION_NOTES = {
  venue: { text: 'Exact venue pin', tone: 'ok' },
  area: { text: 'Pinned to the neighbourhood centre, not the exact venue', tone: 'warn' },
  city: { text: 'Pinned to the centre of Chennai: venue not recognised. Set the area or adjust the pin.', tone: 'bad' },
  road: { text: 'Only a long road is named (ECR, OMR): the pin is a general point. Check it.', tone: 'bad' },
  manual: { text: 'Pin set by hand, from a map lookup or from a QR code', tone: 'ok' },
};

// Session-only storage: automatically logged out as soon as the tab or browser closes.
const readToken = () => {
  try {
    // Wipe any legacy persistent login from earlier versions.
    localStorage.removeItem(TOKEN_KEY);
    return sessionStorage.getItem(TOKEN_KEY) || '';
  } catch {
    return '';
  }
};
const saveToken = (token) => {
  try {
    localStorage.removeItem(TOKEN_KEY);
    if (token) sessionStorage.setItem(TOKEN_KEY, token);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable: stays signed in in memory only */
  }
};

// ISO timestamp -> value for a datetime-local input, in Chennai time.
const toLocalInput = (iso) => {
  if (!iso) return '';
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Kolkata',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    })
      .formatToParts(new Date(iso))
      .map((p) => [p.type, p.value]),
  );
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
};

const toDraft = (ev) => ({
  title: ev.title || '',
  category: ev.category || '',
  venue: ev.venue || '',
  area: ev.area || '',
  date: toLocalInput(ev.date),
  end_date: toLocalInput(ev.end_date),
  is_free: Boolean(ev.is_free),
  price: ev.is_free ? '' : String(ev.price ?? ''),
  prize_pool: ev.prize_pool || '',
  booking_link: ev.booking_link || '',
  website_url: ev.website_url || '',
  contact_phone: ev.contact_phone || '',
  instagram: ev.instagram || '',
  description: ev.description || '',
  full_description: ev.full_description || '',
  schedule: Array.isArray(ev.schedule)
    ? ev.schedule.map((s) => ({
        date: s.date || '',
        time: s.time || '',
        artist: s.artist || s.title || '',
        role: s.role || '',
        accompanists: s.accompanists || '',
        stage: s.stage || '',
        price: s.price != null ? String(s.price) : '',
        is_free: s.is_free === true,
        booking_link: s.booking_link || '',
      }))
    : [],
  is_featured: Boolean(ev.is_featured),
  lat: ev.lat ?? '',
  lng: ev.lng ?? '',
});

// Only send what changed, in the shape the API expects.
const changesFrom = (original, draft) => {
  const out = {};
  for (const key of ['title', 'category', 'venue', 'area', 'date', 'end_date', 'prize_pool', 'booking_link', 'website_url', 'contact_phone', 'instagram', 'description', 'full_description']) {
    if (draft[key] !== original[key]) out[key] = draft[key];
  }
  if (JSON.stringify(draft.schedule) !== JSON.stringify(original.schedule)) {
    out.schedule = draft.schedule
      .filter((s) => (s.artist || '').trim())
      .map((s) => {
        const slot = { artist: s.artist.trim() };
        if (s.date.trim()) slot.date = s.date.trim();
        if (s.time.trim()) slot.time = s.time.trim();
        if (s.role.trim()) slot.role = s.role.trim();
        if (s.accompanists.trim()) slot.accompanists = s.accompanists.trim();
        if (s.stage.trim()) slot.stage = s.stage.trim();
        if (s.booking_link.trim()) slot.booking_link = s.booking_link.trim();
        if (s.is_free) {
          slot.is_free = true;
          slot.price = 0;
        } else if (s.price !== '') {
          slot.price = Number(s.price);
          slot.is_free = slot.price === 0;
        }
        return slot;
      });
  }
  if (draft.is_featured !== original.is_featured) out.is_featured = draft.is_featured;
  if (draft.is_free !== original.is_free || draft.price !== original.price) {
    out.is_free = draft.is_free;
    out.price = draft.is_free ? 0 : Number(draft.price || 0);
  }
  if (String(draft.lat) !== String(original.lat) || String(draft.lng) !== String(original.lng)) {
    const lat = draft.lat === '' ? null : Number(draft.lat);
    const lng = draft.lng === '' ? null : Number(draft.lng);
    out.lat = Number.isFinite(lat) ? lat : null;
    out.lng = Number.isFinite(lng) ? lng : null;
  }
  return out;
};

const timeAgo = (iso) => {
  if (!iso) return '';
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 60) return `${Math.max(mins, 1)}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
};

const inputClass =
  'w-full border-b border-line bg-transparent py-2 font-serif text-base outline-none transition-colors focus:border-teal-700 dark:focus:border-teal-400';
const labelClass = 'mb-1 block text-[11px] uppercase tracking-widest text-muted';

// --------------------------------------------------------------------------
// Password gate
// --------------------------------------------------------------------------
function PasswordGate({ onUnlock, initialError }) {
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState(initialError || '');
  const [checking, setChecking] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    if (!password.trim()) return;
    setChecking(true);
    setError('');
    try {
      await adminRequest(password.trim(), '/api/admin/session');
      onUnlock(password.trim());
    } catch (err) {
      setError(err.status ? err.message : "Couldn't reach the server. It may be waking up, so try again in a minute.");
    } finally {
      setChecking(false);
    }
  };

  return (
    <form onSubmit={submit} className="mx-auto mt-16 max-w-sm border border-line p-6 sm:p-8">
      <div className="flex items-center gap-3 text-muted">
        <Lock className="size-4" strokeWidth={1.5} />
        <p className="text-[11px] uppercase tracking-[0.3em]">Review desk</p>
      </div>
      <h1 className="mt-4 font-display text-4xl uppercase tracking-[0.02em]">Admin sign-in</h1>
      <label htmlFor="admin-password" className={`${labelClass} mt-8`}>
        Password
      </label>
      <div className="relative">
        <input
          id="admin-password"
          type={showPassword ? 'text' : 'password'}
          autoComplete="current-password"
          autoFocus
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className={`${inputClass} pr-10`}
        />
        <button
          type="button"
          onClick={() => setShowPassword((v) => !v)}
          aria-label={showPassword ? 'Hide password' : 'Show password'}
          className="cursor-pointer absolute right-0 top-1/2 -translate-y-1/2 p-1.5 text-muted transition-colors hover:text-ink dark:hover:text-bone"
        >
          {showPassword ? <EyeOff className="size-4" strokeWidth={1.5} /> : <Eye className="size-4" strokeWidth={1.5} />}
        </button>
      </div>
      {error && (
        <p role="alert" className="mt-4 flex items-start gap-2 text-sm text-rose-700 dark:text-rose-300">
          <AlertCircle className="mt-0.5 size-4 shrink-0" />
          <span>{error}</span>
        </p>
      )}
      <button
        type="submit"
        disabled={checking || !password.trim()}
        className="mt-8 flex w-full cursor-pointer items-center justify-center gap-2 bg-ink px-6 py-3 font-display text-lg tracking-[0.14em] text-ivory transition-colors hover:bg-teal-700 disabled:opacity-50 dark:bg-bone dark:text-ink dark:hover:bg-teal-400"
      >
        {checking && <Loader2 className="size-4 animate-spin" />}
        Unlock
      </button>
    </form>
  );
}

// --------------------------------------------------------------------------
// One submission: summary row + editor
// --------------------------------------------------------------------------
function EventEditor({ event, token, theme, open, onToggle, onChanged, onRemoved, onAuthError }) {
  const original = useMemo(() => toDraft(event), [event]);
  const [draft, setDraft] = useState(original);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);

  // When the saved event changes (after a save), start editing from the new values.
  const [draftSource, setDraftSource] = useState(original);
  if (draftSource !== original) {
    setDraftSource(original);
    setDraft(original);
  }

  const changes = changesFrom(original, draft);
  const dirty = Object.keys(changes).length > 0;
  const set = (key) => (e) => setDraft((d) => ({ ...d, [key]: e.target.type === 'checkbox' ? e.target.checked : e.target.value }));

  const missing = [...new Set((event.missing || []).map((f) => FIELD_LABELS[f] || f))];
  const sub = event.submission || {};
  const extractedBy = sub.extracted_data?._backend || sub.extracted_data?.backend;
  const rawConfidence = sub.extracted_data?.confidence;
  // Older poster submissions stored VLM per-field scores under `confidence` (without `level`/`reasons`/`notes`).
  const confidence =
    rawConfidence && typeof rawConfidence.level === 'string'
      ? {
          level: rawConfidence.level,
          reasons: Array.isArray(rawConfidence.reasons) ? rawConfidence.reasons : [],
          notes: Array.isArray(rawConfidence.notes) ? rawConfidence.notes : [],
        }
      : null;
  const precision = PRECISION_NOTES[event.location_precision];
  const hasPin = typeof event.lat === 'number' && typeof event.lng === 'number';
  const duplicates = event.duplicates || [];
  const timing = eventTiming(event);
  const timingBadge = TIMING_BADGES[timing];

  const run = async (label, fn) => {
    setBusy(label);
    setError('');
    try {
      await fn();
    } catch (err) {
      if (err.status === 401) onAuthError();
      else setError(err.status ? err.message : "Couldn't reach the server. Try again.");
    } finally {
      setBusy('');
    }
  };

  const save = () =>
    run('save', async () => {
      const updated = await adminRequest(token, `/api/admin/events/${event.id}`, { method: 'PATCH', body: changes });
      onChanged(updated);
    });

  const setStatus = (status) =>
    run(status, async () => {
      if (dirty) await adminRequest(token, `/api/admin/events/${event.id}`, { method: 'PATCH', body: changes });
      const updated = await adminRequest(token, `/api/admin/events/${event.id}/status`, {
        method: 'POST',
        body: { status },
      });
      onChanged(updated);
    });

  const rescrape = () =>
    run('rescrape', async () => {
      const res = await adminRequest(token, `/api/admin/events/${event.id}/rescrape`, { method: 'POST' });
      const fields = res.updated_fields || [];
      const msg = fields.length > 0 ? `Re-scraped: updated ${fields.join(', ')}.` : 'Re-scraped: no new details found.';
      onChanged(res.event, msg);
    });

  const uploadPoster = (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    run('poster', async () => {
      const form = new FormData();
      form.append('poster', file);
      const updated = await adminRequest(token, `/api/admin/events/${event.id}/poster`, {
        method: 'POST',
        body: form,
      });
      onChanged(updated, 'Poster updated.');
    });
  };

  const remove = () =>
    run('delete', async () => {
      await adminRequest(token, `/api/admin/events/${event.id}`, { method: 'DELETE' });
      onRemoved(event.id);
    });

  const mapEvent = useMemo(() => (hasPin ? [{ ...event, isFree: Boolean(event.is_free) }] : []), [event, hasPin]);

  return (
    <li className={`border border-line transition-opacity ${timing === 'ended' && !open ? 'opacity-65 hover:opacity-100' : ''}`}>
      {/* Summary row */}
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="flex w-full cursor-pointer items-start gap-4 p-3 text-left transition-colors hover:bg-ink/[0.03] sm:p-4 dark:hover:bg-bone/[0.03]"
      >
        <div className="aspect-[3/4] w-14 shrink-0 overflow-hidden border border-line bg-ink/5 sm:w-16 dark:bg-bone/5">
          {event.image_url && <img src={event.image_url} alt="" className="size-full object-cover" loading="lazy" />}
        </div>
        <div className="min-w-0 flex-1">
          <p className="truncate font-display text-xl tracking-[0.02em] sm:text-2xl">
            {event.title || <span className="italic text-muted">Untitled poster</span>}
          </p>
          <p className="mt-0.5 truncate text-sm italic text-muted">
            {event.date ? `${formatDate(event.date)} · ${formatTime(event.date)}` : 'No date'} ·{' '}
            {(event.venue || '').split(',')[0] || 'No venue'}
          </p>
          <div className="mt-2 flex flex-wrap gap-1.5 text-[10px] uppercase tracking-wider">
            {timingBadge && (
              <span className={`inline-flex items-center gap-1.5 border px-1.5 py-0.5 ${timingBadge.className}`}>
                {timingBadge.dot && <span className="size-1.5 rounded-full bg-emerald-500 animate-pulse" />}
                {timingBadge.label}
              </span>
            )}
            {missing.length > 0 ? (
              <span className="border border-amber-600/50 px-1.5 py-0.5 text-amber-700 dark:text-amber-400">
                Needs {missing.join(', ')}
              </span>
            ) : (
              <span className="border border-teal-600/50 px-1.5 py-0.5 text-teal-700 dark:text-teal-400">Ready</span>
            )}
            {!event.is_free && !Number(event.price) && (
              <span className="border border-amber-600/50 px-1.5 py-0.5 text-amber-700 dark:text-amber-400">
                Check price
              </span>
            )}
            {confidence && (
              <span
                title={[...confidence.reasons, ...confidence.notes].join('\n')}
                className={`border px-1.5 py-0.5 ${
                  confidence.level === 'high'
                    ? 'border-teal-600/50 text-teal-700 dark:text-teal-400'
                    : 'border-rose-500/50 text-rose-700 dark:text-rose-300'
                }`}
              >
                {confidence.level === 'high' ? 'High confidence' : 'Low confidence'}
              </span>
            )}
            {duplicates.length > 0 && (
              <span className="flex items-center gap-1 border border-rose-500/60 bg-rose-500/5 px-1.5 py-0.5 text-rose-700 dark:text-rose-300">
                <Copy className="size-3" /> Possible duplicate
              </span>
            )}
            {['city', 'road'].includes(event.location_precision) && (
              <span className="border border-rose-500/50 px-1.5 py-0.5 text-rose-700 dark:text-rose-300">Rough pin</span>
            )}
            {sub.source && <span className="border border-line px-1.5 py-0.5 text-muted">{sub.source.replace('_', ' ')}</span>}
            {sub.created_at && <span className="px-1.5 py-0.5 text-muted">{timeAgo(sub.created_at)}</span>}
          </div>
        </div>
        <ChevronDown className={`mt-1 size-5 shrink-0 text-muted transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>

      {/* Editor */}
      {open && confidence && (confidence.reasons.length > 0 || confidence.notes.length > 0) && (
        <div className="border-t border-line px-4 py-3 text-sm">
          <p className="font-medium">Why this needs a look (at import)</p>
          <ul className="mt-1 list-disc pl-5 text-muted">
            {[...confidence.reasons, ...confidence.notes].map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        </div>
      )}
      {open && duplicates.length > 0 && (
        <div className="border-t border-rose-500/40 bg-rose-500/[0.04] p-4 sm:px-6">
          <p className="flex items-center gap-2 text-sm font-medium text-rose-700 dark:text-rose-300">
            <Copy className="size-4" /> Looks like {duplicates.length === 1 ? 'an event' : 'events'} already on record
          </p>
          <p className="mt-1 text-xs text-muted">
            If it's the same event, delete this one. A series (same design, new date) is fine to keep.
          </p>
          <ul className="mt-3 space-y-2">
            {duplicates.map((d) => (
              <li key={d.id} className="flex items-center gap-3 border border-line bg-ivory p-2 dark:bg-ink">
                <div className="aspect-[3/4] w-10 shrink-0 overflow-hidden border border-line bg-ink/5 dark:bg-bone/5">
                  {d.image_url && <img src={d.image_url} alt="" className="size-full object-cover" loading="lazy" />}
                </div>
                <div className="min-w-0 flex-1 text-sm">
                  <p className="truncate font-medium">{d.title || <span className="italic text-muted">Untitled poster</span>}</p>
                  <p className="truncate text-xs text-muted">
                    #{d.id} · {STATUS_NAMES[d.status] || d.status} ·{' '}
                    {d.date ? formatDate(d.date) : 'No date'} · {(d.venue || '').split(',')[0] || 'No venue'}
                  </p>
                </div>
                <span className="shrink-0 text-right text-[10px] uppercase tracking-wider text-rose-700 dark:text-rose-300">
                  {d.reason}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {open && (
        <div className="grid grid-cols-1 gap-8 border-t border-line p-4 sm:p-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
          <div className="space-y-4">
            {event.image_url ? (
              <div>
                <a href={event.image_url} target="_blank" rel="noreferrer" className="group block">
                  <img src={event.image_url} alt={`Poster for ${event.title || 'submission'}`} className="w-full border border-line" />
                </a>
                <div className="mt-2 flex flex-wrap items-center gap-4 text-xs text-muted">
                  <a
                    href={event.image_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 hover:text-teal-700 dark:hover:text-teal-400"
                  >
                    Open full size <ExternalLink className="size-3" />
                  </a>
                  <label className="inline-flex cursor-pointer items-center gap-1 hover:text-teal-700 dark:hover:text-teal-400">
                    {busy === 'poster' ? <Loader2 className="size-3 animate-spin" /> : <Upload className="size-3" />}
                    <span>{busy === 'poster' ? 'Uploading…' : 'Replace poster'}</span>
                    <input type="file" accept="image/*" onChange={uploadPoster} disabled={Boolean(busy)} className="sr-only" />
                  </label>
                </div>
              </div>
            ) : (
              <div className="flex flex-col items-center justify-center gap-3 border border-dashed border-line p-6 text-center">
                <p className="text-sm italic text-muted">No poster</p>
                <label className="inline-flex cursor-pointer items-center gap-1.5 border border-line px-3 py-1.5 text-xs uppercase tracking-wider text-ink transition-colors hover:border-teal-700 hover:text-teal-700 dark:text-bone dark:hover:border-teal-400 dark:hover:text-teal-400">
                  {busy === 'poster' ? <Loader2 className="size-3.5 animate-spin" /> : <Upload className="size-3.5" />}
                  <span>{busy === 'poster' ? 'Uploading…' : 'Upload poster'}</span>
                  <input type="file" accept="image/*" onChange={uploadPoster} disabled={Boolean(busy)} className="sr-only" />
                </label>
              </div>
            )}
            <dl className="space-y-2 text-sm">
              <div>
                <dt className={labelClass}>Submitter contact (private)</dt>
                <dd className="break-words">{sub.submitter_contact || <span className="italic text-muted">Not given</span>}</dd>
              </div>
              {sub.source_url && (
                <div>
                  <dt className={labelClass}>Source page</dt>
                  <dd className="break-all">
                    <a
                      href={sub.source_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-teal-700 hover:underline dark:text-teal-400"
                    >
                      {sub.source_url} <ExternalLink className="size-3 shrink-0" />
                    </a>
                  </dd>
                </div>
              )}
              {extractedBy && (
                <div>
                  <dt className={labelClass}>Read by</dt>
                  <dd className="text-muted">{extractedBy}</dd>
                </div>
              )}
            </dl>
          </div>

          <div className="space-y-5">
            <div>
              <label className={labelClass} htmlFor={`title-${event.id}`}>Title</label>
              <input id={`title-${event.id}`} value={draft.title} onChange={set('title')} className={`${inputClass} text-lg`} />
            </div>

            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
              <div>
                <label className={labelClass} htmlFor={`cat-${event.id}`}>Category</label>
                <select id={`cat-${event.id}`} value={draft.category} onChange={set('category')} className={`${inputClass} cursor-pointer`}>
                  <option value="">Not set</option>
                  {CATEGORIES.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <span className={labelClass}>Admission</span>
                <div className="flex items-center gap-4 py-2">
                  <label className="flex cursor-pointer items-center gap-2 text-sm">
                    <input type="checkbox" checked={draft.is_free} onChange={set('is_free')} className="size-4 accent-teal-600" />
                    Free
                  </label>
                  {!draft.is_free && (
                    <label className="flex items-center gap-1 text-sm">
                      <span className="text-muted">₹</span>
                      <input
                        type="number"
                        min="0"
                        value={draft.price}
                        onChange={set('price')}
                        aria-label="Price"
                        className="w-24 border-b border-line bg-transparent py-1 outline-none focus:border-teal-700 dark:focus:border-teal-400"
                      />
                    </label>
                  )}
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
              <div>
                <label className={labelClass} htmlFor={`date-${event.id}`}>Starts (Chennai time)</label>
                <input id={`date-${event.id}`} type="datetime-local" value={draft.date} onChange={set('date')} className={inputClass} />
              </div>
              <div>
                <label className={labelClass} htmlFor={`end-${event.id}`}>Ends (optional)</label>
                <input id={`end-${event.id}`} type="datetime-local" value={draft.end_date} onChange={set('end_date')} className={inputClass} />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
              <div>
                <label className={labelClass} htmlFor={`venue-${event.id}`}>Venue</label>
                <input id={`venue-${event.id}`} value={draft.venue} onChange={set('venue')} className={inputClass} />
              </div>
              <div>
                <label className={labelClass} htmlFor={`area-${event.id}`}>Area</label>
                <input id={`area-${event.id}`} value={draft.area} onChange={set('area')} className={inputClass} placeholder="e.g. Adyar" />
              </div>
            </div>

            {/* Location */}
            <div className="space-y-2">
              <p className="flex items-start gap-2 text-sm">
                <MapPin
                  className={`mt-0.5 size-4 shrink-0 ${
                    precision?.tone === 'bad' ? 'text-rose-600' : precision?.tone === 'warn' ? 'text-amber-600' : 'text-teal-600'
                  }`}
                />
                <span className="text-muted">
                  {hasPin ? precision?.text || 'Pinned' : 'No pin yet. Add a venue or area and save.'}
                  {(changes.venue !== undefined || changes.area !== undefined) && ' · The pin moves to match when you save.'}
                </span>
              </p>
              {hasPin && open && (
                <ChennaiMap
                  events={mapEvent}
                  selectedEventId={event.id}
                  theme={theme}
                  className="h-48 w-full border border-line"
                />
              )}
              <details className="text-sm">
                <summary className="cursor-pointer text-muted hover:text-teal-700 dark:hover:text-teal-400">Adjust pin by hand</summary>
                <div className="mt-2 grid grid-cols-2 gap-4">
                  <label className="text-xs text-muted">
                    Latitude
                    <input type="number" step="any" value={draft.lat} onChange={set('lat')} className={inputClass} />
                  </label>
                  <label className="text-xs text-muted">
                    Longitude
                    <input type="number" step="any" value={draft.lng} onChange={set('lng')} className={inputClass} />
                  </label>
                </div>
                <p className="mt-1 text-xs italic text-muted">
                  Tip: right-click the spot in Google Maps to copy its coordinates.
                </p>
              </details>
            </div>

            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
              <div>
                <label className={labelClass} htmlFor={`link-${event.id}`}>Booking link</label>
                <input id={`link-${event.id}`} type="url" value={draft.booking_link} onChange={set('booking_link')} className={inputClass} placeholder="https://" />
              </div>
              <div>
                <label className={labelClass} htmlFor={`website-${event.id}`}>Official website (Know more)</label>
                <input id={`website-${event.id}`} type="url" value={draft.website_url} onChange={set('website_url')} className={inputClass} placeholder="https://" />
              </div>
            </div>
            <div>
              <label className={labelClass} htmlFor={`prize-${event.id}`}>Prize pool (optional)</label>
              <input id={`prize-${event.id}`} value={draft.prize_pool} onChange={set('prize_pool')} className={inputClass} placeholder="e.g. ₹15,000" />
            </div>
            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
              <div>
                <label className={labelClass} htmlFor={`phone-${event.id}`}>Organiser phone</label>
                <input id={`phone-${event.id}`} type="tel" value={draft.contact_phone} onChange={set('contact_phone')} className={inputClass} placeholder="98765 43210" />
              </div>
              <div>
                <label className={labelClass} htmlFor={`ig-${event.id}`}>Organiser Instagram</label>
                <input id={`ig-${event.id}`} value={draft.instagram} onChange={set('instagram')} className={inputClass} placeholder="@handle" />
              </div>
            </div>
            <p className="-mt-3 text-xs italic text-muted">
              Shown publicly as the event's button: booking link first, then official website / Instagram post (Know more), then Instagram profile, then phone.
            </p>
            <div>
              <label className={labelClass} htmlFor={`desc-${event.id}`}>Short description</label>
              <textarea
                id={`desc-${event.id}`}
                rows={3}
                value={draft.description}
                onChange={set('description')}
                className="w-full border border-line bg-transparent p-2 font-serif text-sm outline-none focus:border-teal-700 dark:focus:border-teal-400"
              />
            </div>

            <details open={Boolean(draft.full_description)} className="border border-line p-3 text-sm">
              <summary className="cursor-pointer text-xs uppercase tracking-widest text-muted hover:text-ink dark:hover:text-bone">
                Full details (Read more, optional)
              </summary>
              <textarea
                id={`full-desc-${event.id}`}
                rows={4}
                value={draft.full_description}
                onChange={set('full_description')}
                placeholder="Extra rules, inclusions, highlights, or artist notes shown behind 'Read full details'..."
                className="mt-3 w-full border border-line bg-transparent p-2 font-serif text-sm outline-none focus:border-teal-700 dark:focus:border-teal-400"
              />
            </details>

            <details open={draft.schedule.length > 0} className="border border-line p-3 text-sm">
              <summary className="cursor-pointer text-xs uppercase tracking-widest text-muted hover:text-ink dark:hover:text-bone">
                Programme / Lineup ({draft.schedule.length} {draft.schedule.length === 1 ? 'session' : 'sessions'})
              </summary>
              <div className="mt-3 space-y-3">
                {draft.schedule.map((slot, idx) => {
                  const updateSlot = (field, val) =>
                    setDraft((d) => ({
                      ...d,
                      schedule: d.schedule.map((item, i) => (i === idx ? { ...item, [field]: val } : item)),
                    }));
                  const removeSlot = () =>
                    setDraft((d) => ({ ...d, schedule: d.schedule.filter((_, i) => i !== idx) }));
                  return (
                    <div key={idx} className="space-y-2 border border-line p-3">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[10px] uppercase tracking-widest text-muted">Session #{idx + 1}</span>
                        <button
                          type="button"
                          onClick={removeSlot}
                          aria-label={`Remove session ${idx + 1}`}
                          className="cursor-pointer text-muted hover:text-rose-600"
                        >
                          <X className="size-3.5" />
                        </button>
                      </div>
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                        <input
                          type="date"
                          value={slot.date}
                          onChange={(e) => updateSlot('date', e.target.value)}
                          aria-label="Session date"
                          className="border-b border-line bg-transparent py-1 text-xs outline-none focus:border-teal-700 dark:focus:border-teal-400"
                        />
                        <input
                          type="time"
                          value={slot.time}
                          onChange={(e) => updateSlot('time', e.target.value)}
                          aria-label="Session time"
                          className="border-b border-line bg-transparent py-1 text-xs outline-none focus:border-teal-700 dark:focus:border-teal-400"
                        />
                        <input
                          value={slot.role}
                          onChange={(e) => updateSlot('role', e.target.value)}
                          placeholder="Role (e.g. Vocal)"
                          className="border-b border-line bg-transparent py-1 text-xs outline-none focus:border-teal-700 dark:focus:border-teal-400"
                        />
                      </div>
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                        <input
                          value={slot.artist}
                          onChange={(e) => updateSlot('artist', e.target.value)}
                          placeholder="Artist or session name"
                          className="border-b border-line bg-transparent py-1 text-sm outline-none focus:border-teal-700 dark:focus:border-teal-400"
                        />
                        <input
                          value={slot.accompanists}
                          onChange={(e) => updateSlot('accompanists', e.target.value)}
                          placeholder="Accompanists (e.g. Violin, Mridangam)"
                          className="border-b border-line bg-transparent py-1 text-xs outline-none focus:border-teal-700 dark:focus:border-teal-400"
                        />
                      </div>
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_5rem_auto_1fr] sm:items-center">
                        <input
                          value={slot.stage}
                          onChange={(e) => updateSlot('stage', e.target.value)}
                          placeholder="Stage / Hall"
                          className="border-b border-line bg-transparent py-1 text-xs outline-none focus:border-teal-700 dark:focus:border-teal-400"
                        />
                        <input
                          type="number"
                          min="0"
                          disabled={slot.is_free}
                          value={slot.is_free ? '' : slot.price}
                          onChange={(e) => updateSlot('price', e.target.value)}
                          placeholder="₹ Price"
                          className="border-b border-line bg-transparent py-1 text-xs outline-none disabled:opacity-40 focus:border-teal-700 dark:focus:border-teal-400"
                        />
                        <label className="flex cursor-pointer items-center gap-1.5 text-xs text-muted">
                          <input
                            type="checkbox"
                            checked={slot.is_free}
                            onChange={(e) => updateSlot('is_free', e.target.checked)}
                            className="size-3.5 accent-teal-600"
                          />
                          Free
                        </label>
                        <input
                          type="url"
                          value={slot.booking_link}
                          onChange={(e) => updateSlot('booking_link', e.target.value)}
                          placeholder="Slot booking link (optional)"
                          className="border-b border-line bg-transparent py-1 text-xs outline-none focus:border-teal-700 dark:focus:border-teal-400"
                        />
                      </div>
                    </div>
                  );
                })}
                <button
                  type="button"
                  onClick={() =>
                    setDraft((d) => ({
                      ...d,
                      schedule: [
                        ...d.schedule,
                        {
                          date: (d.date || '').slice(0, 10),
                          time: '',
                          artist: '',
                          role: '',
                          accompanists: '',
                          stage: '',
                          price: '',
                          is_free: false,
                          booking_link: '',
                        },
                      ],
                    }))
                  }
                  className="inline-flex cursor-pointer items-center gap-1.5 border border-line px-3 py-1.5 text-xs uppercase tracking-wider text-muted transition-colors hover:border-ink/40 hover:text-ink dark:hover:border-bone/40 dark:hover:text-bone"
                >
                  <Plus className="size-3.5" /> Add artist / session
                </button>
              </div>
            </details>
            <label className="flex cursor-pointer items-center gap-2 text-sm">
              <input type="checkbox" checked={draft.is_featured} onChange={set('is_featured')} className="size-4 accent-teal-600" />
              Feature on the home page
            </label>

            {error && (
              <p role="alert" className="flex items-start gap-2 border border-rose-500/40 bg-rose-500/5 p-3 text-sm text-rose-700 dark:text-rose-300">
                <AlertCircle className="mt-0.5 size-4 shrink-0" />
                <span>{error}</span>
              </p>
            )}

            {/* Actions */}
            <div className="flex flex-wrap items-center gap-3 border-t border-line pt-5">
              {event.status !== 'published' && (
                <button
                  type="button"
                  onClick={() => setStatus('published')}
                  disabled={Boolean(busy)}
                  className="flex cursor-pointer items-center gap-2 bg-teal-700 px-5 py-2.5 font-display text-lg tracking-[0.12em] text-white transition-colors hover:bg-teal-600 disabled:opacity-50"
                >
                  {busy === 'published' ? <Loader2 className="size-4 animate-spin" /> : <CheckCircle2 className="size-4" />}
                  {dirty ? 'Save & publish' : 'Publish'}
                </button>
              )}
              <button
                type="button"
                onClick={save}
                disabled={!dirty || Boolean(busy)}
                className="flex cursor-pointer items-center gap-2 border border-line px-5 py-2.5 font-display text-lg tracking-[0.12em] transition-colors hover:border-ink/40 disabled:cursor-default disabled:opacity-40 dark:hover:border-bone/40"
              >
                {busy === 'save' && <Loader2 className="size-4 animate-spin" />}
                Save
              </button>
              <button
                type="button"
                onClick={rescrape}
                disabled={Boolean(busy)}
                title="Re-fetch the source page and re-read the poster to fill missing details"
                className="flex cursor-pointer items-center gap-2 border border-line px-3.5 py-2.5 text-sm text-muted transition-colors hover:border-ink/40 hover:text-ink disabled:opacity-50 dark:hover:border-bone/40 dark:hover:text-bone"
              >
                <RefreshCw className={`size-4 ${busy === 'rescrape' ? 'animate-spin' : ''}`} />
                {busy === 'rescrape' ? 'Re-scraping…' : 'Re-scrape'}
              </button>
              {event.status !== 'hidden' && (
                <button
                  type="button"
                  onClick={() => setStatus('hidden')}
                  disabled={Boolean(busy)}
                  className="flex cursor-pointer items-center gap-2 px-3 py-2.5 text-sm text-muted transition-colors hover:text-ink disabled:opacity-50 dark:hover:text-bone"
                >
                  {busy === 'hidden' ? <Loader2 className="size-4 animate-spin" /> : <EyeOff className="size-4" />}
                  Hide
                </button>
              )}
              <div className="ml-auto">
                {confirmDelete ? (
                  <span className="flex items-center gap-2 text-sm">
                    <span className="text-muted">Delete for good?</span>
                    <button
                      type="button"
                      onClick={remove}
                      disabled={Boolean(busy)}
                      className="cursor-pointer bg-rose-700 px-3 py-1.5 text-white hover:bg-rose-600 disabled:opacity-50"
                    >
                      {busy === 'delete' ? 'Deleting…' : 'Delete'}
                    </button>
                    <button type="button" onClick={() => setConfirmDelete(false)} className="cursor-pointer px-2 py-1.5 text-muted">
                      Cancel
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmDelete(true)}
                    className="flex cursor-pointer items-center gap-1.5 px-2 py-2.5 text-sm text-muted transition-colors hover:text-rose-600"
                  >
                    <Trash2 className="size-4" /> Delete
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </li>
  );
}

// --------------------------------------------------------------------------
// Page
// --------------------------------------------------------------------------
export default function AdminView({ theme }) {
  const [token, setToken] = useState(readToken);
  const [gateError, setGateError] = useState('');
  const [tab, setTab] = useState('review');
  const [events, setEvents] = useState([]);
  const [loading, setLoading] = useState(true);
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState('');
  const [openId, setOpenId] = useState(null);
  const [notice, setNotice] = useState('');
  const [timingFilter, setTimingFilter] = useState('all');
  const [endedOpen, setEndedOpen] = useState(false);
  const tabCacheRef = useRef({});

  // Keep the review desk out of search engines.
  useEffect(() => {
    const meta = document.createElement('meta');
    meta.name = 'robots';
    meta.content = 'noindex, nofollow';
    document.head.appendChild(meta);
    const previousTitle = document.title;
    document.title = 'Review desk | Gathr';
    return () => {
      meta.remove();
      document.title = previousTitle;
    };
  }, []);

  const lock = useCallback((message = '') => {
    saveToken('');
    tabCacheRef.current = {};
    setToken('');
    setGateError(message);
  }, []);

  useEffect(() => {
    if (!token || !EVENT_TABS.has(tab)) return undefined;
    let cancelled = false;
    adminRequest(token, `/api/admin/events?status=${tab}`)
      .then((list) => {
        if (cancelled) return;
        tabCacheRef.current[tab] = list;
        setEvents(list);
        setError('');
      })
      .catch((err) => {
        if (cancelled) return;
        if (err.status === 401) lock('That password no longer works. Sign in again.');
        else setError(err.status ? err.message : "Couldn't reach the server. It may be waking up, so try again in a minute.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token, tab, reloadKey, lock]);

  const reload = () => {
    if (EVENT_TABS.has(tab)) setLoading(true);
    setReloadKey((k) => k + 1);
  };

  const switchTab = (id) => {
    if (id === tab) return;
    if (EVENT_TABS.has(id)) {
      const cached = tabCacheRef.current[id];
      setEvents(cached || []);
      setLoading(!cached);
    } else {
      setLoading(false);
    }
    setOpenId(null);
    setTimingFilter('all');
    setEndedOpen(false);
    setTab(id);
  };

  const unlock = (value) => {
    saveToken(value);
    setLoading(true);
    setToken(value);
    setGateError('');
  };

  const handleChanged = (updated, customNotice) => {
    if (updated.status !== tab) {
      setEvents((list) => {
        const next = list.filter((e) => e.id !== updated.id);
        tabCacheRef.current[tab] = next;
        return next;
      });
      // Invalidate the destination tab's cache so it reflects the moved event immediately.
      delete tabCacheRef.current[updated.status];
      setOpenId(null);
      setNotice(
        customNotice ||
          (updated.status === 'published'
            ? `"${updated.title}" is live.`
            : updated.status === 'hidden'
              ? `"${updated.title || 'Untitled poster'}" hidden.`
              : `Moved to ${updated.status}.`),
      );
    } else {
      setEvents((list) => {
        const next = list.map((e) => (e.id === updated.id ? updated : e));
        tabCacheRef.current[tab] = next;
        return next;
      });
      setNotice(customNotice || 'Saved.');
    }
  };

  const handleRemoved = (id) => {
    setEvents((list) => {
      const next = list.filter((e) => e.id !== id);
      tabCacheRef.current[tab] = next;
      return next;
    });
    setOpenId(null);
    setNotice('Deleted.');
  };

  useEffect(() => {
    if (!notice) return undefined;
    const t = setTimeout(() => setNotice(''), 3500);
    return () => clearTimeout(t);
  }, [notice]);

  const timingCounts = useMemo(() => {
    const counts = { all: events.length, live: 0, upcoming: 0, ended: 0 };
    for (const ev of events) {
      const t = eventTiming(ev);
      if (t in counts) counts[t] += 1;
    }
    return counts;
  }, [events]);

  const { activeEvents, endedEvents } = useMemo(() => {
    const active = [];
    const ended = [];
    for (const ev of events) {
      if (eventTiming(ev) === 'ended') ended.push(ev);
      else active.push(ev);
    }
    return { activeEvents: active, endedEvents: ended };
  }, [events]);

  const filteredEvents = useMemo(() => {
    if (timingFilter === 'all') return events;
    return events.filter((ev) => eventTiming(ev) === timingFilter);
  }, [events, timingFilter]);

  if (!token) {
    return (
      <div className="px-6 pb-24">
        <PasswordGate onUnlock={unlock} initialError={gateError} />
      </div>
    );
  }

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="px-4 pb-24 pt-8 sm:px-6 lg:px-12">
      <div className="mx-auto max-w-5xl">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="flex items-center gap-3 text-[11px] uppercase tracking-[0.3em] text-muted">
              <span className="h-px w-8 bg-yellow-600 dark:bg-yellow-500" />
              Review desk
            </p>
            <h1 className="mt-3 font-display text-5xl uppercase tracking-[0.02em] sm:text-6xl">Submissions</h1>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={reload}
              disabled={loading}
              className="flex cursor-pointer items-center gap-2 border border-line px-3 py-2 text-sm transition-colors hover:border-ink/40 dark:hover:border-bone/40"
            >
              <RefreshCw className={`size-4 ${loading ? 'animate-spin' : ''}`} /> Refresh
            </button>
            <button
              type="button"
              onClick={() => lock('')}
              className="flex cursor-pointer items-center gap-2 border border-line px-3 py-2 text-sm transition-colors hover:border-ink/40 dark:hover:border-bone/40"
            >
              <LogOut className="size-4" /> Log out
            </button>
          </div>
        </div>

        <div role="tablist" className="mt-8 flex flex-wrap gap-6 border-b border-line">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={tab === t.id}
              onClick={() => switchTab(t.id)}
              className={`-mb-px cursor-pointer border-b-2 pb-3 text-sm uppercase tracking-widest transition-colors ${
                tab === t.id
                  ? 'border-teal-600 text-ink dark:border-teal-400 dark:text-bone'
                  : 'border-transparent text-muted hover:text-ink dark:hover:text-bone'
              }`}
            >
              {t.label}
              {tab === t.id && EVENT_TABS.has(t.id) && !loading && (
                <span className="ml-2 text-muted">{events.length}</span>
              )}
            </button>
          ))}
        </div>

        <div aria-live="polite" className="min-h-6 py-3 text-sm text-teal-700 dark:text-teal-400">
          {notice}
        </div>

        {tab === 'sources' ? (
          <SourcesPanel
            token={token}
            reloadKey={reloadKey}
            onNotice={setNotice}
            onAuthError={() => lock('That password no longer works. Sign in again.')}
            onJumpToRuns={() => switchTab('runs')}
          />
        ) : tab === 'runs' ? (
          <RunsPanel
            token={token}
            reloadKey={reloadKey}
            onAuthError={() => lock('That password no longer works. Sign in again.')}
          />
        ) : (
          <>
            {error && (
              <p role="alert" className="mb-4 flex items-start gap-2 border border-rose-500/40 bg-rose-500/5 p-3 text-sm text-rose-700 dark:text-rose-300">
                <AlertCircle className="mt-0.5 size-4 shrink-0" />
                <span>{error}</span>
              </p>
            )}

            {loading && events.length === 0 ? (
              <p className="flex items-center gap-2 py-12 text-muted">
                <Loader2 className="size-4 animate-spin" /> Loading…
              </p>
            ) : events.length === 0 && !error ? (
              <p className="py-12 text-center italic text-muted">
                {tab === 'review' ? 'Nothing waiting for review. All caught up.' : 'Nothing here.'}
              </p>
            ) : (
              <>
                <div className="mb-4 flex flex-wrap items-center gap-2 text-xs">
                  {TIMING_FILTERS.map((f) => (
                    <button
                      key={f.id}
                      type="button"
                      onClick={() => setTimingFilter(f.id)}
                      className={`cursor-pointer border px-3 py-1.5 uppercase tracking-wider transition-colors ${
                        timingFilter === f.id
                          ? 'border-ink bg-ink text-ivory dark:border-bone dark:bg-bone dark:text-ink'
                          : 'border-line text-muted hover:border-ink/40 dark:hover:border-bone/40'
                      }`}
                    >
                      {f.label}
                      <span className="ml-1.5 tabular-nums opacity-75">{timingCounts[f.id]}</span>
                    </button>
                  ))}
                </div>

                {timingFilter === 'all' ? (
                  <div className="space-y-6">
                    {activeEvents.length > 0 ? (
                      <ul className="space-y-3">
                        {activeEvents.map((ev) => (
                          <EventEditor
                            key={ev.id}
                            event={ev}
                            token={token}
                            theme={theme}
                            open={openId === ev.id}
                            onToggle={() => setOpenId((id) => (id === ev.id ? null : ev.id))}
                            onChanged={handleChanged}
                            onRemoved={handleRemoved}
                            onAuthError={() => lock('That password no longer works. Sign in again.')}
                          />
                        ))}
                      </ul>
                    ) : (
                      <p className="py-8 text-center italic text-muted">No upcoming or ongoing events in this tab.</p>
                    )}

                    {endedEvents.length > 0 && (
                      <div className="border border-line">
                        <button
                          type="button"
                          onClick={() => setEndedOpen((v) => !v)}
                          aria-expanded={endedOpen}
                          className="flex w-full cursor-pointer items-center justify-between gap-4 px-4 py-3 text-left text-xs uppercase tracking-[0.2em] text-muted transition-colors hover:bg-ink/[0.03] hover:text-ink dark:hover:bg-bone/[0.03] dark:hover:text-bone"
                        >
                          <span>
                            Ended events
                            <span className="ml-2 tabular-nums">({endedEvents.length})</span>
                          </span>
                          <ChevronDown
                            className={`size-4 transition-transform duration-200 ${endedOpen ? 'rotate-180' : ''}`}
                          />
                        </button>

                        {endedOpen && (
                          <ul className="space-y-3 border-t border-line p-3 sm:p-4">
                            {endedEvents.map((ev) => (
                              <EventEditor
                                key={ev.id}
                                event={ev}
                                token={token}
                                theme={theme}
                                open={openId === ev.id}
                                onToggle={() => setOpenId((id) => (id === ev.id ? null : ev.id))}
                                onChanged={handleChanged}
                                onRemoved={handleRemoved}
                                onAuthError={() => lock('That password no longer works. Sign in again.')}
                              />
                            ))}
                          </ul>
                        )}
                      </div>
                    )}
                  </div>
                ) : filteredEvents.length === 0 ? (
                  <p className="py-12 text-center italic text-muted">
                    No {timingFilter === 'live' ? 'happening now' : timingFilter} events in this tab.
                  </p>
                ) : (
                  <ul className="space-y-3">
                    {filteredEvents.map((ev) => (
                      <EventEditor
                        key={ev.id}
                        event={ev}
                        token={token}
                        theme={theme}
                        open={openId === ev.id}
                        onToggle={() => setOpenId((id) => (id === ev.id ? null : ev.id))}
                        onChanged={handleChanged}
                        onRemoved={handleRemoved}
                        onAuthError={() => lock('That password no longer works. Sign in again.')}
                      />
                    ))}
                  </ul>
                )}
              </>
            )}
          </>
        )}
      </div>
    </motion.div>
  );
}
