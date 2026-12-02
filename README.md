# Shoppie — AIM project submission

Shoppie helps shoppers compare product listings from Best Buy and Walmart.
Describe what you want, compare eligible offers, and refine a search without
starting over. Results combine live observations with matching stored listings
and distinguish their freshness. The featured offer includes a matching reason.

## Quick start for Ali / submission reviewers

**Build one Docker image from the repository root.** No local Python, Node,
Ollama, SQLite setup or database migration is required. Docker must be running.
The image contains the built website, Python API, and cached SBERT model. It
runs as a non-root user and exposes **container port 8080**.

```bash
docker build -t shoppie:submission .
docker run --rm --init --name shoppie-demo \
  --env-file ./scraper/.env \
  -p 127.0.0.1:8080:8080 \
  shoppie:submission
```

Open **http://localhost:8080**. Leave the container running; stop with Ctrl+C
or `docker stop shoppie-demo`. If port 8080 is occupied, publish
`-p 127.0.0.1:8081:8080` instead and visit port 8081. The loopback binding is
intentional: this is a presentation demo, not a hardened public deployment.

### ML is required for this presentation image

Startup loads the real cached MiniLM model before announcing readiness. Every
valid search/refinement and retailer-box search encodes its query, then assigns
semantic and blended relevance scores to every returned match, including single
results. Query encoding is reused for batch product scoring. Hard requirements
and the existing keyword relevance gate remain unchanged: the model cannot
resurrect an incompatible listing. The highlighted recommendation is updated
after scoring and preserves price/condition priorities.

The UI displays a compact numeric Match score on scored cards, with the scoring
method and limitation in a hover tooltip rather than a developer-status banner.
These are ranking values, not confidence percentages. `collection.ml` in API
responses preserves per-search MiniLM/Ollama usage for inspection by reviewers.
With no eligible results, that metadata records query encoding without ranking.
Missing weights or inference errors fail clearly in required mode instead of
presenting keyword-only output as a successful ML demonstration. Category
browsing, invalid input and health checks are not ML searches.

To compare against keyword-only behavior, explicitly set both
`SHOPPIE_REQUIRE_SBERT=0` and `SHOPPIE_ENABLE_SBERT=0`. Keep both at `1` for the
judges. Required mode does not require Ollama; its optional service is described
below. Do not set Ollama to run on every query solely to make the demo look AI:
query expansion is only useful on its fallback path.

### Private environment variables — mentor must provide these to Ali

Create `scraper/.env` from `scraper/.env.example`, or use the reviewer's runtime
secret manager. Share actual values privately, never in Git, public chat,
frontend variables, Docker build arguments or the image itself:

```dotenv
SUPABASE_URL=https://YOUR_PROJECT_REF.supabase.co
SUPABASE_SECRET_KEY=YOUR_BACKEND_SECRET_KEY
```

Use the existing demonstration project and its `public.products` table. This
backend expects a modern `sb_secret_...` key and needs read, insert and update
access. Live searches can upsert observations but do not delete catalog rows.
The connection check below proves read access only. Do not rerun
`sql/schema.sql` against the populated table. New database setup, if needed,
must be reviewed separately using `sql/PRODUCTS.md` and the inspection scripts.

The build context allowlist in `.dockerignore` excludes real `.env` files, Git
history, local databases, page captures, environments and dependencies.

| Variable | Docker default | Purpose |
| --- | --- | --- |
| `SUPABASE_URL` | Required | Project API root without `/rest/v1`, not dashboard URL |
| `SUPABASE_SECRET_KEY` | Required | Private backend access to the existing products table |
| `SHOPPIE_HOST` | `0.0.0.0` | Internal listening address; keep this value in Docker |
| `PORT` | `8080` | Internal port; changing it also requires changing the port mapping |
| `SHOPPIE_STATIC_DIR` | `/app/dist` | Compiled frontend directory |
| `SHOPPIE_ENABLE_SBERT` | `1` | Set to `0` for keyword-only comparison |
| `SHOPPIE_REQUIRE_SBERT` | `1` | Fail clearly if ML is unavailable; also set this to `0` for keyword-only comparison |
| `SHOPPIE_ENABLE_OLLAMA` | `0` | Optional expansion is disabled for this demo image |
| `OLLAMA_URL` | Localhost URL | Only relevant for a separately hosted optional Ollama server |
| `SHOPPIE_BROWSER_CHANNEL` | `chromium` | Bundled browser used by the CLI fallback; local default is `chrome` |
| `PLAYWRIGHT_BROWSERS_PATH` | `/opt/shoppie-browsers` | Shared location of build-installed browser binaries |

