# Shoppie frontend

The React frontend lives at the repository root and runs independently from the
Python scraper. It uses Vite and Tailwind CSS 3.

## Start the development server

Install Node.js, then run these commands from the repository root:

```powershell
npm install
npm run dev
```

Open the local URL printed by Vite. To create and preview a production build:

```powershell
npm run build
npm run preview
```

## Local AI product search

A primary search sends `{"query":"MacBook Air"}` to `POST /api/search`.
The response includes `search_state` and an active-requirements summary. For a
follow-up send the returned `search_state` with `"refinement":"under 200"`.
A new constraint for the same field replaces the prior one by default. Use
phrases such as `also under 200` to intersect a limit, `remove budget` to
clear pricing requirements, or `start a new search for headphones` to reset.
Contradictory requirements return a validation message before discovery.
Legacy text-only requests remain supported.

Unrestricted product searches normally start Best Buy and Walmart discovery.
A retailer restriction scopes live discovery and catalog matches to that
retailer. A price-only narrowing can reuse recent save-confirmed listings
when each in-scope live retailer already has sufficient eligible products.
Broader queries and refinements with an insufficient pool run discovery.
Best Buy candidates use product pages or verified same-offer recovery cards.
Walmart uses search cards. The collector validates and upserts eligible
listings, reads back confirmed saves, and merges them with eligible stored
results. Each response distinguishes new live, recently verified, and stored
matches. Search does not delete catalog products.

The API filters product identity, condition, brand, retailer, and recognized
specifications before ranking. Default ordering groups verified new listings
first, unknown condition next, and refurbished, restored, used, and open-box
listings afterward. Explicit budget ranking uses price among eligible matches.
Ollama can supply fallback terms within the eligible pool. With
`SHOPPIE_ENABLE_SBERT=1` and locally cached MiniLM weights, SBERT reranks
keyword matches. Keyword ranking remains available if the model fails.

Discover loads diversified stored collections through `/api/deals`. Budget
Finds picks lower-priced listings within categories. Recently Observed uses
the actual scrape timestamps. Retailer picks cap repeated product families,
and their search boxes can request current offers. Discounts require explicit
regular and current retailer prices for the same listing. The catalog stores
current observations and does not require a new schema for search refinement.

Discover category requests use `/api/deals?category=<id>`. The API returns the
available category groups and selects each collection from all eligible catalog
rows in that category. Category clicks use the catalog cache. Retailer search
boxes search across categories at their retailer.

Product descriptions come from listing metadata, published specifications, or
offer-matched search card data. Walmart can supplement missing details with a
bounded, cached lookup during discovery. Opening a product preview uses the
data in the result. Missing descriptions and images are omitted from the
exact-URL upsert so a sparse observation can preserve earlier details.

Keep `SUPABASE_URL` and `SUPABASE_SECRET_KEY` in `scraper/.env`. The key is read
only by the local Python API.

1. Install Ollama, then download the model with `ollama pull qwen2.5-coder:1.5b`.
2. Install the Python dependencies with `python -m pip install -r requirements.txt`.
3. Start the API from the repository root with `python local_search_api.py`.
4. In another terminal, start the frontend with `npm run dev`.

Ollama must be running on its default local address (`127.0.0.1:11434`). The
search API binds only to `127.0.0.1:8001` and the Vite development server
forwards `/api` requests to it.

## Live discovery and collection

Transport recovery: when a Best Buy product detail request fails at the network
layer, the collector searches the observed URL's model-name keywords on Best
Buy's public search endpoint. It accepts a fallback only when a card has the
same product ID/variant and a single explicit current customer price. React
streamed fragments are linked using their explicit boundary/segment IDs; no
JavaScript is executed and no page-wide first price is guessed. Walmart records
are taken from product cards in its public search results, avoiding a separate
detail-page request that may redirect to Walmart's `/blocked` route. Both
retailers' products use the same record validation, specification filtering,
and Supabase upserts. Missing or ambiguous prices are rejected; CAPTCHA and
HTTP rejections are not retried. Search cards may omit specs, so some exact
requests can still legitimately return no verified matches.

