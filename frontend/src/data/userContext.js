import { createContext, useContext } from 'react';

export const UserContext = createContext({
  profile: {
    name: '',
    neighbourhood: '',
    interests: [],
    savedIds: [],
  },
  updateProfile: () => {},
  toggleSaved: () => {},
  isSaved: () => false,
  toggleInterest: () => {},
  clearSaved: () => {},
});

export const useUser = () => useContext(UserContext);
