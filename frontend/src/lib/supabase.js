import { createClient } from '@supabase/supabase-js';

const supabaseUrl = import.meta.env.VITE_SUPABASE_URL;
const supabaseAnonKey = import.meta.env.VITE_SUPABASE_ANON_KEY;

const isPlaceholder = (value) => !value || value.includes('your-');

export const isSupabaseConfigured = !isPlaceholder(supabaseUrl) && !isPlaceholder(supabaseAnonKey);

// Public (anon) client: row-level security limits it to reading published
// events and venues. All writes go through the backend API.
export const supabase = isSupabaseConfigured ? createClient(supabaseUrl, supabaseAnonKey) : null;

const EVENT_COLUMNS =
  'id,title,category,area,venue,date,end_date,price,is_free,description,full_description,schedule,image_url,booking_link,website_url,prize_pool,contact_phone,instagram,lat,lng,is_featured';

const cleanDashes = (text) =>
  typeof text === 'string'
    ? text.replace(/\s*[\u2013\u2014]\s*/g, ' - ').replace(/\s{2,}/g, ' ').trim()
    : text;

const cleanEventText = (row) => ({
  ...row,
  title: cleanDashes(row.title),
  venue: cleanDashes(row.venue),
  area: cleanDashes(row.area),
  description: cleanDashes(row.description),
  full_description:
    typeof row.full_description === 'string'
      ? row.full_description
          .split('\n')
          .map((line) => cleanDashes(line))
          .join('\n')
      : row.full_description,
  prize_pool: cleanDashes(row.prize_pool),
  schedule: Array.isArray(row.schedule)
    ? row.schedule.map((s) =>
        s && typeof s === 'object'
          ? {
              ...s,
              artist: cleanDashes(s.artist),
              title: cleanDashes(s.title),
              role: cleanDashes(s.role),
              accompanists: cleanDashes(s.accompanists),
              stage: cleanDashes(s.stage),
              notes: cleanDashes(s.notes),
            }
          : s,
      )
    : row.schedule,
  isFree: Boolean(row.is_free),
});

/**
 * Published events, soonest first, in the shape the UI uses (`isFree`).
 * Returns null when Supabase isn't configured or the request fails, so the
 * caller can keep showing the bundled snapshot.
 */
export async function fetchPublishedEvents() {
  if (!supabase) return null;
  const { data, error } = await supabase
    .from('events')
    .select(EVENT_COLUMNS)
    .eq('status', 'published')
    .order('date', { ascending: true });
  if (error) {
    console.warn('Could not load events from Supabase:', error.message);
    return null;
  }
  return data.map(cleanEventText);
}
