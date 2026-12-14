import { useEffect, useMemo } from 'react';
import { motion } from 'framer-motion';
import { Compass, Film, LayoutGrid, Music, Sparkles, Terminal, X } from 'lucide-react';
import { useEvents } from '../data/eventsContext';

const CATEGORIES = [
  {
    id: 'concerts',
    title: 'Concerts & Gigs',
    subtitle: 'Live music, indie gigs, hip-hop & electronic nights',
    colSpan: 'md:col-span-7',
    icon: Music,
    dot: 'bg-yellow-500',
    accentText: 'group-hover:text-yellow-700 dark:group-hover:text-yellow-400',
    accentBorder: 'hover:border-yellow-600/60 dark:hover:border-yellow-500/60',
    glow: 'from-yellow-500/15 via-yellow-500/[0.03] to-transparent dark:from-yellow-500/20',
  },
  {
    id: 'tech-events',
    title: 'Tech Events',
    subtitle: 'Hackathons, builder meetups & developer summits',
    colSpan: 'md:col-span-5',
    icon: Terminal,
    dot: 'bg-teal-500',
    accentText: 'group-hover:text-teal-700 dark:group-hover:text-teal-400',
    accentBorder: 'hover:border-teal-600/60 dark:hover:border-teal-400/60',
    glow: 'from-teal-500/15 via-teal-500/[0.03] to-transparent dark:from-teal-400/20',
  },
  {
    id: 'college-culturals',
    title: 'College Culturals',
    subtitle: 'Inter-college fests, techfests & campus showcases',
    colSpan: 'md:col-span-4',
    icon: Sparkles,
    dot: 'bg-rose-500',
    accentText: 'group-hover:text-rose-700 dark:group-hover:text-rose-400',
    accentBorder: 'hover:border-rose-600/60 dark:hover:border-rose-400/60',
    glow: 'from-rose-500/15 via-rose-500/[0.03] to-transparent dark:from-rose-500/20',
  },
  {
    id: 'movies',
    title: 'Movies & Screenings',
    subtitle: 'Indie screenings, film club nights & retrospectives',
    colSpan: 'md:col-span-4',
    icon: Film,
    dot: 'bg-sky-500',
    accentText: 'group-hover:text-sky-700 dark:group-hover:text-sky-400',
    accentBorder: 'hover:border-sky-600/60 dark:hover:border-sky-400/60',
    glow: 'from-sky-500/15 via-sky-500/[0.03] to-transparent dark:from-sky-400/20',
  },
  {
    id: 'social-gatherings',
    title: 'Social Gatherings',
    subtitle: 'Food walks, workshops, supper clubs & community meets',
    colSpan: 'md:col-span-4',
    icon: Compass,
    dot: 'bg-emerald-500',
    accentText: 'group-hover:text-emerald-700 dark:group-hover:text-emerald-400',
    accentBorder: 'hover:border-emerald-600/60 dark:hover:border-emerald-400/60',
    glow: 'from-emerald-500/15 via-emerald-500/[0.03] to-transparent dark:from-emerald-400/20',
  },
];

const overlay = {
  hidden: { opacity: 0 },
  show: { opacity: 1, transition: { duration: 0.28, ease: 'easeOut', staggerChildren: 0.045, delayChildren: 0.04 } },
  exit: { opacity: 0, transition: { duration: 0.2, ease: 'easeIn' } },
};

const card = {
  hidden: { opacity: 0, y: 16 },
  show: { opacity: 1, y: 0, transition: { duration: 0.42, ease: [0.22, 1, 0.36, 1] } },
};

