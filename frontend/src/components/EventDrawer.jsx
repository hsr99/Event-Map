import { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { AnimatePresence, motion } from 'framer-motion';
import { ArrowUpRight, Bookmark, ChevronDown, ExternalLink, Maximize2, Phone, Search, X, ZoomIn, ZoomOut } from 'lucide-react';
import EventImage from './EventImage';
import { useUser } from '../data/userContext';
import { formatLongDate, formatPrice, formatTimeRange } from '../lib/format';

const EASE = [0.32, 0.72, 0, 1];

const CATEGORY_NAMES = {
  concerts: 'Concerts & Gigs',
  'tech-events': 'Tech Events',
  'social-gatherings': 'Social Gatherings',
  'college-culturals': 'College Culturals',
  movies: 'Movies & Screenings',
};

const INSTAGRAM_HANDLE = /^[A-Za-z0-9._]{1,30}$/;
const INSTAGRAM_POST = /^https?:\/\/(www\.)?instagram\.com\/(p|reel|reels|tv)\//i;
const PHONE = /^\+\d{8,15}$/;

// The primary way to book or learn about this event: booking link first, then official
// website / Instagram post ("Know more"), then organiser Instagram profile, then phone.
const contactAction = (event) => {
  const handle = (event.instagram || '').replace(/^@/, '');
  const validHandle = INSTAGRAM_HANDLE.test(handle) ? handle : null;

  const link = safeLink(event.booking_link);
  if (link) {
    if (INSTAGRAM_POST.test(link)) {
      return {
        href: link,
        label: 'Know more',
        external: true,
        ...(validHandle ? { note: `@${validHandle}` } : {}),
      };
    }
    return { href: link, label: event.isFree ? 'Register' : 'Book Tickets', external: true };
  }

  const website = safeLink(event.website_url);
  if (website) {
    return {
      href: website,
      label: 'Know more',
      external: true,
      ...(INSTAGRAM_POST.test(website) && validHandle ? { note: `@${validHandle}` } : {}),
    };
  }

  if (validHandle) {
    return { href: `https://www.instagram.com/${validHandle}/`, label: 'Instagram', external: true, note: `@${validHandle}` };
  }
  if (PHONE.test(event.contact_phone || '')) {
    return { href: `tel:${event.contact_phone}`, label: 'Call', phone: true, note: event.contact_phone };
  }
  return null;
};

// Only http(s) links; anything else from a submission is ignored.
const safeLink = (url) => {
  try {
    const u = new URL(url);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : null;
  } catch {
    return null;
  }
};

const sameUrl = (a, b) =>
  Boolean(a && b) && a.trim().replace(/\/+$/, '').toLowerCase() === b.trim().replace(/\/+$/, '').toLowerCase();

const formatSlotTime = (raw) => {
  if (!raw) return '';
  const m = /^(\d{1,2}):(\d{2})$/.exec(String(raw).trim());
  if (!m) return String(raw);
  const h = parseInt(m[1], 10);
  const suffix = h >= 12 ? 'pm' : 'am';
  const h12 = h % 12 || 12;
  return `${h12}:${m[2]} ${suffix}`;
};

const formatDayTab = (ymd) => {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(ymd || '')) return ymd || 'Schedule';
  const d = new Date(`${ymd}T12:00:00+05:30`);
  if (Number.isNaN(d.getTime())) return ymd;
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  }).format(d);
};

const todayChennaiYmd = () =>
  new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date());

