import { useEffect, useRef, useState } from 'react'
import Icon from './Icon.jsx'
import { shoppingRequest } from './shoppingApi.js'

function SearchSection({ onResults, onPendingChange }) {
  const [query, setQuery] = useState('')
  const [isSearching, setIsSearching] = useState(false)
  const [error, setError] = useState('')
  const request = useRef(null)
  useEffect(() => () => request.current?.abort(), [])

  async function handleSearch(event) {
    event.preventDefault()
    const searchQuery = query.trim()
    if (!searchQuery || request.current) return

    const controller = new AbortController()
    request.current = controller
    setIsSearching(true)
    setError('')
    onPendingChange?.(true)
    try {
      const data = await shoppingRequest('/api/search', {
        body: { query: searchQuery }, signal: controller.signal,
        message: 'Search is unavailable right now. Please try again.',
      })
      if (controller.signal.aborted) return
      onResults({
        query: data.query || searchQuery,
        searchState: data.search_state || null,
        products: data.products || [],
        collection: data.collection || null,
        recommendation: data.recommendation ?? null,
      })
    } catch (searchError) {
      if (!controller.signal.aborted) setError(searchError.message)
    } finally {
      request.current = null
      if (!controller.signal.aborted) {
        setIsSearching(false)
        onPendingChange?.(false)
      }
    }
  }

  return (
    <div className="primary-search">
      <form className="search-form search-form-primary" role="search" aria-label="Product search" onSubmit={handleSearch} aria-busy={isSearching}>
        <Icon name="search" />
        <label htmlFor="product-search" className="sr-only">Search products</label>
        <input id="product-search" name="query" type="search" value={query}
          onChange={event => { setQuery(event.target.value); setError('') }} required autoComplete="off"
          maxLength={300} readOnly={isSearching} aria-describedby={error ? 'primary-error' : undefined}
          placeholder='Try "laptop", "ceramic mugs", or "LEGO"' />
        <button type="submit" className="action-button" disabled={isSearching || !query.trim()}>
          {isSearching ? 'Searching…' : 'Search'} <Icon name="arrow" />
        </button>
      </form>
      {isSearching && (
        <p className="search-feedback" role="status">
          Checking retailers and stored listings. This can take about a minute.
        </p>
      )}
      {error && <p id="primary-error" className="search-feedback error-text" role="alert">{error}</p>}
    </div>
  )
}

export default SearchSection
