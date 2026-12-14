/** Search: the SearchShelf, opened by the header's search button (`open-search`). Results open the movie/TV popup. */
import { useCallback, useEffect, useState } from 'react';
import { SearchShelf } from './SearchShelf';
import { useModalHost } from '@/contexts/ModalHostContext';

export function openSearch() {
  window.dispatchEvent(new Event('open-search'));
}

export function MinimalSearchHost() {
  const [phoneOpen, setPhoneOpen] = useState(false);
  const [searchSeed, setSearchSeed] = useState<string | undefined>(undefined);
  const modalHost = useModalHost();

  // v261: prod's Home handlePersonSearch (AuthenticatedHomePage.tsx:854-862) for popups the shelf opens: a cast
  // tap opens the person modal when it has an id, otherwise the shelf pre-filled with the name. v325 motion P1:
  // the person sheet replaces the title sheet at once (no 320 ms wait); the shelf is still under it.
  const handlePersonSearch = useCallback((name: string, personId?: number) => {
    modalHost.close();
    if (personId) {
      modalHost.openPerson({ personId, personName: name });
    } else {
      setSearchSeed(name);
      setPhoneOpen(true);
    }
  }, [modalHost]);

  useEffect(() => {
    const onOpen = () => setPhoneOpen(true);
    window.addEventListener('open-search', onOpen);
    return () => window.removeEventListener('open-search', onOpen);
  }, []);

  return phoneOpen ? (
    <SearchShelf
      onClose={() => { setPhoneOpen(false); setSearchSeed(undefined); }}
      initialQuery={searchSeed}
      onPersonSearch={handlePersonSearch}
    />
  ) : null;
}
