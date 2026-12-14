import { Link, useLocation } from 'react-router-dom';

export default function SiteFooter() {
  const { pathname } = useLocation();
  if (pathname.startsWith('/admin')) return null;

  return (
    <footer className="border-t border-line bg-ivory/60 text-muted transition-colors duration-200 dark:bg-ink/60">
      <div className="mx-auto flex w-full flex-col items-start justify-between gap-3 px-4 py-5 sm:flex-row sm:items-center sm:px-6 lg:px-12 xl:px-16 2xl:px-24">
        <Link
          to="/"
          className="inline-flex items-baseline font-display text-2xl leading-none tracking-[0.14em] text-ink transition-colors hover:text-teal-700 dark:text-bone dark:hover:text-teal-400"
        >
          GATHR<span className="text-yellow-600 dark:text-yellow-500">.</span>
        </Link>

        <p className="font-serif text-sm italic text-muted sm:text-base">
          Built with love by{' '}
          <span className="not-italic font-medium text-ink/85 dark:text-bone/85">Hrizz</span>
          {' '}and{' '}
          <span className="not-italic font-medium text-ink/85 dark:text-bone/85">Soy</span>
        </p>
      </div>
    </footer>
  );
}
