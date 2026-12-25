import { useState } from 'react';

const CATEGORY_LABELS = {
  concerts: 'Concerts & Gigs',
  'tech-events': 'Tech Events',
  'social-gatherings': 'Social Gatherings',
  'college-culturals': 'College Culturals',
  movies: 'Movies',
};

export default function EventImage({ event, className = '', imgClassName = '' }) {
  const [failedUrl, setFailedUrl] = useState(null);
  const showImage = Boolean(event.image_url) && failedUrl !== event.image_url;
  const sessionCount = Array.isArray(event.schedule) ? event.schedule.length : 0;

  if (!showImage) {
    return (
      <div
        className={`relative flex flex-col justify-between overflow-hidden bg-gradient-to-br from-teal-950/10 via-ivory to-yellow-700/10 p-4 dark:from-teal-950/45 dark:via-ink dark:to-yellow-900/20 sm:p-5 ${className}`}
      >
        <div
          aria-hidden
          className="pointer-events-none absolute inset-0 opacity-[0.06] dark:opacity-[0.09]"
          style={{
            backgroundImage:
              'repeating-linear-gradient(135deg, currentColor 0, currentColor 1px, transparent 1px, transparent 14px)',
          }}
        />
        <div className="relative flex items-center justify-between gap-2 text-[10px] uppercase tracking-[0.22em] text-muted">
          <span className="truncate text-teal-800 dark:text-teal-400">
            {CATEGORY_LABELS[event.category] || event.category || 'Chennai'}
          </span>
          {sessionCount > 1 && (
            <span className="shrink-0 border border-line px-1.5 py-0.5 text-[9px] text-ink/75 dark:text-bone/75">
              {sessionCount} sessions
            </span>
          )}
        </div>

        <p className="relative my-auto line-clamp-3 font-display text-xl leading-[0.95] tracking-[0.02em] text-ink/85 sm:text-3xl dark:text-bone/90">
          {event.title}
        </p>

        <p className="relative truncate border-t border-line/70 pt-2 text-[11px] italic text-muted">
          {[event.venue?.split(',')[0], event.area].filter(Boolean).join(' · ')}
        </p>
      </div>
    );
  }

  return (
    <div className={`relative overflow-hidden bg-ink/[0.04] dark:bg-bone/[0.04] ${className}`}>
      <img
        src={event.image_url}
        alt={event.title}
        loading="lazy"
        onError={() => setFailedUrl(event.image_url)}
        className={`relative size-full object-cover ${imgClassName}`}
      />
    </div>
  );
}