export default function CategoryBentoOverlay({ activeCategory = 'all', onSelectCategory, onClose }) {
  const { events } = useEvents();

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose();
    };
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [onClose]);

  const stats = useMemo(() => {
    const counts = {};
    const previews = {};
    const areas = new Set();
    for (const ev of events) {
      counts[ev.category] = (counts[ev.category] || 0) + 1;
      if (!previews[ev.category] && ev.image_url) {
        previews[ev.category] = ev.image_url;
      }
      if (ev.area) areas.add(ev.area);
    }
    return { counts, previews, total: events.length, areaCount: areas.size };
  }, [events]);

  const pick = (id) => {
    onSelectCategory(id);
    onClose();
  };

  return (
    <motion.div
      role="dialog"
      aria-modal="true"
      aria-label="Browse categories"
      variants={overlay}
      initial="hidden"
      animate="show"
      exit="exit"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 overflow-y-auto bg-ivory/92 backdrop-blur-xl dark:bg-ink/92 px-4 py-8 sm:px-6 sm:py-12 lg:px-12 xl:px-16"
    >
      <div className="mx-auto max-w-6xl">
        {/* Header */}
        <motion.div variants={card} className="flex items-end justify-between border-b border-line pb-6">
          <div>
            <p className="flex items-center gap-3 text-[11px] uppercase tracking-[0.3em] text-muted">
              <span className="h-px w-8 bg-yellow-600 dark:bg-yellow-500" />
              Chennai Directory
            </p>
            <h2 className="mt-2 font-display text-4xl leading-none tracking-[0.03em] text-ink sm:text-5xl dark:text-bone">
              Explore by Vibe
            </h2>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="Close category directory"
            className="group flex cursor-pointer items-center gap-2.5 border border-line px-3.5 py-2 text-xs uppercase tracking-[0.2em] text-muted transition-colors hover:border-ink/40 hover:text-ink dark:hover:border-bone/40 dark:hover:text-bone"
          >
            <span className="hidden sm:inline">Close</span>
            <X className="size-4 transition-transform duration-300 group-hover:rotate-90" strokeWidth={1.5} />
          </button>
        </motion.div>

        {/* 12-column editorial bento grid */}
        <div className="mt-6 grid grid-cols-1 gap-4 md:grid-cols-12">
          {/* Hero banner: All Experiences */}
          <motion.button
            type="button"
            variants={card}
            onClick={() => pick('all')}
            whileHover={{ y: -2 }}
            whileTap={{ scale: 0.995 }}
            className={`group relative col-span-1 md:col-span-12 flex cursor-pointer flex-col justify-between gap-6 overflow-hidden border p-6 text-left transition-colors sm:flex-row sm:items-end sm:p-8 ${
              activeCategory === 'all'
                ? 'border-yellow-600/70 bg-ink text-ivory dark:border-yellow-500/70 dark:bg-bone dark:text-ink'
                : 'border-line bg-ink text-ivory hover:border-teal-500 dark:bg-bone dark:text-ink dark:hover:border-teal-600'
            }`}
          >
            <div className="pointer-events-none absolute -right-12 -top-12 size-48 rounded-full bg-yellow-500/15 blur-3xl transition-opacity duration-500 group-hover:opacity-100 opacity-60" />

            <div className="relative z-10">
              <div className="flex items-center gap-3 text-[11px] uppercase tracking-[0.26em] opacity-70">
                <LayoutGrid className="size-3.5" strokeWidth={1.75} />
                <span>Full Radar</span>
                {activeCategory === 'all' && (
                  <span className="border border-current/30 px-2 py-0.5 text-[10px]">Active</span>
                )}
              </div>
              <h3 className="mt-3 font-display text-4xl leading-none tracking-[0.03em] sm:text-5xl">
                All Experiences
              </h3>
              <p className="mt-2 font-serif text-sm italic opacity-75 sm:text-base">
                Every upcoming gig, meetup, screening &amp; workshop across {stats.areaCount || 'Chennai'} neighbourhoods.
              </p>
            </div>

            <div className="relative z-10 self-start text-left sm:self-end sm:text-right">
              <p className="font-display text-3xl leading-none text-yellow-500 dark:text-yellow-700">
                {String(stats.total).padStart(2, '0')}
              </p>
              <p className="mt-0.5 text-[10px] uppercase tracking-[0.22em] opacity-70">Live now</p>
            </div>
          </motion.button>

          {/* 5 Category Cards */}
          {CATEGORIES.map((cat) => {
            const Icon = cat.icon;
            const count = stats.counts[cat.id] || 0;
            const previewUrl = stats.previews[cat.id];
            const isActive = activeCategory === cat.id;

            return (
              <motion.button
                key={cat.id}
                type="button"
                variants={card}
                onClick={() => pick(cat.id)}
                whileHover={{ y: -3 }}
                whileTap={{ scale: 0.99 }}
                className={`group relative col-span-1 ${cat.colSpan} flex min-h-[190px] sm:min-h-[220px] cursor-pointer flex-col justify-between overflow-hidden border p-6 text-left transition-colors ${
                  isActive
                    ? 'border-teal-700 bg-ink/[0.04] dark:border-teal-400 dark:bg-bone/[0.05]'
                    : `border-line bg-ivory dark:bg-ink/95 ${cat.accentBorder}`
                }`}
              >
                {/* Subtle poster atmosphere on hover */}
                {previewUrl && (
                  <img
                    src={previewUrl}
                    alt=""
                    aria-hidden
                    className="pointer-events-none absolute inset-0 size-full object-cover opacity-[0.06] grayscale transition-all duration-700 group-hover:scale-105 group-hover:opacity-[0.14] group-hover:grayscale-0"
                  />
                )}
                {/* Category radial tint */}
                <div
                  aria-hidden
                  className={`pointer-events-none absolute inset-0 bg-gradient-to-br ${cat.glow} opacity-60 transition-opacity duration-300 group-hover:opacity-100`}
                />

                {/* Top row: dot + active badge + live count + icon */}
                <div className="relative z-10 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5">
                    <span className={`size-2 rounded-full ${cat.dot}`} />
                    {isActive && (
                      <span className="border border-teal-700/50 bg-teal-700/10 px-1.5 py-0.5 text-[10px] uppercase tracking-[0.16em] text-teal-700 dark:border-teal-400/50 dark:bg-teal-400/10 dark:text-teal-400">
                        Active
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-2.5">
                    <span className="text-[11px] uppercase tracking-[0.18em] text-muted">
                      {count} {count === 1 ? 'event' : 'events'}
                    </span>
                    <span className="grid size-8 place-items-center border border-line bg-ivory/70 text-muted transition-colors group-hover:border-current group-hover:text-ink dark:bg-ink/70 dark:group-hover:text-bone">
                      <Icon className="size-3.5" strokeWidth={1.6} />
                    </span>
                  </div>
                </div>

                {/* Bottom row: title + subtitle */}
                <div className="relative z-10 mt-8">
                  <h3
                    className={`font-display text-3xl leading-[0.95] tracking-[0.025em] text-ink transition-colors sm:text-4xl dark:text-bone ${cat.accentText}`}
                  >
                    {cat.title}
                  </h3>
                  <p className="mt-2 font-serif text-sm italic leading-snug text-muted line-clamp-2">
                    {cat.subtitle}
                  </p>
                </div>
              </motion.button>
            );
          })}
        </div>
      </div>
    </motion.div>
  );
}
