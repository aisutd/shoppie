import { useEffect, useRef, useState } from 'react'
import SearchSection from './SearchSection.jsx'
import SearchResults from './SearchResults.jsx'
import DealsSection from './DealsSection.jsx'
import Navbar from './Navbar.jsx'
import Icon from './Icon.jsx'
import PageBackLink from './PageBackLink.jsx'

const searchStorageKey = 'shoppie.search'

function plainNavigation(event) {
  return !event || !(event.defaultPrevented || event.button > 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
}

function currentRoute() {
  return window.location.pathname.replace(/\/$/, '') === '/discover' ? '/discover' : '/'
}

function replaceLegacyRoute() {
  // keep the saved search on Home and replace the obsolete history entry
  if (/^\/listings\/?$/.test(window.location.pathname)) window.history.replaceState(null, '', '/')
}

function scrollTo(element) {
  if (!element) return
  element.focus({ preventScroll: true })
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  element.scrollIntoView({ behavior: reducedMotion ? 'instant' : 'smooth', block: 'start' })
}

function savedSearch() {
  try {
    const search = JSON.parse(window.sessionStorage.getItem(searchStorageKey))
    return typeof search?.query === 'string' && Array.isArray(search.products) ? search : null
  } catch {
    return null
  }
}

function Home({ onResults, onPendingChange, navigate }) {
  return (
    <section className="home-page">
      <div className="home-lighting" aria-hidden="true">
        <div className="home-arc home-arc-left" />
        <div className="home-arc home-arc-right" />
        <div className="home-arc home-arc-low" />
      </div>
      <div className="home-content page-enter">
        <h1>Find products.<br /><span className="hero-accent">Compare prices.</span></h1>
        <p>Shop electronics, home goods, toys, and more across Best Buy and Walmart.</p>
        <SearchSection onResults={onResults} onPendingChange={onPendingChange} />
        <div className="home-discover">
          <a href="/discover" onClick={event => navigate('/discover', event)}>
            Browse deals <Icon name="arrow" />
          </a>
        </div>
      </div>
    </section>
  )
}

function App() {
  const [route, setRoute] = useState(currentRoute)
  const [searchResults, setSearchResults] = useState(savedSearch)
  const [hasVisitedDiscover, setHasVisitedDiscover] = useState(route === '/discover')
  const searchVersion = useRef(0)
  const resetVersion = useRef(0)
  const [homeVersion, setHomeVersion] = useState(0)
  const [primaryPending, setPrimaryPending] = useState(false)
  const refinementVersion = useRef(0)
  const currentRefinementVersion = refinementVersion.current
  const main = useRef(null)
  const resultsArea = useRef(null)
  const revealResults = useRef(false)
  const focusOnRoute = useRef(false)
  const currentSearchVersion = searchVersion.current
  const currentResetVersion = resetVersion.current
  const focusNewSearch = useRef(false)

  function showRoute(path) {
    if (path === '/discover') setHasVisitedDiscover(true)
    focusOnRoute.current = true
    setRoute(path)
  }

  function navigate(path, event) {
    // keep normal link behavior for new tabs and modified clicks
    if (!plainNavigation(event)) return
    event?.preventDefault()
    if (window.location.pathname === path) return
    window.history.pushState(null, '', path)
    showRoute(path)
  }

  function resetSearch(focusInput = false) {
    resetVersion.current += 1
    setHomeVersion(resetVersion.current)
    searchVersion.current += 1
    revealResults.current = false
    focusNewSearch.current = focusInput
    setSearchResults(null)
    setPrimaryPending(false)
    try {
      window.sessionStorage.removeItem(searchStorageKey)
    } catch {
      // Session storage may be unavailable.
    }
  }

  function navigateHeader(path, event) {
    if (!plainNavigation(event)) return
    if (path === '/') {
      resetSearch()
      window.scrollTo(0, 0)
    }
    navigate(path, event)
  }

  function returnFromDiscover(path, event) {
    if (!plainNavigation(event)) return
    revealResults.current = Boolean(searchResults)
    navigate(path, event)
  }

  function saveResults(results) {
    revealResults.current = currentRoute() === '/'
    setSearchResults(results)
    try {
      window.sessionStorage.setItem(searchStorageKey, JSON.stringify(results))
    } catch {
      // results stay available in app state when session storage is unavailable
    }
  }

  function showResults(results) {
    if (currentResetVersion !== resetVersion.current) return
    searchVersion.current += 1
    saveResults(results)
  }

  function refineResults(results) {
    if (currentSearchVersion === searchVersion.current && currentRefinementVersion === refinementVersion.current) saveResults(results)
  }

  function changePrimaryPending(pending) {
    if (currentResetVersion !== resetVersion.current) return
    if (pending) refinementVersion.current += 1
    setPrimaryPending(pending)
  }

  useEffect(() => {
    replaceLegacyRoute()
    const goBackOrForward = () => {
      replaceLegacyRoute()
      showRoute(currentRoute())
    }
    window.addEventListener('popstate', goBackOrForward)
    return () => window.removeEventListener('popstate', goBackOrForward)
  }, [])

  useEffect(() => {
    document.title = route === '/' ? 'Shoppie | Compare product prices' : 'Discover | Shoppie'
    if (!focusOnRoute.current) return
    focusOnRoute.current = false
    window.scrollTo(0, 0)
    main.current?.focus({ preventScroll: true })
  }, [route])

  useEffect(() => {
    if (route === '/' && revealResults.current) {
      revealResults.current = false
      scrollTo(resultsArea.current?.querySelector('h2'))
    }
  }, [route, searchResults])

  useEffect(() => {
    if (focusNewSearch.current && route === '/') {
      focusNewSearch.current = false
      scrollTo(main.current?.querySelector('#product-search'))
    }
  }, [route, homeVersion])

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">Skip to content</a>
      <Navbar route={route} navigate={navigateHeader} />
      <main id="main-content" ref={main} tabIndex={-1}>
        <div hidden={route !== '/'} className={searchResults ? 'home-with-results' : undefined}>
          <Home key={homeVersion} onResults={showResults} onPendingChange={changePrimaryPending} navigate={navigate} />
          {searchResults && (
            <div ref={resultsArea}>
              <SearchResults key={currentSearchVersion} search={searchResults} isActive={route === '/'} primaryPending={primaryPending}
                onNewSearch={() => resetSearch(true)} onRefined={refineResults} />
            </div>
          )}
        </div>
        {hasVisitedDiscover && (
          <div hidden={route !== '/discover'}>
            <DealsSection isActive={route === '/discover'} footer={<PageBackLink to="/" navigate={returnFromDiscover}
              label={searchResults ? 'Back to search results' : undefined} />} />
          </div>
        )}
      </main>
    </div>
  )
}

export default App
