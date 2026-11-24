import { useEffect, useMemo, useRef, useState } from 'react'
import Icon from './Icon.jsx'
import CollectionPicker from './CollectionPicker.jsx'
import ProductCard from './ProductCard.jsx'
import ProductDetails from './ProductDetails.jsx'
import { shoppingRequest } from './shoppingApi.js'

const collections = [
  { id: 'bestbuy-picks', label: 'Best Buy Picks', icon: 'tag', retailer: 'Best Buy', endpoint: '/api/bestbuy-search' },
  { id: 'walmart-picks', label: 'Walmart Picks', icon: 'spark', retailer: 'Walmart', endpoint: '/api/walmart-search' },
  { id: 'all-time-lows', label: 'Budget Finds', icon: 'trend',
    description: 'Lower-priced listings within several catalog categories.' },
  { id: 'new-releases', label: 'Recently Observed', icon: 'clock',
    description: 'Recent retailer observations across product categories.' },
]
const EMPTY_PRODUCTS = []
const allCollections = 'all'
const discountCollection = {
  id: 'deep-discounts', label: 'Verified Discounts', icon: 'tag',
  description: 'Listings with a current price below the retailer’s listed regular price.',
}

function sortProducts(products, sort) {
  if (sort === 'default') return products
  return [...products].sort((left, right) => {
    const a = Number(left.price), b = Number(right.price)
    const aPriced = Number.isFinite(a) && a > 0, bPriced = Number.isFinite(b) && b > 0
    if (!aPriced || !bPriced) return Number(bPriced) - Number(aPriced)
    return sort === 'price-up' ? a - b : b - a
  })
}

