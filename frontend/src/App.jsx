import { useEffect, useState } from 'react';
import { AnimatePresence, MotionConfig } from 'framer-motion';
import { BrowserRouter, Routes, Route, useLocation } from 'react-router-dom';
import GlobalHeader from './components/GlobalHeader';
import MobileTabBar from './components/MobileTabBar';
import SiteFooter from './components/SiteFooter';
import EventsProvider from './data/EventsProvider';
import UserProvider from './data/UserProvider';
import LandingView from './views/LandingView';
import UnifiedEventsDirectory from './components/UnifiedEventsDirectory';
import SubmitPosterView from './views/SubmitPosterView';
import ProfileView from './views/ProfileView';
import AdminView from './views/AdminView';
import ErrorBoundary from './components/ErrorBoundary';

const THEME_KEY = 'jarvis-theme';

// An animated wrapper for our routes
function AnimatedRoutes({ theme, toggleTheme }) {
  const location = useLocation();

  return (
    <ErrorBoundary resetKey={location.pathname}>
    <AnimatePresence mode="wait" onExitComplete={() => window.scrollTo(0, 0)}>
      {/* /events and /events/concerts etc. are one page: switching category mustn't remount it */}
      <Routes location={location} key={location.pathname.startsWith('/events') ? '/events' : location.pathname}>
        <Route
          path="/"
          element={<LandingView theme={theme} onToggleTheme={toggleTheme} />}
        />
        <Route
          path="/events/:slug?"
          element={<UnifiedEventsDirectory theme={theme} onToggleTheme={toggleTheme} />}
        />
        <Route
          path="/submit"
          element={<SubmitPosterView theme={theme} onToggleTheme={toggleTheme} />}
        />
        <Route
          path="/profile"
          element={<ProfileView theme={theme} onToggleTheme={toggleTheme} />}
        />
        {/* Review desk: not linked anywhere, password-protected by the API */}
        <Route path="/admin" element={<AdminView theme={theme} />} />
      </Routes>
    </AnimatePresence>
    </ErrorBoundary>
  );
}

export default function App() {
  const [theme, setTheme] = useState(() =>
    document.documentElement.classList.contains('dark') ? 'dark' : 'light',
  );

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch {
      /* storage unavailable */
    }
  }, [theme]);

  const toggleTheme = () => setTheme((current) => (current === 'dark' ? 'light' : 'dark'));

  return (
    <EventsProvider>
    <UserProvider>
    <BrowserRouter>
      <MotionConfig reducedMotion="user">
        <div className="flex min-h-svh flex-col overflow-x-clip bg-ivory text-ink transition-colors duration-200 dark:bg-ink dark:text-bone">
          <GlobalHeader theme={theme} onToggleTheme={toggleTheme} />
          {/* Bottom padding on phones keeps content clear of the fixed tab bar */}
          <div className="flex flex-1 flex-col pb-[calc(4rem+env(safe-area-inset-bottom))] sm:pb-0">
            <div className="flex-1">
              <AnimatedRoutes theme={theme} toggleTheme={toggleTheme} />
            </div>
            <SiteFooter />
          </div>
          <MobileTabBar />
        </div>
      </MotionConfig>
    </BrowserRouter>
    </UserProvider>
    </EventsProvider>
  );
}
