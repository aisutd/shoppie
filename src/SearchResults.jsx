import { useEffect, useRef, useState } from 'react'
import Icon from './Icon.jsx'
import ProductCard from './ProductCard.jsx'
import ProductDetails from './ProductDetails.jsx'
import Tabs from './Tabs.jsx'
import { shoppingRequest } from './shoppingApi.js'

const resultsPerBatch = 12

function SearchResults({ search, onNewSearch, onRefined, isActive = true, primaryPending = false }) {
  const products = search?.products || []
  const recommendation = search?.recommendation
  const recommendedProduct = recommendation
    ? products.find(product => product.product_url === recommendation.product_url)
    : undefined
  const retailerGroups = [
    { source: 'bestbuy.com', name: 'Best Buy' },
    { source: 'walmart.com', name: 'Walmart' },
  ].map((retailer) => ({
    ...retailer,
    products: products.filter((product) => product.source === retailer.source),
  }))
  const otherProducts = products.filter(
    (product) => !retailerGroups.some((retailer) => retailer.source === product.source),
  )
  if (otherProducts.length) {
    retailerGroups.push({ source: 'other', name: 'Other retailers', products: otherProducts })
  }
  const collection = search?.collection
  const [selectedGroup, setSelectedGroup] = useState('all')
  const [visibleCount, setVisibleCount] = useState(resultsPerBatch)
  const groups = [{ source: 'all', name: 'All retailers', products }, ...retailerGroups.filter(group => group.products.length)]
  const activeGroup = groups.find(group => group.source === selectedGroup) || groups[0]
  const [selectedProduct, setSelectedProduct] = useState(null)
  const [followUp, setFollowUp] = useState('')
  const [isRefining, setIsRefining] = useState(false)
  const [refineError, setRefineError] = useState('')
  const request = useRef(null)
  const busy = isRefining || primaryPending
  const productName = search?.searchState?.product || search?.searchState?.requirements?.brand?.join(' ') ||
    search?.query?.split(';')[0]?.trim() || 'Products'
  const featured = activeGroup.products.includes(recommendedProduct) ? recommendedProduct : null
  const visibleProducts = activeGroup.products.filter(product => product !== featured)
    .slice(0, visibleCount - Number(Boolean(featured)))
  const shownCount = visibleProducts.length + Number(Boolean(featured))
  const resultSource = collection?.result_source === 'hybrid' ? 'Live + stored results'
    : collection?.result_source === 'live' ? 'Live retailer results'
      : collection?.result_source === 'verified'
        ? (collection.catalog_matches ? 'Recently verified + stored listings' : 'Recently verified listings')
        : 'Stored catalog'
  const liveIncomplete = ['busy', 'partial', 'failed', 'unavailable'].includes(collection?.status)
  const requirements = Object.entries(search?.searchState?.requirements || {})
  const remainingQueryLength = search?.searchState ? 300 : Math.max(0, 300 - (search?.query?.trim().length || 0) - 2)

  useEffect(() => {
    if (!isActive || primaryPending) setSelectedProduct(null)
    if (primaryPending) request.current?.abort()
  }, [isActive, primaryPending])
  useEffect(() => () => request.current?.abort(), [])

  function selectGroup(group) {
    setSelectedGroup(group)
    setVisibleCount(resultsPerBatch)
  }

  async function applyRefinement(detail) {
    if (!detail || request.current || primaryPending) return

    const refinedQuery = `${search.query.trim()}; ${detail}`
    const controller = new AbortController()
    request.current = controller
    setIsRefining(true)
    setRefineError('')
    try {
      const data = await shoppingRequest('/api/search', {
        body: search.searchState
          ? { search_state: search.searchState, refinement: detail }
          : { query: refinedQuery, refinement: detail, previous_query: search.query },
        signal: controller.signal,
        message: 'Could not update this search. Please try again.',
      })
      if (controller.signal.aborted) return
      onRefined({
        ...search,
        query: data.query || refinedQuery,
        searchState: data.search_state || null,
        products: data.products || [],
        collection: data.collection || null,
        recommendation: data.recommendation ?? null,
      })
      setFollowUp('')
      setVisibleCount(resultsPerBatch)
      setSelectedProduct(null)
      setSelectedGroup('all')
    } catch (error) {
      if (!controller.signal.aborted) setRefineError(error.message)
    } finally {
      request.current = null
      setIsRefining(false)
    }
  }

  function handleRefine(event) {
    event.preventDefault()
    return applyRefinement(followUp.trim())
  }

  return (
    <section className="page-wrap page-enter listings-page" aria-labelledby="search-results-heading">
      <div className="listings-heading">
        <div>
          <h2 id="search-results-heading" tabIndex={-1}>{productName}</h2>
          <p className="page-description" aria-live="polite">
            {products.length} {products.length === 1 ? 'product' : 'products'} matched
            {collection && products.length > 0 && ` · ${resultSource}`}
          </p>
        </div>
        <div className="refinement">
          <div className="refinement-heading">
            <label htmlFor="follow-up-search">Refine search</label>
            <button className="text-link" type="button" onClick={onNewSearch}>New search <Icon name="arrow" /></button>
          </div>
          <form className="search-form" role="search" aria-label="Refine results" onSubmit={handleRefine} aria-busy={busy}>
            <Icon name="search" />
            <input id="follow-up-search" name="followUp" type="text" value={followUp}
              onChange={event => { setFollowUp(event.target.value); setRefineError('') }} maxLength={remainingQueryLength}
              required readOnly={busy} disabled={remainingQueryLength === 0}
              aria-describedby={refineError ? 'refinement-error' : undefined} placeholder="e.g. under $200" />
            <button type="submit" className="action-button" disabled={busy || remainingQueryLength === 0 || !followUp.trim()}>
              {isRefining ? 'Updating…' : 'Apply'}
            </button>
          </form>
          {remainingQueryLength === 0 && <p className="field-feedback">Start a new search to enter more details.</p>}
          {isRefining && <p className="field-feedback" role="status">Updating results. Your previous matches are shown below.</p>}
          {refineError && <p id="refinement-error" className="field-feedback error-text" role="alert">{refineError}</p>}
        </div>
      </div>
      {requirements.length > 0 && (
        <ul className="active-requirements" aria-label="Active search requirements">
          {requirements.map(([field, values]) => (
            <li key={field}>
              <button type="button" className="requirement-chip" disabled={busy}
                aria-label={"Remove " + field} onClick={() => applyRefinement("remove " + field)}>
                <span>{values.join(' · ')}</span> <Icon name="close" />
              </button>
            </li>
          ))}
        </ul>
      )}
      {featured && (
        <section className="search-recommendation" aria-labelledby="search-recommendation-heading">
          <div>
            <h3 id="search-recommendation-heading">Why this pick</h3>
            <p>{recommendation.reason}</p>
            {recommendation.tradeoff && <p className="recommendation-tradeoff">{recommendation.tradeoff}</p>}
          </div>
          <ProductCard product={featured} onPreview={setSelectedProduct} />
        </section>
      )}
      {products.length > 0 && products.every(product => ['used', 'open box', 'refurbished', 'restored'].includes(product.condition)) &&
        <p className="field-feedback">Only secondhand, refurbished, restored, or open-box listings matched.</p>}
      {(collection?.errors?.length > 0 || liveIncomplete) && (
        <details className="collection-status">
          <summary>{liveIncomplete ? 'Some live results may be unavailable' : 'Search details'}</summary>
          {collection.message && <p>{collection.message}</p>}
          <ul>{collection.errors?.map((message, index) => <li key={index}>{message}</li>)}</ul>
        </details>
      )}
      {groups.length > 1 && <Tabs id="retailers" label="Filter results by retailer" selected={activeGroup.source}
        onSelect={selectGroup} items={groups.map(group => ({
          id: group.source, label: group.name, count: group.products.length,
        }))} />}
      {groups.map(group => (
        <div key={group.source} id={`retailers-panel-${group.source}`} role={groups.length > 1 ? 'tabpanel' : undefined}
          aria-labelledby={groups.length > 1 ? `retailers-tab-${group.source}` : undefined} hidden={group !== activeGroup}>
          {group === activeGroup && (group.products.length ? (
            <>
              <div className="listing-grid">
                {visibleProducts.map(product => <ProductCard key={product.id || product.product_url}
                  product={product} retailer={group.source === 'all' ? undefined : group.name} onPreview={setSelectedProduct} />)}
              </div>
              {group.products.length > resultsPerBatch && (
                <div className="result-batching">
                  <p role="status">Showing {shownCount} of {group.products.length} matches</p>
                  <button type="button" className="secondary-button" disabled={shownCount === group.products.length}
                    onClick={() => setVisibleCount(count => count + resultsPerBatch)}>Load more</button>
                </div>
              )}
            </>
          ) : (
            <div className="state-box">
              <h2>{group.source === 'all' ? 'No matching products' : `No matching ${group.name} listings`}</h2>
              <p>{requirements.length ? 'Try removing a requirement or widening your price range.' : 'Try a more specific product name or model number.'}</p>
            </div>
          ))}
        </div>
      ))}
      <ProductDetails product={isActive ? selectedProduct : null} onClose={() => setSelectedProduct(null)} />
    </section>
  )
}

export default SearchResults