Outside Docker, existing API defaults remain `127.0.0.1:8001`, with the frontend
served by Vite. Inside Docker, localhost does not mean the presenter's laptop.
If enabling Ollama, supply a reachable URL and the configured model separately;
it is not part of the required submission path.

### Build and network requirements

- Build requires internet access to base images, npm/Python registries and the
  public `sentence-transformers/all-MiniLM-L6-v2` model. No Hugging Face token is
  required. Dependencies and weights are large: build and rehearse in advance.
- MiniLM is downloaded and exercised during image build, cached in
  `/opt/shoppie-models`, and read locally during searches. Download failure fails
  the build instead of postponing it until the presentation.
- The image installs CPU-only PyTorch, avoiding unnecessary NVIDIA/CUDA packages.
- Runtime requires internet for Supabase and live retailer requests. Retailer
  markup, blocking and inventory remain external dependencies. Stored results
  may supplement failed live searches but still need Supabase connectivity.
- Bundled Chromium and its system libraries are included for the separate CLI's
  safe browser fallback. `SHOPPIE_BROWSER_CHANNEL=chromium` selects that browser
  inside Docker; ordinary local development still uses installed Chrome.
  This does not change web live search into a browser agent: Best Buy/Walmart
  web discovery still uses HTTP/search cards and exact-offer validation.
- Ollama is not running in the single image. SBERT works without it. To showcase
  both models, use the optional Ollama service below or an approved external
  Ollama endpoint. Ollama does not run on every search.

Optional Compose shortcut (same image and runtime file):

```bash
docker compose up --build
docker compose down
```

Ali can ignore Compose and use the single-image commands above.

### Full ML demonstration: add Ollama

Ollama expands query terms only when ordinary matching needs a fallback. MiniLM
is the semantic reranker, not a text-generation model; Ollama does not invent
specifications or generate Shoppie's recommendation explanation.

The optional overlay starts Ollama on an internal Docker network, keeps its
weights in a named volume, and points the app at `http://ollama:11434/api/chat`.
No Ollama port is published to your LAN. CPU inference needs no GPU setup but
uses extra RAM, disk and time, especially in Docker Desktop.

```bash
# Stop the single-image demo first if it is already using port 8080.
docker compose -f compose.yaml -f compose.ollama.yaml up -d --build
docker compose -f compose.yaml -f compose.ollama.yaml exec ollama ollama pull qwen2.5-coder:1.5b
# If Ollama is still starting, wait for its logs and retry the pull.
docker compose -f compose.yaml -f compose.ollama.yaml exec ollama ollama list

# Actual app query expansion; no database writes.
docker compose -f compose.yaml -f compose.ollama.yaml exec shoppie python -c 'from local_search_api import interpret_query; print(interpret_query("portable computer for campus"))'
```

After pulling the model, open http://localhost:8080. API `collection.ml` reports
whether each model was used, not merely enabled. Every valid main,
refinement and retailer search encodes its query with MiniLM; all returned
listings receive semantic and hybrid scores, including single and cheap results.
Cheapest ordering and condition preferences take priority over semantic scores.
With zero matches the UI reports query encoding only, not a fabricated ranking.
Ollama needs the fallback path. Direct smoke tests show availability; per-search
status shows real pipeline use. CPU inference may exceed the current 90-second
Ollama timeout; test a small demonstration query before the event.

Stop with `docker compose -f compose.yaml -f compose.ollama.yaml down`. Do not
add `--volumes` unless intentionally deleting downloaded models. Initial pull
needs internet; cached inference does not, but retailers and Supabase still do.
The overlay uses official `ollama/ollama:latest`; record its image digest after
validation if Ali needs the identical Ollama version.

**Tell Ali:** the single image is sufficient for the main demo and MiniLM.
Ollama additionally needs this overlay/model pull, or an external service.
Confirm this extra service is allowed: a flag alone cannot start an LLM server.

## Validation checklist

### Checks completed December 2, 2026

The image was built and run on Docker Desktop (Linux ARM64). Real MiniLM
inference passed with networking disabled for multiple, single, cheap and empty
result scenarios using synthetic candidates; bundled Chromium also launched
offline. A real `24 inch monitors` API request returned HTTP 200, successful
MiniLM query encoding/scoring, 13 combined live/stored matches, and two confirmed
live saves (one per retailer) in approximately 15 seconds. These counts and
latency are an observation, not a promise for subsequent requests. No credentials
were embedded in the image. The updated regression suite passed **537 Python tests**
and **25 frontend tests**. These include non-tech attribute parsing/filtering,
refinement conflicts, per-listing freshness, and preservation of ML ranking.
The rebuilt image also passed isolated HTTP and desktop/mobile Chromium checks
for LEGO and mug filtering, with real MiniLM inference and synthetic listings.
Those checks required no retailer access, Supabase credentials or database writes.
AMD64 and the optional Ollama service still need their own
runtime validation; Ollama availability must not be inferred from MiniLM success.