function ProductRail({ products, title, onPreview, showObserved = false, retailer }) {
  const rail = useRef(null)
  const [edges, setEdges] = useState({ previous: false, next: false })

  function measure() {
    const element = rail.current
    if (!element) return
    const previous = element.scrollLeft > 2
    const next = element.scrollLeft + element.clientWidth < element.scrollWidth - 2
    setEdges(current => current.previous === previous && current.next === next ? current : { previous, next })
  }

  useEffect(() => {
    const element = rail.current
    if (!element) return
    element.scrollLeft = 0
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [products])

  function scroll(direction) {
    const motionReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    rail.current?.scrollBy({ left: direction * rail.current.clientWidth, behavior: motionReduced ? 'instant' : 'smooth' })
  }

  return (
    <div className="rail-frame">
      {(edges.previous || edges.next) && (
        <div className="rail-controls">
          <button type="button" className="icon-button" disabled={!edges.previous} aria-label={`Show previous ${title} products`} onClick={() => scroll(-1)}>
            <Icon name="left" />
          </button>
          <button type="button" className="icon-button" disabled={!edges.next} aria-label={`Show more ${title} products`} onClick={() => scroll(1)}>
            <Icon name="right" />
          </button>
        </div>
      )}
      <div className="product-rail" ref={rail} onScroll={measure}>
        {products.map((product) => (
          <ProductCard key={product.id || product.product_url} product={product} layout="collection" retailer={retailer}
            badge={showObserved && product.scraped_at ? new Date(product.scraped_at).toLocaleDateString() : undefined}
            onPreview={onPreview} />
        ))}
      </div>
    </div>
  )
}

async function requestRetailerProducts(endpoint, query, signal) {
  const data = await shoppingRequest(endpoint, {
    body: { query }, signal, message: 'Could not load retailer results. Please try again.',
  })
  const discounts = new Map((data.discounts || []).map(product => [product.product_url, product]))
  return {
    products: (data.products || []).map(product => ({ ...product, ...discounts.get(product.product_url) })),
    collection: data.collection,
  }
}

function RetailerPicks({ retailer, endpoint, initialProducts, homepageLoading, onPreview, sort = 'default', categoryFiltered = false }) {
  const retailerId = retailer.toLowerCase().replaceAll(' ', '-')
  const [query, setQuery] = useState('')
  const [searchProducts, setProducts] = useState(null)
  const products = searchProducts ?? initialProducts
  const [isLoading, setIsLoading] = useState(false)
  const [error, setError] = useState('')
  const [searchStatus, setSearchStatus] = useState(null)
  const [submittedQuery, setSubmittedQuery] = useState('')
  const request = useRef(null)
  const ordered = useMemo(() => sortProducts(products, sort), [products, sort])
  useEffect(() => () => request.current?.abort(), [])

  async function search(searchQuery) {
    if (!searchQuery || request.current) return

    const controller = new AbortController()
    request.current = controller
    setIsLoading(true)
    setError('')
    setSubmittedQuery(searchQuery)
    onPreview(null)
    try {
      const result = await requestRetailerProducts(endpoint, searchQuery, controller.signal)
      if (controller.signal.aborted) return
      setProducts(result.products)
      setSearchStatus(result.collection || {})
    } catch (loadError) {
      if (!controller.signal.aborted) setError(loadError.message)
    } finally {
      request.current = null
      if (!controller.signal.aborted) setIsLoading(false)
    }
  }

  function clearSearch() {
    setQuery('')
    setSubmittedQuery('')
    setError('')
    setSearchStatus(null)
    setProducts(null)
    onPreview(null)
  }

  return (
    <section aria-labelledby={`${retailerId}-picks-heading`}>
      <div className="collection-heading">
        <div>
          <h2 id={`${retailerId}-picks-heading`}><Icon name={retailer === 'Best Buy' ? 'tag' : 'spark'} /> {retailer} Picks</h2>
          <p className="page-description">{categoryFiltered
            ? `Picks follow your category. Search covers all ${retailer} products.`
            : 'Browse picks or search this retailer.'}</p>
        </div>
        <form className="search-form retailer-search" role="search" aria-label={`Search ${retailer}`}
          onSubmit={event => { event.preventDefault(); return search(query.trim()) }} aria-busy={isLoading}>
          <Icon name="search" />
          <label htmlFor={`${retailerId}-product-search`} className="sr-only">Search {retailer} products</label>
          <input id={`${retailerId}-product-search`} type="search" value={query}
            onChange={event => setQuery(event.target.value)} readOnly={isLoading} maxLength={300} required autoComplete="off"
            placeholder={`Search ${retailer} products...`} />
          <button type="submit" className="action-button" disabled={isLoading || !query.trim()}>
            {isLoading ? 'Searching…' : 'Search'}
          </button>
        </form>
      </div>
      {submittedQuery && !isLoading && (
        <div className="retailer-result-bar">
          {searchStatus && !error && <p role="status">
            {products.length} {products.length === 1 ? 'match' : 'matches'} for “{submittedQuery}”
            {products.length > 0 && ` · ${searchStatus.live_matches || 0} live, ${searchStatus.catalog_matches ?? products.length} stored`}
          </p>}
          <button className="text-link" type="button" onClick={clearSearch}>Clear search</button>
        </div>
      )}
      {searchStatus?.message && !error && !isLoading && <p className="field-feedback" role="status">{searchStatus.message}</p>}
      {error ? (
        <div className="state-box state-error" role="alert">
          <p>{error}</p>
          <button type="button" className="secondary-button" onClick={() => search(submittedQuery)}>Try again</button>
        </div>
      ) : isLoading || (homepageLoading && !searchStatus) ? (
        <p className="state-box" role="status">{isLoading ? `Searching ${retailer} listings…` : `Loading ${retailer} picks…`}</p>
      ) : products.length === 0 ? (
        <p className="state-box">{searchStatus ? `No ${retailer} listings matched this search.` : `No ${retailer} picks are available yet.`}</p>
      ) : (
        <ProductRail products={ordered} title={`${retailer} Picks`} onPreview={onPreview} retailer={retailer} />
      )}
    </section>
  )
}

function DealsSection({ isActive = true, footer } = {}) {
  const [categories, setCategories] = useState([])
  const [category, setCategory] = useState('all')
  const [subcategory, setSubcategory] = useState('')
  const categoryFilter = subcategory || category
  const [activeCollection, setActiveCollection] = useState(allCollections)
  const [sort, setSort] = useState('default')
  const [selectedProduct, setSelectedProduct] = useState(null)
  const [productsByCollection, setProductsByCollection] = useState({})
  const [loadedFilter, setLoadedFilter] = useState(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState('')
  const [discoveryErrors, setDiscoveryErrors] = useState([])
  const [reloadKey, setReloadKey] = useState(0)
  const group = categories.find(item => item.id === category)
  const subcategories = group?.children.filter(item => item.id !== category) || []
  const categoryLoading = isLoading || (!error && loadedFilter !== categoryFilter)
  const hasPicks = !categoryLoading && Object.values(productsByCollection).some(products => products.length)

  function selectCategory(nextCategory, nextSubcategory = '') {
    if (category === nextCategory && subcategory === nextSubcategory) return
    setCategory(nextCategory)
    setSubcategory(nextSubcategory)
    setSelectedProduct(null)
    setError('')
    setDiscoveryErrors([])
    setProductsByCollection({})
  }
  const availableCollections = productsByCollection['deep-discounts']?.length
    ? [...collections, discountCollection] : collections
  const collectionOptions = [{ id: allCollections, label: 'All collections', icon: 'filter' }, ...availableCollections]
  const selectedCollection = collectionOptions.some(item => item.id === activeCollection) ? activeCollection : allCollections
  const orderedCollections = useMemo(() => Object.fromEntries(Object.entries(productsByCollection)
    .map(([id, products]) => [id, sortProducts(products, sort)])), [productsByCollection, sort])

  useEffect(() => {
    if (!isActive) setSelectedProduct(null)
  }, [isActive])

  useEffect(() => {
    const controller = new AbortController()

    async function loadDeals() {
      setIsLoading(true)
      setError('')
      try {
        const path = categoryFilter === 'all' ? '/api/deals' : '/api/deals?category=' + encodeURIComponent(categoryFilter)
        const data = await shoppingRequest(path, {
          signal: controller.signal, message: 'Discover is unavailable right now. Please try again.',
        })
        if (controller.signal.aborted) return
        const collectionsById = Object.fromEntries(
          (data.collections || []).map((collection) => [collection.id, collection.products || []]),
        )
        setProductsByCollection(collectionsById)
        setCategories(data.categories || [])
        setLoadedFilter(categoryFilter)
        setDiscoveryErrors(data.discovery_errors || [])
      } catch (loadError) {
        if (!controller.signal.aborted) setError(loadError.message)
      } finally {
        if (!controller.signal.aborted) setIsLoading(false)
      }
    }

    queueMicrotask(() => { if (!controller.signal.aborted) loadDeals() })
    return () => controller.abort()
  }, [reloadKey, categoryFilter])

  return (
    <section className="page-wrap page-enter discover-page" aria-labelledby="discover-heading">
      <h1 id="discover-heading">Discover</h1>
      <p className="page-description">Browse retailer picks, lower-priced finds, and recently checked listings.</p>
      {categories.length > 0 && (
        <nav className="discover-categories" aria-label="Discover product categories">
          <div className="category-row">
            {[{ id: 'all', label: 'All Products' }, ...categories].map(item => (
              <button type="button" key={item.id} aria-pressed={category === item.id}
                onClick={() => selectCategory(item.id)}>{item.label}</button>
            ))}
          </div>
          {subcategories.length > 0 && (
            <div className="category-row category-subrow" role="group" aria-label={group.label + ' subcategories'}>
              <button type="button" aria-pressed={!subcategory} onClick={() => selectCategory(category)}>
                All {group.label}
              </button>
              {subcategories.map(item => (
                <button type="button" key={item.id} aria-pressed={subcategory === item.id}
                  onClick={() => selectCategory(category, item.id)}>{item.label}</button>
              ))}
            </div>
          )}
        </nav>
      )}
      <div className="discover-toolbar">
        <CollectionPicker items={collectionOptions} selected={selectedCollection} isActive={isActive}
          onSelect={id => { setActiveCollection(id); setSelectedProduct(null) }} />
        <label className="sort-control">Sort by
          <select value={sort} onChange={event => { setSort(event.target.value); setSelectedProduct(null) }}>
            <option value="default">Collection order</option>
            <option value="price-up">Price: low to high</option>
            <option value="price-down">Price: high to low</option>
          </select>
        </label>
      </div>
      {error && (
        <div className="state-box state-error" role="alert">
          <p>{error}</p>
          <button type="button" className="secondary-button" onClick={() => setReloadKey(key => key + 1)}>Try again</button>
        </div>
      )}
      {!error && discoveryErrors.length > 0 && (
        <div className="collection-status" role="status">
          <details>
            <summary>Some retailer categories could not be loaded</summary>
            <ul>{discoveryErrors.map((message, index) => <li key={index}>{message}</li>)}</ul>
          </details>
        </div>
      )}
      {!error && !categoryLoading && !hasPicks && categoryFilter !== 'all' &&
        <p className="state-box" role="status">No picks are available in this category yet. Try another category or search a retailer below.</p>}
      {availableCollections.map(collection => {
        const products = productsByCollection[collection.id] || EMPTY_PRODUCTS
        return (
          <div key={collection.id + ':' + categoryFilter} className="discover-collection" id={`discover-panel-${collection.id}`}
            hidden={selectedCollection !== allCollections && selectedCollection !== collection.id}>
            <div className="collection-content">
              {collection.retailer ? (
                <RetailerPicks retailer={collection.retailer} endpoint={collection.endpoint}
                  initialProducts={products} homepageLoading={categoryLoading} onPreview={setSelectedProduct} sort={sort}
                  categoryFiltered={categoryFilter !== 'all'} />
              ) : (
                <>
                  <div className="collection-heading">
                    <div>
                      <h2><Icon name={collection.icon} /> {collection.label}</h2>
                      <p className="page-description">{collection.description}</p>
                    </div>
                    <span className="collection-count">{products.length} {products.length === 1 ? 'pick' : 'picks'}</span>
                  </div>
                  {categoryLoading ? (
                    <p className="state-box" role="status">Loading {collection.label.toLowerCase()}…</p>
                  ) : error ? null : products.length === 0 ? (
                    <p className="state-box">No products are available in this section yet.</p>
                  ) : (
                    <ProductRail products={orderedCollections[collection.id]} title={collection.label} onPreview={setSelectedProduct}
                      showObserved={collection.id === 'new-releases'} />
                  )}
                </>
              )}
            </div>
          </div>
        )
      })}
      {footer}
      <ProductDetails product={isActive ? selectedProduct : null} onClose={() => setSelectedProduct(null)} />
    </section>
  )
}

export default DealsSection