Product-type intent is now recognized independently of database contents by
`scraper/search_intent.py`. Monitor searches cannot return laptops just because
the catalog has no monitors. Title evidence takes priority over category tags;
compatibility mentions in descriptions cannot establish a product's type.
Screen size (inches) and refresh rate (Hz) are hard numeric checks, not fuzzy
keywords. Bare values mean exact matches; `at least`, `up to`, `under`, and
`over` express bounds. Missing/ambiguous evidence is excluded. Title specs take
priority over labeled description specs; generic description prose is not used
as specification evidence. These checks apply to live, catalog and AI fallback
results. The API returns parsed `collection.requirements` for inspection. This
is a bounded rules-based improvement, not unrestricted natural-language reasoning.

- `scraper/bestbuy_search.py`: constructs the encoded keyword search URL and
  extracts Best Buy product links from product cards or JSON-LD ItemList data.
- `scraper/walmart_search.py`: extracts validated Walmart product URLs and
  current listing details from rendered search-result cards.
- `scraper/live_search.py`: coordinates bounded collection, validates records
  with a tech-product model, infers categories from collected titles, and saves
  using `tech_scraper.upload_to_supabase()` without terminal prompts.
- `local_search_api.search_response()`: collects first, invalidates the catalog
  cache after confirmed saves, and runs existing matching/filters on candidates.
- `SearchSection.jsx` and `SearchResults.jsx`: show loading, collection outcome,
  errors, source links, and observation timestamps.

Keep the same local API/frontend startup commands. Restart the Python API after
updating. Confirm `curl_cffi==0.13.0` from scraper/requirements.txt is installed in
the SAME Python environment that runs local_search_api.py. Discovery deliberately
reports a missing dependency instead of silently switching to a different HTTP
client. The response contains a specific failure_code when discovery fails.
Confirm the
Supabase products table already has description/image_url, as used by the current
catalog search. No migration or new cloud account is introduced by this feature.

Explicit Apple chip/family constraints (e.g. MacBook Air M5) are enforced against
the selected listing title before fuzzy matching AND after AI fallback. M4 or
unknown-chip listings cannot satisfy M5. Memory in the title takes precedence
over generic descriptions that mention other configurations.

Discovery combines the original keyword search, two additional results pages,
and (for MacBooks without a specified screen size) 13-inch/15-inch searches.
This addresses search HTML that exposes just one listing. Up to three secondary
searches run concurrently; duplicate product IDs are removed before collection.
Alternate searches discover candidates only: original chip, RAM and budget
filters still determine which cards appear. Multiple results are not guaranteed
when the retailer exposes only one compatible product or blocks collection.

The flow is synchronous and limited to eight distinct product candidates, with
request timeouts and a scheduling budget of 55 seconds for collection. Timeouts
are not a hard wall-clock guarantee; optional Ollama processing can add up to 90 seconds.
One collector runs at a time per API process; a concurrent request receives
stored catalog results with a busy notice. The original request remains the
source for RAM/budget checks even when budget words are removed for discovery.

Best Buy and Walmart discovery are implemented. Their adapters must be adjusted
if retailer markup changes. Blocked pages and unexpected layouts are failures,
not fabricated listings; the collector does not try to bypass retailer
verification. Existing product extraction and fuzzy matching retain their
limitations; this change does not guarantee exact specification matching or
that a source price remains available. A browser-rendered search adapter,
durable jobs and additional retailers are separate extensions.

Offline verification:

```bash
python -m pytest -q scraper/tests
npm run build
```

The tests mock retailer and database requests; they never upload sample prices.

## Tailwind setup

- `tailwind.config.js` scans `index.html` and files in `src/`.
- `postcss.config.js` connects Tailwind to Vite's CSS processing.
- `src/index.css` loads Tailwind's base, component, and utility layers.
- `tailwind.config.js` defines the `animate-fade-in` and `animate-fade-up`
  utilities used by the starter page.

The current page is a minimal navy blue front page with the title “Shoppie”.
