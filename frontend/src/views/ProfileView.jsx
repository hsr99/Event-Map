import { useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link } from 'react-router-dom';
import { AnimatePresence, motion } from 'framer-motion';
import { User } from 'lucide-react';
import EventCard from '../components/EventCard';
import EventDrawer from '../components/EventDrawer';
import { useEvents } from '../data/eventsContext';
import { useUser } from '../data/userContext';
import { usePageMeta } from '../lib/seo';

const CHENNAI_AREAS = [
  'Adyar',
  'Alwarpet',
  'Anna Nagar',
  'Besant Nagar',
  'ECR',
  'Egmore',
  'Guindy',
  'Koyambedu',
  'Mylapore',
  'Nungambakkam',
  'OMR',
  'Royapuram',
  'T Nagar',
  'Taramani',
  'Thiruvanmiyur',
  'Velachery',
];

const CATEGORIES = [
  { id: 'concerts', label: 'Concerts & Gigs' },
  { id: 'tech-events', label: 'Tech Events' },
  { id: 'college-culturals', label: 'College Culturals' },
  { id: 'movies', label: 'Movies & Screenings' },
  { id: 'social-gatherings', label: 'Social Gatherings' },
];

export default function ProfileView({ theme, onToggleTheme }) {
  usePageMeta({
    title: 'Profile',
    description: 'Your saved Chennai events and preferences on Gathr.',
    path: '/profile',
  });

  const { events } = useEvents();
  const { profile, updateProfile, toggleInterest, clearSaved } = useUser();

  const [tab, setTab] = useState('saved'); // 'saved' | 'preferences'
  const [editing, setEditing] = useState(false);
  const [draftName, setDraftName] = useState(profile.name);
  const [draftArea, setDraftArea] = useState(profile.neighbourhood);
  const [selectedEvent, setSelectedEvent] = useState(null);

  const savedEvents = useMemo(() => {
    const idSet = new Set(profile.savedIds.map(String));
    return events.filter((ev) => idSet.has(String(ev.id)));
  }, [events, profile.savedIds]);

  const startEditing = () => {
    setDraftName(profile.name);
    setDraftArea(profile.neighbourhood);
    setEditing(true);
  };

  const saveIdentity = (e) => {
    e.preventDefault();
    updateProfile({
      name: draftName.trim(),
      neighbourhood: draftArea,
    });
    setEditing(false);
  };

  return (
    <>
      <motion.main
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0 }}
        transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
        className="mx-auto w-full max-w-4xl px-4 py-10 sm:px-6 sm:py-16 lg:px-8"
      >
        {/* Header */}
        <section className="flex flex-col justify-between gap-6 sm:flex-row sm:items-center">
          <div className="flex items-center gap-5">
            <div className="grid size-14 shrink-0 place-items-center rounded-full border border-line text-ink sm:size-16 dark:text-bone">
              <User className="size-6 sm:size-7" strokeWidth={1.25} />
            </div>

            <div className="min-w-0">
              <h1 className="font-display text-4xl leading-none tracking-[0.02em] sm:text-5xl">
                {profile.name || 'Profile'}
              </h1>
              <p className="mt-1.5 text-sm italic text-muted">
                {profile.neighbourhood ? `${profile.neighbourhood}, Chennai` : 'Chennai'}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={() => (editing ? setEditing(false) : startEditing())}
            className="cursor-pointer self-start text-sm underline decoration-line underline-offset-4 transition-colors hover:text-teal-700 hover:decoration-current sm:self-center dark:hover:text-teal-400"
          >
            {editing ? 'Cancel' : 'Edit details'}
          </button>
        </section>

        {/* Inline editor */}
        <AnimatePresence initial={false}>
          {editing && (
            <motion.form
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: 'auto' }}
              exit={{ opacity: 0, height: 0 }}
              transition={{ duration: 0.25 }}
              onSubmit={saveIdentity}
              className="overflow-hidden"
            >
              <div className="mt-8 grid grid-cols-1 gap-6 border-t border-line pt-6 sm:grid-cols-2">
                <label className="block">
                  <span className="block text-[11px] uppercase tracking-[0.22em] text-muted">Name</span>
                  <input
                    type="text"
                    maxLength={48}
                    value={draftName}
                    onChange={(e) => setDraftName(e.target.value)}
                    placeholder="Your name"
                    className="mt-2 w-full border-b border-line bg-transparent py-2 text-base outline-none transition-colors focus:border-teal-700 dark:focus:border-teal-400"
                  />
                </label>

                <label className="block">
                  <span className="block text-[11px] uppercase tracking-[0.22em] text-muted">Neighbourhood</span>
                  <select
                    value={draftArea}
                    onChange={(e) => setDraftArea(e.target.value)}
                    className="mt-2 w-full border-b border-line bg-ivory py-2 text-base outline-none transition-colors focus:border-teal-700 dark:bg-ink dark:focus:border-teal-400"
                  >
                    <option value="">Select area</option>
                    {CHENNAI_AREAS.map((area) => (
                      <option key={area} value={area}>
                        {area}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="mt-6 flex justify-end">
                <button
                  type="submit"
                  className="cursor-pointer bg-ink px-6 py-2.5 font-display text-lg tracking-[0.14em] text-ivory transition-colors hover:bg-teal-700 dark:bg-bone dark:text-ink dark:hover:bg-teal-400"
                >
                  Save
                </button>
              </div>
            </motion.form>
          )}
        </AnimatePresence>

        {/* Tabs */}
        <div role="tablist" className="mt-12 flex items-center justify-between border-b border-line">
          <div className="flex gap-8">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'saved'}
              onClick={() => setTab('saved')}
              className={`-mb-px cursor-pointer border-b-2 pb-3 text-xs uppercase tracking-[0.22em] transition-colors ${
                tab === 'saved'
                  ? 'border-ink text-ink dark:border-bone dark:text-bone'
                  : 'border-transparent text-muted hover:text-ink dark:hover:text-bone'
              }`}
            >
              Saved
              <span className="ml-2 tabular-nums text-muted">{savedEvents.length}</span>
            </button>

            <button
              type="button"
              role="tab"
              aria-selected={tab === 'preferences'}
              onClick={() => setTab('preferences')}
              className={`-mb-px cursor-pointer border-b-2 pb-3 text-xs uppercase tracking-[0.22em] transition-colors ${
                tab === 'preferences'
                  ? 'border-ink text-ink dark:border-bone dark:text-bone'
                  : 'border-transparent text-muted hover:text-ink dark:hover:text-bone'
              }`}
            >
              Preferences
            </button>
          </div>

          {tab === 'saved' && savedEvents.length > 0 && (
            <button
              type="button"
              onClick={clearSaved}
              className="mb-3 cursor-pointer text-xs text-muted transition-colors hover:text-ink dark:hover:text-bone"
            >
              Clear all
            </button>
          )}
        </div>

        {/* Tab Panel: Saved */}
        {tab === 'saved' && (
          <section className="mt-8">
            {savedEvents.length > 0 ? (
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 sm:gap-6">
                {savedEvents.map((ev) => (
                  <EventCard key={ev.id} event={ev} onSelect={setSelectedEvent} />
                ))}
              </div>
            ) : (
              <div className="py-16 text-center">
                <p className="font-display text-3xl tracking-[0.02em]">No saved events</p>
                <p className="mt-2 text-sm italic text-muted">
                  Events you bookmark from the listings will show up here.
                </p>
                <Link
                  to="/events"
                  className="mt-6 inline-block text-sm underline decoration-line underline-offset-4 transition-colors hover:text-teal-700 hover:decoration-current dark:hover:text-teal-400"
                >
                  Browse listings
                </Link>
              </div>
            )}
          </section>
        )}

        {/* Tab Panel: Preferences */}
        {tab === 'preferences' && (
          <section className="mt-4">
            <dl className="divide-y divide-line">
              <div className="grid grid-cols-1 gap-3 py-6 sm:grid-cols-[12rem_1fr] sm:items-center">
                <dt className="text-sm italic text-muted">Neighbourhood</dt>
                <dd>
                  <select
                    value={profile.neighbourhood}
                    onChange={(e) => updateProfile({ neighbourhood: e.target.value })}
                    className="w-full max-w-xs border-b border-line bg-ivory py-1.5 text-sm outline-none transition-colors focus:border-teal-700 dark:bg-ink dark:focus:border-teal-400"
                  >
                    <option value="">All of Chennai</option>
                    {CHENNAI_AREAS.map((area) => (
                      <option key={area} value={area}>
                        {area}
                      </option>
                    ))}
                  </select>
                </dd>
              </div>

              <div className="grid grid-cols-1 gap-3 py-6 sm:grid-cols-[12rem_1fr] sm:items-start">
                <dt className="text-sm italic text-muted">Interests</dt>
                <dd className="flex flex-wrap gap-2">
                  {CATEGORIES.map((cat) => {
                    const active = profile.interests.includes(cat.id);
                    return (
                      <button
                        key={cat.id}
                        type="button"
                        aria-pressed={active}
                        onClick={() => toggleInterest(cat.id)}
                        className={`cursor-pointer border px-3 py-1.5 text-xs transition-colors ${
                          active
                            ? 'border-ink bg-ink text-ivory dark:border-bone dark:bg-bone dark:text-ink'
                            : 'border-line text-muted hover:border-ink/40 hover:text-ink dark:hover:border-bone/40 dark:hover:text-bone'
                        }`}
                      >
                        {cat.label}
                      </button>
                    );
                  })}
                </dd>
              </div>

              <div className="grid grid-cols-1 gap-3 py-6 sm:grid-cols-[12rem_1fr] sm:items-center">
                <dt className="text-sm italic text-muted">Appearance</dt>
                <dd className="flex items-center gap-3">
                  <button
                    type="button"
                    onClick={onToggleTheme}
                    className="cursor-pointer border border-line px-3.5 py-1.5 text-xs uppercase tracking-[0.18em] transition-colors hover:border-ink/40 dark:hover:border-bone/40"
                  >
                    {theme === 'dark' ? 'Dark' : 'Light'}
                  </button>
                </dd>
              </div>
            </dl>
          </section>
        )}
      </motion.main>

      {createPortal(
        <AnimatePresence>
          {selectedEvent && <EventDrawer key={selectedEvent.id} event={selectedEvent} onClose={() => setSelectedEvent(null)} />}
        </AnimatePresence>,
        document.body,
      )}
    </>
  );
}
