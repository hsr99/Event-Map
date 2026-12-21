import { useMemo, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowUpRight, Map as MapIcon, Compass } from 'lucide-react';
import chennaiMap from '../assets/chennai-map.svg';
import ChennaiMap from '../components/ChennaiMap';
import EventCard from '../components/EventCard';
import EventDrawer from '../components/EventDrawer';
import { useEvents } from '../data/eventsContext';
import { usePageMeta } from '../lib/seo';

const IST_OFFSET_MS = 330 * 60 * 1000;
const DAY_MS = 24 * 60 * 60 * 1000;

const chennaiMidnight = (ms) => {
  const shifted = new Date(ms + IST_OFFSET_MS);
  return Date.UTC(shifted.getUTCFullYear(), shifted.getUTCMonth(), shifted.getUTCDate()) - IST_OFFSET_MS;
};

const isThisWeek = (event, midnight) => {
  const start = new Date(event.date).getTime();
  if (Number.isNaN(start)) return false;
  const rawEnd = event.end_date || event.endDate;
  const end = rawEnd ? new Date(rawEnd).getTime() : start;
  return start < midnight + 7 * DAY_MS && (Number.isNaN(end) ? start : end) >= midnight;
};

const container = {
  hidden: { opacity: 0 },
  show: { opacity: 1, transition: { staggerChildren: 0.12, delayChildren: 0.1 } },
  exit: { opacity: 0, y: -24, filter: 'blur(6px)', transition: { duration: 0.4, ease: 'easeIn' } },
};

const item = {
  hidden: { opacity: 0, y: 28 },
  show: { opacity: 1, y: 0, transition: { duration: 0.7, ease: [0.22, 1, 0.36, 1] } },
};

const reveal = {
  hidden: { opacity: 0 },
  show: { opacity: 1, transition: { duration: 1.2, ease: 'easeOut' } },
};

const mapMask = {
  maskImage: `url(${chennaiMap})`,
  WebkitMaskImage: `url(${chennaiMap})`,
  maskSize: '100% 100%',
  WebkitMaskSize: '100% 100%',
};

