import { useCallback, useEffect, useMemo, useState } from 'react';
import { UserContext } from './userContext';

const STORAGE_KEY = 'gathr-user-profile-v1';

const DEFAULT_PROFILE = {
  name: '',
  neighbourhood: '',
  interests: [],
  savedIds: [],
};

function loadProfile() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_PROFILE;
    const parsed = JSON.parse(raw);
    return {
      ...DEFAULT_PROFILE,
      name: typeof parsed.name === 'string' && parsed.name !== 'Chennai Explorer' ? parsed.name : '',
      neighbourhood: typeof parsed.neighbourhood === 'string' ? parsed.neighbourhood : '',
      interests: Array.isArray(parsed.interests) ? parsed.interests : [],
      savedIds: Array.isArray(parsed.savedIds) ? parsed.savedIds : [],
    };
  } catch {
    return DEFAULT_PROFILE;
  }
}

export default function UserProvider({ children }) {
  const [profile, setProfile] = useState(loadProfile);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(profile));
    } catch {
      /* storage unavailable */
    }
  }, [profile]);

  const updateProfile = useCallback((patch) => {
    setProfile((prev) => ({ ...prev, ...patch }));
  }, []);

  const toggleSaved = useCallback((eventId) => {
    const key = String(eventId);
    setProfile((prev) => {
      const exists = prev.savedIds.some((id) => String(id) === key);
      const savedIds = exists
        ? prev.savedIds.filter((id) => String(id) !== key)
        : [eventId, ...prev.savedIds];
      return { ...prev, savedIds };
    });
  }, []);

  const isSaved = useCallback(
    (eventId) => profile.savedIds.some((id) => String(id) === String(eventId)),
    [profile.savedIds],
  );

  const toggleInterest = useCallback((categoryId) => {
    setProfile((prev) => {
      const exists = prev.interests.includes(categoryId);
      const interests = exists
        ? prev.interests.filter((c) => c !== categoryId)
        : [...prev.interests, categoryId];
      return { ...prev, interests };
    });
  }, []);

  const clearSaved = useCallback(() => {
    setProfile((prev) => ({ ...prev, savedIds: [] }));
  }, []);

  const value = useMemo(
    () => ({ profile, updateProfile, toggleSaved, isSaved, toggleInterest, clearSaved }),
    [profile, updateProfile, toggleSaved, isSaved, toggleInterest, clearSaved],
  );

  return <UserContext.Provider value={value}>{children}</UserContext.Provider>;
}
