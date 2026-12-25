import { motion } from 'framer-motion';
import EventImage from './EventImage';
import { formatDate, formatPrice, formatTime } from '../lib/format';

const IST_OFFSET_MS = 330 * 60 * 1000;
const DAY_MS = 24 * 60 * 60 * 1000;

const whenBadge = (event) => {
  const start = new Date(event.date).getTime();
  if (Number.isNaN(start)) return null;
  const now = Date.now();
  const shifted = new Date(now + IST_OFFSET_MS);
  const midnight = Date.UTC(shifted.getUTCFullYear(), shifted.getUTCMonth(), shifted.getUTCDate()) - IST_OFFSET_MS;
  const rawEnd = event.end_date || event.endDate;
  const end = rawEnd ? new Date(rawEnd).getTime() : start;
  const effectiveEnd = Number.isNaN(end) ? start : end;

  if (start < midnight + DAY_MS && effectiveEnd >= midnight) {
    return { label: 'Today', tone: 'text-teal-700 dark:text-teal-400' };
  }
  if (start < midnight + 2 * DAY_MS && effectiveEnd >= midnight + DAY_MS) {
    return { label: 'Tomorrow', tone: 'text-ink/80 dark:text-bone/80' };
  }
  if (start < midnight + 7 * DAY_MS && effectiveEnd >= midnight) {
    return { label: 'This week', tone: 'text-muted' };
  }
  return null;
};

export default function EventCard({ event, onSelect, ref }) {
  const when = whenBadge(event);
  const sessionCount = Array.isArray(event.schedule) ? event.schedule.length : 0;

  return (
    <motion.article
      ref={ref}
      layout
      initial={{ opacity: 0, scale: 0.96 }}
      animate={{ opacity: 1, scale: 1 }}
      exit={{ opacity: 0, scale: 0.94, transition: { duration: 0.2 } }}
      transition={{ type: 'spring', stiffness: 320, damping: 32 }}
      className={`group relative flex flex-col border transition-colors duration-500 has-[:focus-visible]:border-teal-600 dark:has-[:focus-visible]:border-teal-400 ${
        event.is_featured
          ? 'border-yellow-600/45 hover:border-yellow-600/80 dark:border-yellow-500/40 dark:hover:border-yellow-500/80'
          : 'border-line hover:border-ink/30 dark:hover:border-bone/30'
      }`}
    >
      <div className="relative">
        <EventImage
          event={event}
          className="aspect-[3/4] sm:aspect-[4/3]"
          imgClassName="saturate-[0.85] transition-[scale,filter] duration-[1200ms] ease-[cubic-bezier(0.22,1,0.36,1)] group-hover:scale-105 group-hover:saturate-100"
        />
        {event.is_featured && (
          <span className="pointer-events-none absolute left-2 top-2 border border-yellow-500/50 bg-ink/80 px-1.5 py-0.5 text-[9px] uppercase tracking-[0.2em] text-yellow-400 backdrop-blur-sm">
            Featured
          </span>
        )}
      </div>

      <div className="flex flex-1 flex-col p-2 sm:p-6">
        <p className="hidden items-center gap-2 text-[11px] uppercase tracking-[0.22em] text-muted sm:flex">
          <span className="text-teal-700 dark:text-teal-400">{event.category}</span>
          <span aria-hidden className="opacity-45">·</span>
          <span className="truncate">{event.area}</span>
          {when && (
            <span className={`ml-auto shrink-0 text-[10px] tracking-[0.18em] ${when.tone}`}>
              {when.label}
            </span>
          )}
        </p>

        <h3 className="font-display text-[0.95rem] leading-[1.05] tracking-[0.02em] sm:mt-3 sm:text-[2rem] sm:leading-[0.95]">
          {/* The ::before overlay stretches the click target across the whole card while keeping one real button */}
          <button
            type="button"
            onClick={() => onSelect(event)}
            className="line-clamp-2 cursor-pointer text-left outline-none before:absolute before:inset-0 sm:line-clamp-none"
          >
            {event.title}
          </button>
        </h3>

        {/* Phones: just the date under the title; tap for the rest */}
        <time dateTime={event.date} className="mt-1 text-[10px] italic text-muted sm:hidden">
          {when ? `${when.label} · ` : ''}{formatDate(event.date)}{sessionCount > 1 ? ` · ${sessionCount} sessions` : ''}
        </time>

        <div className="mt-auto hidden pt-6 sm:block">
          <div className="flex items-baseline justify-between gap-4 border-t border-line pt-4 text-sm">
            <time dateTime={event.date} className="italic text-muted">
              {formatDate(event.date)} · {formatTime(event.date)}{sessionCount > 1 ? ` · ${sessionCount} sessions` : ''}
            </time>
            <span className={event.isFree ? 'text-teal-700 dark:text-teal-400' : 'text-yellow-700 dark:text-yellow-500'}>
              {formatPrice(event)}
            </span>
          </div>
        </div>
      </div>
    </motion.article>
  );
}