export default function LandingView({ theme }) {
  const navigate = useNavigate();
  usePageMeta({ path: '/' });
  const [mapMode, setMapMode] = useState('vector'); // 'vector' | 'live'
  const [selectedEvent, setSelectedEvent] = useState(null);
  const [mountedAt] = useState(() => Date.now());
  const { events } = useEvents();

  const stats = useMemo(
    () => [
      [events.length, 'Listings'],
      [new Set(events.map((event) => event.area)).size, 'Neighbourhoods'],
      [events.filter((event) => event.isFree).length, 'Free to attend'],
    ],
    [events],
  );

  const { featuredEvents, thisWeekEvents } = useMemo(() => {
    const midnight = chennaiMidnight(mountedAt);
    return {
      featuredEvents: events.filter((ev) => ev.is_featured),
      thisWeekEvents: events.filter((ev) => isThisWeek(ev, midnight)),
    };
  }, [events, mountedAt]);

  const hasShowcase = featuredEvents.length > 0 || thisWeekEvents.length > 0;

  return (
    <>
      <motion.main variants={container} initial="hidden" animate="show" exit="exit">
        {/* Hero Split */}
        <div className="relative grid grid-cols-1 lg:min-h-[68svh] lg:grid-cols-[1.1fr_1fr]">
          <motion.section
            variants={reveal}
            aria-label="Live map of Chennai events"
            className="relative h-[42svh] overflow-hidden border-b border-line bg-ink/[0.025] sm:h-[50svh] lg:h-auto lg:border-b-0 lg:border-r dark:bg-bone/[0.015]"
          >
            {/* Mode Switcher on Hero Map */}
            <div className="absolute right-3 top-3 z-20 flex items-center gap-1 border border-line bg-ivory/90 p-1 text-xs backdrop-blur-md sm:right-6 sm:top-6 dark:bg-ink/90">
              <button
                type="button"
                onClick={() => setMapMode('vector')}
                className={`flex cursor-pointer items-center gap-1.5 px-2.5 py-1 font-serif uppercase tracking-wider transition-colors sm:px-3 ${
                  mapMode === 'vector'
                    ? 'bg-ink text-ivory dark:bg-bone dark:text-ink'
                    : 'text-muted hover:text-ink dark:hover:text-bone'
                }`}
              >
                <Compass className="size-3" />
                <span>Outline</span>
              </button>
              <button
                type="button"
                onClick={() => setMapMode('live')}
                className={`flex cursor-pointer items-center gap-1.5 px-2.5 py-1 font-serif uppercase tracking-wider transition-colors sm:px-3 ${
                  mapMode === 'live'
                    ? 'bg-ink text-ivory dark:bg-bone dark:text-ink'
                    : 'text-muted hover:text-ink dark:hover:text-bone'
                }`}
              >
                <MapIcon className="size-3" />
                <span>Live Radar</span>
              </button>
            </div>

            {mapMode === 'vector' ? (
              /* Centered, well-proportioned Chennai road outline */
              <div className="absolute left-1/2 top-1/2 aspect-[600/1155] h-[132%] -translate-x-1/2 -translate-y-[54%] sm:h-[136%] lg:h-[138%]">
                <img
                  src={chennaiMap}
                  alt="Road map of Chennai"
                  draggable={false}
                  className="size-full select-none invert hue-rotate-[200deg] dark:invert-0 dark:hue-rotate-[20deg] dark:drop-shadow-[0_0_8px_rgba(45,212,191,0.3)]"
                />
                <div className="pointer-events-none absolute inset-0" style={mapMask}>
                  <motion.div
                    className="absolute inset-x-0 h-1/5 bg-linear-to-b from-transparent via-teal-700/15 to-teal-700/45 dark:via-teal-300/20 dark:to-teal-200/60"
                    animate={{ top: ['-20%', '100%'] }}
                    transition={{ duration: 5, repeat: Infinity, ease: 'linear', repeatDelay: 1 }}
                  />
                </div>
              </div>
            ) : (
              <div className="size-full">
                <ChennaiMap
                  events={events}
                  theme={theme}
                  interactive={true}
                  onSelectEvent={(ev) => setSelectedEvent(ev)}
                />
              </div>
            )}
          </motion.section>

          <section className="flex flex-col justify-center px-6 py-8 sm:px-12 sm:py-12 lg:px-14 xl:px-20">
            <motion.p variants={item} className="flex items-center gap-4 text-[11px] uppercase tracking-[0.3em] text-muted">
              <span className="h-px w-10 bg-yellow-600 dark:bg-yellow-500" />
              Chennai · Est. 2026
            </motion.p>

            <motion.h1
              variants={item}
              className="mt-4 font-display text-[clamp(4.2rem,10vw,9.5rem)] leading-[0.82] tracking-[0.02em] sm:mt-6"
            >
              GATHR<span className="text-yellow-600 dark:text-yellow-500">.</span>
            </motion.h1>

            <motion.p variants={item} className="mt-3 text-xl font-light italic sm:text-2xl">
              The Chennai Event Map
            </motion.p>

            <motion.p variants={item} className="mt-4 max-w-sm leading-relaxed text-muted">
              An unhurried guide to the city after dark: concerts, supper clubs, gallery openings and match nights,
              gathered from Royapuram to Sholinganallur.
            </motion.p>

            <motion.button
              variants={item}
              type="button"
              onClick={() => navigate('/events')}
              aria-label="Explore the listings"
              className="group mt-8 inline-flex cursor-pointer items-center gap-4 self-start bg-ink px-7 pb-3.5 pt-4 font-display text-xl tracking-[0.14em] text-ivory transition-colors duration-300 hover:bg-teal-700 focus-visible:outline-1 focus-visible:outline-offset-4 focus-visible:outline-teal-600 sm:mt-10 dark:bg-bone dark:text-ink dark:hover:bg-teal-400"
            >
              Explore the listings
              <motion.span
                className="flex items-center"
                animate={{ x: [0, 6, 0] }}
                transition={{ duration: 1.6, repeat: Infinity, repeatDelay: 2.6, ease: 'easeInOut', delay: 2 }}
              >
                <svg viewBox="0 0 31 24" aria-hidden className="-mt-1 h-3.5 w-auto">
                  <path
                    d="M1 4L6 4L14 12L6 20L1 20L9 12Z M9 4L14 4L22 12L14 20L9 20L17 12Z M17 4L22 4L30 12L22 20L17 20L25 12Z"
                    fill="currentColor"
                  />
                </svg>
              </motion.span>
            </motion.button>

            <motion.dl variants={item} className="mt-8 grid max-w-sm grid-cols-3 gap-6 border-t border-line pt-5 sm:mt-12">
              {stats.map(([value, label]) => (
                <div key={label} className="flex flex-col-reverse">
                  <dt className="mt-1.5 text-xs italic text-muted">{label}</dt>
                  <dd className="font-display text-3xl leading-none sm:text-4xl">{String(value).padStart(2, '0')}</dd>
                </div>
              ))}
            </motion.dl>
          </section>
        </div>

        {/* Separate Featured & Happening This Week rows */}
        {hasShowcase && (
          <div className="space-y-12 border-t border-line px-4 py-10 sm:px-6 sm:py-12 lg:px-12 xl:px-16 2xl:px-24">
            {featuredEvents.length > 0 && (
              <section aria-label="Featured events">
                <div className="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-4">
                  <div>
                    <p className="flex items-center gap-3 text-[11px] uppercase tracking-[0.3em] text-muted">
                      <span className="h-px w-8 bg-yellow-600 dark:bg-yellow-500" />
                      Editor&apos;s Picks
                    </p>
                    <h2 className="mt-2 font-display text-3xl leading-none tracking-[0.02em] sm:text-4xl">
                      Featured
                    </h2>
                  </div>

                  <Link
                    to="/events"
                    className="group inline-flex items-center gap-1.5 text-xs uppercase tracking-[0.22em] text-muted transition-colors hover:text-teal-700 dark:hover:text-teal-400"
                  >
                    <span>All listings</span>
                    <ArrowUpRight
                      className="size-3.5 transition-transform duration-200 group-hover:-translate-y-0.5 group-hover:translate-x-0.5"
                      strokeWidth={1.5}
                    />
                  </Link>
                </div>

                <div className="mt-6 grid grid-cols-2 gap-3 sm:gap-6 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
                  {featuredEvents.map((ev) => (
                    <EventCard key={ev.id} event={ev} onSelect={setSelectedEvent} />
                  ))}
                </div>
              </section>
            )}

            {thisWeekEvents.length > 0 && (
              <section aria-label="Happening this week">
                <div className="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-4">
                  <div>
                    <p className="flex items-center gap-3 text-[11px] uppercase tracking-[0.3em] text-muted">
                      <span className="h-px w-8 bg-teal-700 dark:bg-teal-400" />
                      Next 7 Days
                    </p>
                    <h2 className="mt-2 font-display text-3xl leading-none tracking-[0.02em] sm:text-4xl">
                      Happening This Week
                    </h2>
                  </div>

                  <Link
                    to="/events"
                    className="group inline-flex items-center gap-1.5 text-xs uppercase tracking-[0.22em] text-muted transition-colors hover:text-teal-700 dark:hover:text-teal-400"
                  >
                    <span>All listings</span>
                    <ArrowUpRight
                      className="size-3.5 transition-transform duration-200 group-hover:-translate-y-0.5 group-hover:translate-x-0.5"
                      strokeWidth={1.5}
                    />
                  </Link>
                </div>

                <div className="mt-6 grid grid-cols-2 gap-3 sm:gap-6 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
                  {thisWeekEvents.map((ev) => (
                    <EventCard key={ev.id} event={ev} onSelect={setSelectedEvent} />
                  ))}
                </div>
              </section>
            )}
          </div>
        )}
      </motion.main>

      <AnimatePresence>
        {selectedEvent && (
          <EventDrawer key={selectedEvent.id} event={selectedEvent} onClose={() => setSelectedEvent(null)} />
        )}
      </AnimatePresence>
    </>
  );
}
