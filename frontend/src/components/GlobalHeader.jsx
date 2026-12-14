import { Link, useLocation } from 'react-router-dom';
import { User } from 'lucide-react';
import ThemeToggle from './ThemeToggle';
import { useUser } from '../data/userContext';

export default function GlobalHeader({ theme, onToggleTheme }) {
  const location = useLocation();
  const isLanding = location.pathname === '/';
  const isProfile = location.pathname === '/profile';
  const { profile } = useUser();
  const savedCount = profile.savedIds.length;

  return (
    <header className="sticky top-0 z-40 border-b border-line bg-ivory/90 backdrop-blur-md transition-colors duration-200 dark:bg-ink/90">
      <nav className="mx-auto flex w-full items-center justify-between px-4 py-3 sm:px-6 sm:py-6 lg:px-12 xl:px-16 2xl:px-24">
        {isLanding ? (
          <span className="pt-1 font-display text-3xl sm:text-4xl leading-none tracking-[0.14em]">GATHR<span className="text-yellow-600 dark:text-yellow-500">.</span></span>
        ) : (
          <Link
            to="/"
            className="pt-1 font-display text-3xl sm:text-4xl leading-none tracking-[0.14em] cursor-pointer hover:text-teal-700 dark:hover:text-teal-400 transition-colors"
          >
            GATHR<span className="text-yellow-600 dark:text-yellow-500">.</span>
          </Link>
        )}

        <div className="flex items-center gap-6 lg:gap-8">
          <div className="hidden sm:flex items-center gap-6 text-sm font-serif">
            <Link
              to="/events"
              className={`transition-colors hover:text-teal-700 dark:hover:text-teal-400 ${
                location.pathname.startsWith('/events')
                  ? 'text-ink font-semibold dark:text-bone'
                  : 'text-muted'
              }`}
            >
              Listings
            </Link>
            <Link
              to="/submit"
              className={`transition-colors hover:text-teal-700 dark:hover:text-teal-400 ${
                location.pathname === '/submit'
                  ? 'text-ink font-semibold dark:text-bone'
                  : 'text-muted'
              }`}
            >
              Drop a Poster
            </Link>
          </div>

          <div className="flex items-center gap-3 sm:gap-4">
            <ThemeToggle theme={theme} onToggle={onToggleTheme} />
            
            <Link
              to="/profile"
              aria-label="Your profile"
              className={`relative grid size-11 cursor-pointer place-items-center rounded-full border transition-colors focus-visible:outline-1 focus-visible:outline-offset-2 focus-visible:outline-teal-600 ${
                isProfile
                  ? 'border-teal-700 bg-teal-700/10 text-teal-700 dark:border-teal-400 dark:bg-teal-400/10 dark:text-teal-400'
                  : 'border-line hover:border-ink/40 dark:hover:border-bone/40'
              }`}
            >
              <User className="size-5" strokeWidth={1.25} />
              {savedCount > 0 && (
                <span
                  aria-label={`${savedCount} saved events`}
                  className="absolute right-1.5 top-1.5 size-2 rounded-full bg-yellow-500 ring-2 ring-ivory dark:ring-ink"
                />
              )}
            </Link>
          </div>
        </div>
      </nav>
    </header>
  );
}