After starting the container, in another terminal:

```bash
# Liveness only; does not prove database/retailer availability.
curl -fsS http://localhost:8080/api/health

# Read-only Supabase connectivity check.
docker exec shoppie-demo python -m scraper.main --check-db

# Actual cached-model inference; no database writes.
docker exec shoppie-demo python -c 'from normalizer.embeddings import semantic_score; print(semantic_score("portable laptop", {"title": "Ultraportable notebook"}))'

docker logs --tail 80 shoppie-demo
```

Expected: health reports `{"status":"ok"}`, the database check says
`DB CHECK OK`, and model inference returns a finite similarity score.
Also load `/discover` directly and refresh it to check frontend routing.
Do not print container environment variables or include secret values in logs.

The included browser can be checked without retailer access or writes:

```bash
docker exec shoppie-demo python -c 'from playwright.sync_api import sync_playwright; p=sync_playwright().start(); b=p.chromium.launch(channel="chromium", headless=True); page=b.new_page(); page.set_content("<title>Browser ready</title>"); print(page.title()); b.close(); p.stop()'
```

For a real CLI browser request, execute `python -m scraper.main --browser --url
'REAL_SUPPORTED_PRODUCT_URL'` in the container. Omit `--save` unless intending
a database write. Browser installation cannot guarantee retailer acceptance.

### Presentation walkthrough (live searches may write to Supabase)

1. Search `24 inch monitors`. Inspect retailer groups, prices and collection
   details identifying live/recently verified/stored results. Allow time for
   retailer requests; they may take tens of seconds.
2. Refine with `at least 160Hz`, then `under $200`. Check active requirements
   and exclusions. Unknown or conflicting specifications are not guessed.
3. Change to `under $300`, or say `remove budget`. New constraints replace the
   prior field by default; explicit intersection is also supported.
4. Open a result to inspect its description, matching reason and retailer link.
5. Open Discover, choose a represented category and return to the saved search.

A real search verifies write access separately from the read-only database
check. A zero-result search is not automatically a crash: inspect requirements
and collection messages. Have timestamped stored examples or a recording as
backup, but never represent these as current live observations.

### Non-tech search and price-freshness checks

- `LEGO sets with at least 500 pieces under $60`: piece count is a separate
  requirement, not a $500 minimum price. `legos` is accepted as an alias.
- `16oz ceramic mugs set of 4 under $40`: capacity, material and pack size are
  checked together with price. `500ml`, `0.5 liters`, and US fluid-ounce/`oz`
  quantities are supported; volumes are converted to milliliters for comparison.
- Refine using `at least 800 pieces`, `12oz`, `glass`, or `pack of 6` to replace
  the corresponding attribute. `remove capacity`, `remove material`,
  `remove pack size`, and `remove piece count` clear individual filters.
- Missing or ambiguous evidence is excluded when an attribute is required.
  Explicit labels such as `Capacity: 16oz` in a description can provide evidence;
  compatibility prose and suggested-item descriptions cannot. This is bounded
  attribute parsing, not unrestricted language understanding.
- Each product card, including the featured offer and Discover cards, displays
  **Checked live**, **Reused verified price**, or **Stored price**, plus the
  observation's local date/time. A recent timestamp by itself never earns a
  live label. Missing, invalid, timezone-free or significantly future-dated times
  show **Check time unavailable**. These labels are not stock/delivery guarantees.

### Troubleshooting

- **Docker missing / daemon unavailable:** install and start Docker Desktop;
  check `docker version` and `docker compose version`.
- **Missing configuration / invalid URL:** use the private runtime file and
  `https://<project-ref>.supabase.co`, not a dashboard or Postgres connection URL.
- **Database rejection:** owner checks project status, table access and key.
  Never share the secret in a screenshot or public channel.
- **Build download failure:** check registry/model network access and retry.
- **No live matches:** inspect collection messages. Docker does not bypass bot
  checks or repair missing retailer data. No inventory availability is promised.
- **SBERT unavailable warning:** run the model check above. Keyword fallback
  keeps search usable but does not demonstrate successful ML inference.
- **Ollama connection/model error:** start the overlay, complete the model pull,
  and verify `ollama list`. The model isn't bundled into the app image.
- **Retailer blocked:** use eligible stored results as a clearly labeled
  fallback. Never bypass CAPTCHAs or portray stored results as a live scrape.

## Capabilities and limitations