export default function EventDrawer({ event, onClose }) {
  const { isSaved, toggleSaved } = useUser();
  const saved = isSaved(event.id);
  const [lightboxOpen, setLightboxOpen] = useState(false);
  const [zoomed, setZoomed] = useState(false);
  const [showMore, setShowMore] = useState(false);
  const [artistQuery, setArtistQuery] = useState('');
  const [todayYmd] = useState(todayChennaiYmd);

  const schedule = useMemo(
    () => (Array.isArray(event.schedule) ? event.schedule.filter((s) => s && (s.artist || s.title)) : []),
    [event.schedule],
  );

  const scheduleDays = useMemo(() => {
    const fallbackDay = (event.date || '').slice(0, 10) || 'Schedule';
    const map = new Map();
    for (const slot of schedule) {
      const key = slot.date || fallbackDay;
      if (!map.has(key)) map.set(key, []);
      map.get(key).push(slot);
    }
    return Array.from(map.entries()).sort(([a], [b]) => a.localeCompare(b));
  }, [schedule, event.date]);

  const defaultDay = useMemo(() => {
    if (scheduleDays.length === 0) return '';
    const upcoming = scheduleDays.find(([d]) => d >= todayYmd);
    return upcoming ? upcoming[0] : scheduleDays[0][0];
  }, [scheduleDays, todayYmd]);

  const [selectedDay, setSelectedDay] = useState('');
  const activeDay = scheduleDays.some(([d]) => d === selectedDay) ? selectedDay : defaultDay;

  const filteredSchedule = useMemo(() => {
    const q = artistQuery.trim().toLowerCase();
    if (!q) {
      const found = scheduleDays.find(([d]) => d === activeDay);
      return found ? found[1] : [];
    }
    return schedule.filter((s) =>
      [s.artist, s.title, s.role, s.accompanists, s.stage, s.notes]
        .filter(Boolean)
        .some((v) => String(v).toLowerCase().includes(q)),
    );
  }, [artistQuery, schedule, scheduleDays, activeDay]);

  const fullParagraphs = useMemo(() => {
    const raw = (event.full_description || '').trim();
    if (!raw) return [];
    return raw.split(/\n+/).map((p) => p.trim()).filter(Boolean);
  }, [event.full_description]);

  const action = contactAction(event);
  const rawWebsite = safeLink(event.website_url);
  const knowMoreUrl = rawWebsite && !sameUrl(rawWebsite, action?.href) ? rawWebsite : null;
  const priceTone = event.isFree ? 'text-teal-700 dark:text-teal-400' : 'text-yellow-700 dark:text-yellow-500';

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key !== 'Escape') return;
      if (lightboxOpen) {
        setLightboxOpen(false);
        setZoomed(false);
      } else {
        onClose();
      }
    };
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [onClose, lightboxOpen]);

  const details = [
    ['Venue', event.venue],
    ['Neighbourhood', event.area],
    ['Date', formatLongDate(event.date)],
    ['Timings', formatTimeRange(event.date, event.end_date)],
    ['Admission', event.isFree ? 'Free entry' : event.price > 0 ? `${formatPrice(event)} per guest` : 'Check price'],
    ...(event.prize_pool ? [['Prize Pool', event.prize_pool]] : []),
  ];

  const closeLightbox = () => {
    setLightboxOpen(false);
    setZoomed(false);
  };

  return (
    <>
      <motion.div
        aria-hidden
        onClick={onClose}
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        transition={{ duration: 0.35 }}
        className="fixed inset-0 z-40 bg-ink/60 backdrop-blur-[2px]"
      />

      <motion.aside
        role="dialog"
        aria-modal="true"
        aria-labelledby="event-drawer-title"
        initial={{ x: '100%' }}
        animate={{ x: 0 }}
        exit={{ x: '100%' }}
        transition={{ duration: 0.55, ease: EASE }}
        className="fixed inset-y-0 right-0 z-50 flex w-full max-w-xl flex-col border-l border-line bg-ivory text-ink transition-colors duration-200 dark:bg-ink dark:text-bone"
      >
        <div className="flex items-center justify-between border-b border-line px-6 py-4 sm:px-10">
          <p className="text-[11px] uppercase tracking-[0.3em] text-muted">Event details</p>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => toggleSaved(event.id)}
              aria-pressed={saved}
              aria-label={saved ? 'Remove from saved events' : 'Save event to profile'}
              title={saved ? 'Saved in your profile' : 'Save to profile'}
              className={`cursor-pointer inline-flex h-9 items-center gap-2 border px-3 text-[11px] uppercase tracking-[0.2em] transition-colors focus-visible:outline-1 focus-visible:outline-offset-2 focus-visible:outline-teal-600 ${
                saved
                  ? 'border-yellow-600/60 bg-yellow-600/10 text-yellow-700 dark:border-yellow-500/60 dark:bg-yellow-500/10 dark:text-yellow-400'
                  : 'border-line text-muted hover:border-ink/40 hover:text-ink dark:hover:border-bone/40 dark:hover:text-bone'
              }`}
            >
              <Bookmark className={`size-3.5 ${saved ? 'fill-current' : ''}`} strokeWidth={1.5} />
              <span>{saved ? 'Saved' : 'Save'}</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              autoFocus
              aria-label="Close details"
              className="cursor-pointer grid size-9 place-items-center border border-line transition-colors hover:border-ink/40 focus-visible:outline-1 focus-visible:outline-offset-2 focus-visible:outline-teal-600 dark:hover:border-bone/40"
            >
              <X className="size-4" strokeWidth={1.25} />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto">
          {event.image_url ? (
            <button
              type="button"
              onClick={() => setLightboxOpen(true)}
              aria-label={`View full poster for ${event.title}`}
              className="group relative block w-full cursor-zoom-in overflow-hidden text-left focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-teal-500"
            >
              <EventImage
                event={event}
                className="aspect-[16/10]"
                imgClassName="transition-transform duration-500 ease-out group-hover:scale-[1.03]"
              />
              <span className="pointer-events-none absolute inset-0 bg-gradient-to-t from-ink/45 via-transparent to-transparent opacity-60 transition-opacity duration-300 group-hover:opacity-90" />
              <span className="pointer-events-none absolute bottom-3 right-3 inline-flex items-center gap-1.5 border border-bone/25 bg-ink/80 px-3 py-1.5 text-[11px] uppercase tracking-[0.18em] text-bone backdrop-blur-md transition-transform duration-300 group-hover:scale-[1.03]">
                <Maximize2 className="size-3 text-yellow-400" strokeWidth={1.75} />
                View full poster
              </span>
            </button>
          ) : (
            <EventImage event={event} className="aspect-[16/10]" />
          )}

          <motion.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.2, duration: 0.5, ease: EASE }}
            className="px-6 pb-10 pt-8 sm:px-10"
          >
            <p className="flex items-center gap-2 text-[11px] uppercase tracking-[0.22em] text-muted">
              <span className="text-teal-700 dark:text-teal-400">{CATEGORY_NAMES[event.category] || event.category}</span>
              <span aria-hidden className="opacity-45">·</span>
              <span>{event.area}</span>
            </p>
            <h2
              id="event-drawer-title"
              className="mt-4 font-display text-4xl leading-[0.9] tracking-[0.02em] sm:text-6xl"
            >
              {event.title}
            </h2>
            <p className="mt-6 text-lg leading-relaxed text-ink/75 dark:text-bone/75">{event.description}</p>

            {fullParagraphs.length > 0 && (
              <div className="mt-4">
                <button
                  type="button"
                  onClick={() => setShowMore((v) => !v)}
                  aria-expanded={showMore}
                  className="cursor-pointer inline-flex items-center gap-1.5 text-xs uppercase tracking-[0.2em] text-teal-700 transition-colors hover:text-ink dark:text-teal-400 dark:hover:text-bone"
                >
                  <span>{showMore ? 'Show less' : 'Read full details'}</span>
                  <ChevronDown
                    className={`size-3.5 transition-transform duration-200 ${showMore ? 'rotate-180' : ''}`}
                    strokeWidth={1.75}
                  />
                </button>
                {showMore && (
                  <div className="mt-3 space-y-2.5 border-l-2 border-line pl-4 text-sm leading-relaxed text-ink/80 dark:text-bone/80">
                    {fullParagraphs.map((para, idx) =>
                      /^[-*]\s+/.test(para) ? (
                        <p key={idx} className="flex gap-2">
                          <span aria-hidden className="text-teal-700 dark:text-teal-400">·</span>
                          <span>{para.replace(/^[-*]\s+/, '')}</span>
                        </p>
                      ) : (
                        <p key={idx}>{para}</p>
                      ),
                    )}
                  </div>
                )}
              </div>
            )}

            <dl className="mt-8 border-t border-line sm:mt-10">
              {details.map(([term, value]) => (
                <div key={term} className="grid grid-cols-[6.5rem_1fr] gap-4 sm:grid-cols-[8.5rem_1fr] border-b border-line py-4 text-sm">
                  <dt className="italic text-muted">{term}</dt>
                  <dd className={term === 'Prize Pool' ? 'font-medium text-yellow-700 dark:text-yellow-400' : undefined}>
                    {value}
                  </dd>
                </div>
              ))}
            </dl>

            {schedule.length > 0 && (
              <section aria-label="Programme and lineup" className="mt-8 sm:mt-10">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h3 className="text-[11px] uppercase tracking-[0.26em] text-muted">
                    Programme · {schedule.length} {schedule.length === 1 ? 'session' : 'sessions'}
                  </h3>
                  {scheduleDays.length > 1 && (
                    <span className="text-xs italic text-muted">
                      {scheduleDays.length} days
                    </span>
                  )}
                </div>

                {schedule.length >= 6 && (
                  <div className="relative mt-3">
                    <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted" />
                    <input
                      type="search"
                      value={artistQuery}
                      onChange={(e) => setArtistQuery(e.target.value)}
                      placeholder="Filter by artist, instrument or hall..."
                      aria-label="Filter programme by artist"
                      className="w-full border border-line bg-transparent py-2 pl-8 pr-3 text-sm outline-none transition-colors focus:border-teal-700 dark:focus:border-teal-400"
                    />
                  </div>
                )}

                {scheduleDays.length > 1 && !artistQuery.trim() && (
                  <div className="mt-3 flex gap-1.5 overflow-x-auto pb-1">
                    {scheduleDays.map(([day, slots]) => (
                      <button
                        key={day}
                        type="button"
                        onClick={() => setSelectedDay(day)}
                        className={`shrink-0 cursor-pointer border px-2.5 py-1.5 text-[11px] uppercase tracking-[0.14em] transition-colors ${
                          activeDay === day
                            ? 'border-ink bg-ink text-ivory dark:border-bone dark:bg-bone dark:text-ink'
                            : 'border-line text-muted hover:border-ink/40 hover:text-ink dark:hover:border-bone/40 dark:hover:text-bone'
                        }`}
                      >
                        {formatDayTab(day)}
                        <span className="ml-1.5 opacity-70">{slots.length}</span>
                      </button>
                    ))}
                  </div>
                )}

                {filteredSchedule.length === 0 ? (
                  <p className="mt-4 py-4 text-sm italic text-muted">No matching artists in this programme.</p>
                ) : (
                  <ul className="mt-3 border-t border-line">
                    {filteredSchedule.map((slot, idx) => {
                      const slotLink = safeLink(slot.booking_link);
                      const hasSlotPrice = slot.is_free !== undefined || slot.price !== undefined;
                      const slotFree = Boolean(slot.is_free) || (slot.price === 0 && slot.is_free !== false);
                      return (
                        <li
                          key={`${slot.date || ''}-${slot.time || ''}-${slot.artist || ''}-${idx}`}
                          className="grid grid-cols-[4.5rem_1fr_auto] items-start gap-3 border-b border-line py-3 text-sm"
                        >
                          <div className="pt-0.5 text-xs tabular-nums text-muted">
                            {artistQuery.trim() && slot.date && (
                              <span className="block text-[10px] uppercase tracking-wider">{formatDayTab(slot.date)}</span>
                            )}
                            <span>{formatSlotTime(slot.time) || 'TBA'}</span>
                          </div>
                          <div className="min-w-0">
                            <p className="flex flex-wrap items-center gap-2 font-medium leading-snug">
                              <span>{slot.artist || slot.title}</span>
                              {slot.role && (
                                <span className="border border-line px-1.5 py-0.5 text-[10px] font-normal uppercase tracking-wider text-muted">
                                  {slot.role}
                                </span>
                              )}
                            </p>
                            {(slot.accompanists || slot.stage) && (
                              <p className="mt-0.5 text-xs italic text-muted">
                                {[slot.accompanists, slot.stage].filter(Boolean).join(' · ')}
                              </p>
                            )}
                            {slot.notes && <p className="mt-0.5 text-xs text-muted">{slot.notes}</p>}
                          </div>
                          <div className="flex flex-col items-end gap-1 text-xs">
                            {hasSlotPrice && (
                              <span
                                className={
                                  slotFree
                                    ? 'text-teal-700 dark:text-teal-400'
                                    : 'text-yellow-700 dark:text-yellow-500'
                                }
                              >
                                {slotFree ? 'Free' : slot.price > 0 ? `₹${slot.price.toLocaleString('en-IN')}` : 'Paid'}
                              </span>
                            )}
                            {slotLink && (
                              <a
                                href={slotLink}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex items-center gap-0.5 text-[11px] uppercase tracking-wider text-teal-700 hover:underline dark:text-teal-400"
                              >
                                Book <ArrowUpRight className="size-3" />
                              </a>
                            )}
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </section>
            )}
          </motion.div>
        </div>

        <div className="flex items-center justify-between gap-4 border-t border-line px-6 pt-5 pb-[calc(1.25rem+env(safe-area-inset-bottom))] sm:gap-6 sm:px-10">
          <div>
            <p className="text-xs italic text-muted">{!event.isFree && event.price > 0 ? 'Per guest' : 'Admission'}</p>
            <p className={`mt-1 font-display text-4xl leading-none ${priceTone}`}>{formatPrice(event)}</p>
          </div>
          {(action || knowMoreUrl) && (
            <div className="flex shrink-0 flex-col items-end gap-1.5">
              <div className="flex flex-wrap items-center justify-end gap-2">
                {knowMoreUrl && (
                  <a
                    href={knowMoreUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="cursor-pointer group inline-flex items-center gap-2 border border-line px-4 pb-3 pt-3.5 font-display text-base sm:px-5 sm:pb-3.5 sm:pt-4 sm:text-lg tracking-[0.14em] text-ink transition-colors duration-300 hover:border-ink/50 hover:text-teal-700 focus-visible:outline-1 focus-visible:outline-offset-4 focus-visible:outline-teal-600 dark:text-bone dark:hover:border-bone/50 dark:hover:text-teal-400"
                  >
                    Know more
                    <ArrowUpRight
                      className="-mt-0.5 size-4 transition-transform duration-300 group-hover:-translate-y-0.5 group-hover:translate-x-0.5"
                      strokeWidth={1.5}
                    />
                  </a>
                )}
                {action && (
                  <a
                    href={action.href}
                    {...(action.external ? { target: '_blank', rel: 'noopener noreferrer' } : {})}
                    className="cursor-pointer group inline-flex items-center gap-3 bg-ink px-5 pb-3 pt-3.5 font-display text-lg sm:gap-4 sm:px-7 sm:pb-3.5 sm:pt-4 sm:text-xl tracking-[0.14em] text-ivory transition-colors duration-300 hover:bg-teal-700 focus-visible:outline-1 focus-visible:outline-offset-4 focus-visible:outline-teal-600 dark:bg-bone dark:text-ink dark:hover:bg-teal-400"
                  >
                    {action.label}
                    {action.phone ? (
                      <Phone className="-mt-1 size-4" strokeWidth={1.5} />
                    ) : (
                      <ArrowUpRight
                        className="-mt-1 size-4 transition-transform duration-300 group-hover:-translate-y-0.5 group-hover:translate-x-0.5"
                        strokeWidth={1.5}
                      />
                    )}
                  </a>
                )}
              </div>
              {action?.note && <span className="text-xs text-muted">{action.note}</span>}
            </div>
          )}
        </div>
      </motion.aside>

      {/* Full-poster Lightbox */}
      {createPortal(
        <AnimatePresence>
          {lightboxOpen && event.image_url && (
            <motion.div
              role="dialog"
              aria-modal="true"
              aria-label={`Full poster for ${event.title}`}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.22 }}
              onClick={closeLightbox}
              className="fixed inset-0 z-[70] flex flex-col justify-between bg-ink/92 p-4 backdrop-blur-xl sm:p-6"
            >
              {/* Lightbox Top Bar */}
              <div
                onClick={(e) => e.stopPropagation()}
                className="mx-auto flex w-full max-w-5xl items-center justify-between gap-4 text-bone"
              >
                <div className="min-w-0">
                  <p className="truncate font-display text-2xl leading-none tracking-[0.04em] sm:text-3xl">
                    {event.title}
                  </p>
                  <p className="mt-1 truncate text-xs italic text-bone/65">
                    {formatLongDate(event.date)} · {event.venue}
                  </p>
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setZoomed((z) => !z)}
                    aria-label={zoomed ? 'Zoom out' : 'Zoom in'}
                    className="cursor-pointer grid size-9 place-items-center border border-bone/20 text-bone/80 transition-colors hover:border-bone/50 hover:text-bone"
                  >
                    {zoomed ? <ZoomOut className="size-4" strokeWidth={1.5} /> : <ZoomIn className="size-4" strokeWidth={1.5} />}
                  </button>
                  <a
                    href={event.image_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label="Open original poster in new tab"
                    title="Open original"
                    className="grid size-9 place-items-center border border-bone/20 text-bone/80 transition-colors hover:border-bone/50 hover:text-bone"
                  >
                    <ExternalLink className="size-4" strokeWidth={1.5} />
                  </a>
                  <button
                    type="button"
                    onClick={closeLightbox}
                    aria-label="Close full poster"
                    className="cursor-pointer grid size-9 place-items-center border border-bone/20 text-bone/80 transition-colors hover:border-bone/50 hover:text-bone"
                  >
                    <X className="size-4" strokeWidth={1.5} />
                  </button>
                </div>
              </div>

              {/* Poster Image Stage */}
              <div className="my-4 flex flex-1 items-center justify-center overflow-auto">
                <motion.img
                  src={event.image_url}
                  alt={event.title}
                  initial={{ scale: 0.94, opacity: 0 }}
                  animate={{ scale: zoomed ? 1.65 : 1, opacity: 1 }}
                  exit={{ scale: 0.96, opacity: 0 }}
                  transition={{ duration: 0.28, ease: EASE }}
                  onClick={(e) => {
                    e.stopPropagation();
                    setZoomed((z) => !z);
                  }}
                  className={`max-h-[78vh] max-w-[92vw] border border-bone/15 object-contain shadow-2xl transition-[cursor] ${
                    zoomed ? 'cursor-zoom-out' : 'cursor-zoom-in'
                  }`}
                />
              </div>

              {/* Subtle Hint */}
              <p className="text-center text-[11px] uppercase tracking-[0.26em] text-bone/50">
                Click poster to {zoomed ? 'reset zoom' : 'zoom in'} · Press Esc to close
              </p>
            </motion.div>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </>
  );
}