- **Search and follow-ups:** structured parsing of recognized product types,
  brands, retailer, condition, budget, model, RAM, storage, screen size and refresh
  rate, plus piece counts, drinkware capacity/material and pack size. Conflicting
  requirements return a validation message. This is not
  unrestricted conversational reasoning.
- **Two live retailers:** Best Buy detail pages with exact-product search-card
  recovery after transport failure; Walmart search-card collection with bounded
  detail supplementation. Matched stored rows can supplement live observations.
  Narrow price refinements may reuse recent verified results rather than scrape.
- **Hybrid ML relevance:** after eligibility/keyword checks, enabled SBERT
  blends 65% keyword score with 35% clipped MiniLM cosine similarity. Condition
  priority can affect final order; explicit cheap searches retain price ranking.
  Pretrained ML cannot repair unknown specs, add missing listings or guarantee
  equivalent products. Every valid search uses query encoding; category browsing
  is not a search. Explicit cheapest order remains price-first with ML tie-breaks.
- **Featured offer:** highlights the first eligible result with a factual or
  rule-based reason across categories, not just electronics. Reasons combine
  search relevance, known prices, budget headroom and listed condition. When
  available, listing evidence adds building-set piece counts, mug capacity,
  material/pack size, device memory/storage, or display specifications.
  Lower-priced alternatives are identified as alternatives, not necessarily
  identical products. Unknown or ambiguous attributes are omitted, not inferred
  from the user's request. MiniLM ranks text relevance for all these categories;
  these factual summaries are not explanations of its internal model weights.
  This is not a separately trained purchase model, a quality/authenticity
  assessment, or a calibrated probability that the shopper should buy a product.
- **Discover:** stored category browsing, diversified budget/recent-observation
  collections, retailer searches, product previews, and retailer comparison
  prices when explicitly available. Recent observations are not release dates.
- **No historical forecasting:** the products table stores latest observations
  per exact URL, not price history. No Buy/Wait prediction, learned market-trend
  model or guaranteed lowest-price-across-the-web feature is implemented.
- **No checkout or public-service guarantee:** users visit retailers to buy.
  The demo is not hardened for arbitrary traffic or many concurrent searches.

## Tools and files

| Area | Tools / code | Purpose |
| --- | --- | --- |
| Website | React, Vite, Tailwind; `src/`, `public/` | Search, cards, product previews, categories and navigation. Node builds static assets and is not required at runtime. |
| Backend | Python standard-library HTTP server; `local_search_api.py` | Coordinates search, filtering, ranking, database reads and recommendation reasons. This is not FastAPI. |
| Static serving | `web_static.py` | Serves only built `dist/` files and frontend routes alongside the API; no production Vite proxy required. |
| Collection | BeautifulSoup, curl_cffi, Requests; `scraper/live_search.py`, retailer adapters | Fetch public data, extract listing-specific fields, validate and save eligible observations. |
| Requirements | `scraper/refinement.py`, `search_intent.py`, `categories.py` | Keep product identity, numeric constraints, categories and follow-ups separate from similarity scoring. |
| Semantic ranking | Sentence Transformers / PyTorch; `normalizer/embeddings.py` | CPU MiniLM embeddings measure textual relevance. No custom model training or vector database is required. |
| Storage | Supabase PostgreSQL REST API; `scraper/config.py`, upload helpers, `sql/` | Shared latest observations. Credentials stay backend-only. |
| Packaging | Multi-stage Dockerfile, `.dockerignore`, optional Compose | One image packages frontend, API and cached model for the reviewer. |
| Tests | pytest `scraper/tests/`, Node `src/navigation.test.cjs` | Offline parser, requirement, collection, conversation and frontend contract regression checks. |

`db/` is the earlier SQLite exercise, not the website database. Historical
lesson documents/reliability reports are classroom material, not current Docker
instructions. `scraper/ai_scraper_agent.py` is a separate experiment, not the
web pipeline. Amazon/Target parser code does not imply live web discovery for
those retailers. The proposed team-trained purchase model is future work.

## Development without Docker

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
# Configure scraper/.env privately as above.
python local_search_api.py
```

In another terminal run `npm ci` then `npm run dev`. Vite proxies `/api` to
port 8001. Optional local SBERT requires caching the model once, then restarting:

```bash
python -c 'from sentence_transformers import SentenceTransformer; SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device="cpu")'
SHOPPIE_ENABLE_SBERT=1 python local_search_api.py
```

Offline checks:

```bash
python -m pytest -q scraper/tests
node --test src/navigation.test.cjs
npm run build
```

Use the scoped pytest command: standalone `normalizer/test_*.py` scripts run
actual model inference. Offline tests mock external services/model outputs and
do not prove live availability. Before Ali's validation, complete the container
smoke tests and share the final commit ID and runtime credentials privately.
