# Price Wishlist Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A sideloadable Android app that tracks Amazon/Flipkart/Myntra wishlist prices from the phone and notifies on a new lowest price or target price.

**Architecture:** Single-module Kotlin app. A `SitePlugin` interface (search, price fetch, URL match) with a shared JSON-LD reader; plugins registered in a `SiteRegistry`. Room stores items and price history; a WorkManager periodic worker fetches prices, applies pure `PriceRules`, and posts local notifications. Compose UI on top.

**Tech Stack:** Kotlin, Jetpack Compose, Room, WorkManager, OkHttp, Jsoup, kotlinx.serialization, JUnit4 (+ Robolectric for Room/worker tests). Package `com.pricewishlist`. Gradle (wrapper), GitHub Actions for APK builds.

**Spec:** `docs/superpowers/specs/2026-12-21-price-wishlist-design.md`

## Global Constraints

- No server, no accounts, no sync between phones; no paid services.
- Sites at launch: Amazon (amazon.in default), Flipkart, Myntra. Adding a site = one new plugin class + one line in `SiteRegistry`.
- Notify on (a) new all-time low in recorded history, (b) price <= target. One notification per item per new low/target hit; no repeat unless price falls further.
- A failed check is stored as a failure, never as a price.
- A first reading dropping >70% vs the previous one is marked "needs verification", no alert.
- Background check once or twice a day (WorkManager periodic); exact timing not guaranteed.
- Export/import wishlist as JSON via the Android file picker.
- Release APK signed with one owner-held key reused on all phones/updates.
- Tests parse saved sample pages in `app/src/test/resources/samples/`, never the live web.

## Review Focus

- Product page with no price (out of stock / variant needs selection): store a failure, do not alert, show "price unavailable".
- Price equals the existing low, or returns to a past low after rising: no alert (only strictly lower alerts).
- Target already met when the item is added or target is edited: alert once, not on every check.
- Price text formats ("₹1,299.00", "Rs. 1299", "1,299"): parse to the same number (Task 3 + site tasks).
- Short/redirect links (amzn.to, dl.flipkart.com) and tracking query strings: resolve and normalise; the same product added twice is rejected as a duplicate.
- Offline / HTTP 4xx-5xx / bot-check page: failure recorded, worker returns success so it is not retried aggressively.

---

### Task 1: Project scaffold and APK build workflow

**Files:**
- Create: `settings.gradle.kts`, `build.gradle.kts`, `gradle/libs.versions.toml`, `app/build.gradle.kts`, `app/src/main/AndroidManifest.xml`, `app/src/main/java/com/pricewishlist/MainActivity.kt`, `.github/workflows/build-apk.yml`
- Modify: `.gitignore` (add `build/`, `.gradle/`, `local.properties`, `*.jks`)

**Interfaces:**
- Produces: buildable app module `:app`, minSdk 26, targetSdk 35, Compose enabled, a `release` signingConfig reading `KEYSTORE_PATH`, `KEYSTORE_PASSWORD`, `KEY_ALIAS`, `KEY_PASSWORD` from env (falls back to debug signing when unset).

- [ ] **Step 1: Generate Gradle wrapper and the project files above (empty Compose activity showing "Price Wishlist"). Look up current library versions with Context7 before pinning them in `libs.versions.toml`.**
- [ ] **Step 2: Workflow `build-apk.yml`:** on push and manual dispatch, JDK 17, `./gradlew testDebugUnitTest assembleRelease`, upload `app-release.apk` as an artifact; signing values come from repo secrets when present.
- [ ] **Step 3: Verify** `./gradlew assembleDebug` succeeds (locally if the Android SDK can be installed here, otherwise confirm the Actions run is green after pushing).
- [ ] **Step 4: Commit** `chore: scaffold android project and apk workflow`

### Task 2: Data layer (Room)

**Files:**
- Create: `data/Item.kt`, `data/PricePoint.kt`, `data/Daos.kt`, `data/AppDatabase.kt` (under `app/src/main/java/com/pricewishlist/data/`)
- Test: `app/src/test/java/com/pricewishlist/data/DaoTest.kt`

**Interfaces:**
- Produces: `Item(id: Long, title: String, url: String, site: String, imageUrl: String?, targetPrice: Double?, needsVerification: Boolean, lastAlertedPrice: Double?, addedAt: Long)`; `PricePoint(id: Long, itemId: Long, price: Double?, currency: String, timestamp: Long, error: String?)` (`price == null` means failed check); `ItemDao`: `observeAll(): Flow<List<Item>>`, `insert(Item): Long` (unique index on `url`, returns -1 on duplicate), `update(Item)`, `delete(Item)`; `PriceDao`: `insert(PricePoint)`, `history(itemId): Flow<List<PricePoint>>`, `lowest(itemId): Double?` (ignores failures), `lastSuccessful(itemId): PricePoint?`.

- [ ] **Step 1: Failing tests** in `DaoTest`: `duplicateUrlInsertReturnsMinusOne`, `lowestIgnoresFailedChecks` (points 500, null, 450 → 450.0), `lastSuccessfulSkipsFailures`.
- [ ] **Step 2: Run** `./gradlew testDebugUnitTest --tests '*DaoTest'` → FAIL (classes missing).
- [ ] **Step 3: Implement** entities/DAOs/`AppDatabase` above.
- [ ] **Step 4: Run** → PASS. 
- [ ] **Step 5: Commit** `feat: room data layer`

### Task 3: PriceRules and price parsing (pure logic)

**Files:**
- Create: `domain/PriceRules.kt`, `domain/PriceParser.kt`
- Test: `app/src/test/java/com/pricewishlist/domain/PriceRulesTest.kt`, `PriceParserTest.kt`

**Interfaces:**
- Produces: `sealed interface Decision { object None; object NeedsVerification; data class NewLow(val price: Double); data class TargetHit(val price: Double) }`; `fun decide(newPrice: Double, previous: Double?, lowest: Double?, target: Double?, lastAlerted: Double?): Decision`; `fun parsePrice(text: String): Double?`.

- [ ] **Step 1: Failing tests:** `decide`: first-ever reading → None (no history to beat); 1000→900 with lowest 1000 → NewLow(900); 900 again → None; rise to 1100 then back to 900 → None; 900→500 (drop >70% vs previous 1000... use 1000→250) → NeedsVerification; price 800 with target 800 and lastAlerted null → TargetHit; same again with lastAlerted 800 → None; price lower than lastAlerted → alert again. `parsePrice`: "₹1,299.00"→1299.0, "Rs. 1299"→1299.0, "1,299"→1299.0, "Currently unavailable"→null, ""→null.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** signatures above (NewLow takes precedence over TargetHit when both). **Step 4: Run** → PASS. **Step 5: Commit** `feat: price rules and parser`

### Task 4: SitePlugin interface, registry, JSON-LD reader, fetcher

**Files:**
- Create: `sites/SitePlugin.kt`, `sites/SiteRegistry.kt`, `sites/JsonLdReader.kt`, `sites/Fetcher.kt`
- Test: `sites/JsonLdReaderTest.kt`, `sites/SiteRegistryTest.kt`; sample `samples/jsonld_product.html`

**Interfaces:**
- Produces: `data class SearchResult(title: String, url: String, imageUrl: String?, price: Double?)`; `data class PriceResult(price: Double?, currency: String, title: String?, imageUrl: String?, error: String?)`; `interface SitePlugin { val id: String; val displayName: String; fun matches(url: String): Boolean; fun normalizeUrl(url: String): String; suspend fun search(query: String): List<SearchResult>; suspend fun fetchPrice(url: String): PriceResult }`; `object SiteRegistry { val plugins: List<SitePlugin>; fun forUrl(url: String): SitePlugin? }`; `interface Fetcher { suspend fun get(url: String): String }` (OkHttp impl follows redirects, desktop-browser User-Agent, 15s timeouts, throws `FetchException` on non-2xx or bot-check page); `fun readJsonLdProduct(html: String): PriceResult?` (schema.org Product → offers.price / lowPrice, handles array and `@graph`; no price → `PriceResult(price=null, error="price unavailable")`).

- [ ] **Step 1: Failing tests:** `readsPriceFromOffer`, `readsLowPriceFromAggregateOffer`, `readsProductInsideGraph`, `missingOfferGivesPriceUnavailable`, `noJsonLdReturnsNull`; registry test `unknownHostReturnsNull`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS. **Step 5: Commit** `feat: site plugin framework and json-ld reader`

### Task 5: Amazon plugin

**Files:**
- Create: `sites/AmazonPlugin.kt` ; Test: `sites/AmazonPluginTest.kt`; samples `samples/amazon_product.html`, `amazon_search.html`, `amazon_nostock.html` (capture real pages once, saved by hand)

**Interfaces:**
- Consumes: `SitePlugin`, `Fetcher`, `readJsonLdProduct`, `parsePrice`. Constructor `AmazonPlugin(fetcher: Fetcher)`.
- Produces: `id="amazon"`; `matches` for amazon.in/.com and `amzn.to`/`amzn.in`; `normalizeUrl` reduces to `https://www.amazon.in/dp/<ASIN>`; search URL `https://www.amazon.in/s?k=<query>`.

- [ ] **Step 1: Failing tests:** `normalizeStripsTrackingAndKeepsAsin`, `parsesPriceFromProductPage` (expected values from the saved sample), `parsesSearchResults` (≥1 result with title/url/price), `noStockGivesPriceUnavailable`, `matchesShortLinks`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** (CSS selectors for `.a-price .a-offscreen` and `#productTitle`, JSON-LD first where present; search results from `div[data-component-type=s-search-result]`). **Step 4: Run** → PASS. **Step 5: Commit** `feat: amazon plugin`

### Task 6: Flipkart plugin

Same shape as Task 5. **Files:** `sites/FlipkartPlugin.kt`, `FlipkartPluginTest.kt`, samples `flipkart_product.html`, `flipkart_search.html`. **Interfaces:** `FlipkartPlugin(fetcher)`, `id="flipkart"`, matches `flipkart.com` and `dl.flipkart.com`; `normalizeUrl` keeps path and the `pid` query param only; search `https://www.flipkart.com/search?q=<query>`.
- [ ] **Steps 1–5:** failing tests (`normalizeKeepsPidOnly`, `parsesPriceFromProductPage`, `parsesSearchResults`, `noPriceGivesUnavailable`) → run FAIL → implement (JSON-LD first, DOM fallback) → run PASS → commit `feat: flipkart plugin`

### Task 7: Myntra plugin

Same shape. **Files:** `sites/MyntraPlugin.kt`, `MyntraPluginTest.kt`, samples `myntra_product.html`, `myntra_search.html`. **Interfaces:** `MyntraPlugin(fetcher)`, `id="myntra"`, matches `myntra.com`; Myntra pages embed state JSON (`window.__myx`), so read price from JSON-LD first and that script as fallback; search `https://www.myntra.com/<query-with-hyphens>`.
- [ ] **Steps 1–5:** failing tests (`parsesPriceFromProductPage`, `parsesSearchResults`, `noPriceGivesUnavailable`, `normalizeStripsQuery`) → FAIL → implement → PASS → commit `feat: myntra plugin`

### Task 8: Repository, price-check worker, notifications

**Files:**
- Create: `data/WishlistRepository.kt`, `work/PriceCheckWorker.kt`, `work/Scheduler.kt`, `notify/Notifier.kt`
- Test: `work/PriceCheckWorkerTest.kt` (Robolectric + fake `SitePlugin`, in-memory DB, fake `Notifier`)

**Interfaces:**
- Consumes: DAOs (Task 2), `decide` (Task 3), `SiteRegistry` (Task 4).
- Produces: `WishlistRepository(db, registry)`: `addFromUrl(url: String): AddResult` (`Added(id) | Duplicate | UnsupportedSite | Failed(msg)` — normalises, rejects duplicates, records the first price point), `addFromSearch(r: SearchResult, site: String)`, `setTarget(itemId: Long, target: Double?)`, `checkAll(): Unit`; `interface Notifier { fun priceAlert(item: Item, decision: Decision) }`; `PriceCheckWorker` always returns `Result.success()`; `Scheduler.schedule(context, hours: Int)` (12 or 24, unique periodic work, requires network).

- [ ] **Step 1: Failing tests:** `newLowStoresPointAndNotifiesOnce`, `failureStoresErrorPointAndDoesNotNotify`, `needsVerificationSetsFlagNoAlert`, `targetAlreadyMetOnAddAlertsOnce`, `offlineFetchExceptionIsRecordedAsFailure`, `duplicateUrlReturnsDuplicate`, `shortLinkAndFullLinkAreSameItem`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement**; notification channel "Price alerts", tap opens item detail. **Step 4: Run** → PASS. **Step 5: Commit** `feat: price check worker and alerts`

### Task 9: UI — wishlist, add/search/share, detail, settings

**Files:**
- Create: `ui/WishlistScreen.kt`, `ui/AddScreen.kt`, `ui/DetailScreen.kt`, `ui/SettingsScreen.kt`, `ui/PriceChart.kt`, `ui/AppNav.kt`, `ui/WishlistViewModel.kt`
- Modify: `MainActivity.kt` (nav host, request POST_NOTIFICATIONS on Android 13+, call `Scheduler.schedule`), `AndroidManifest.xml` (INTERNET, POST_NOTIFICATIONS, `ACTION_SEND text/plain` intent filter)
- Test: `ui/WishlistViewModelTest.kt`

**Interfaces:**
- Consumes: `WishlistRepository` (Task 8).
- Produces: `WishlistViewModel`: `items: StateFlow<List<ItemRow>>` where `ItemRow(item, current: Double?, lowest: Double?, trend: Trend)`; `search(query): Flow<SearchState>` (queries all plugins in parallel; one site failing shows its error, others still show); `add(...)`, `setTarget(...)`, `delete(...)`.

- [ ] **Step 1: Failing tests:** `itemRowShowsCurrentAndLowest`, `oneSiteFailingDoesNotHideOthersInSearch`, `failedLatestCheckShowsPriceUnavailable`, `sharedTextWithUrlPrefillsAddScreen`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** screens per spec (list with current/lowest/trend; Add = search box + paste field; detail = chart via Canvas, target field, "open in browser"; settings = frequency 12h/24h, export/import buttons). **Step 4: Run** → PASS. **Step 5: Commit** `feat: compose ui`

### Task 10: Export / import

**Files:**
- Create: `data/WishlistBackup.kt`; Test: `data/WishlistBackupTest.kt`; wire buttons in `SettingsScreen.kt` using `ActivityResultContracts.CreateDocument/OpenDocument`.

**Interfaces:**
- Produces: `fun export(items: List<Item>, history: Map<Long, List<PricePoint>>): String` (JSON with `version: 1`); `suspend fun import(json: String, repo: WishlistRepository): ImportResult(added: Int, skippedDuplicates: Int)`; malformed JSON or unknown version throws `BackupFormatException`.

- [ ] **Step 1: Failing tests:** `roundTripPreservesItemsTargetsAndHistory`, `importSkipsExistingUrls`, `malformedJsonThrowsBackupFormatException`, `futureVersionRejected`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** (kotlinx.serialization). **Step 4: Run** → PASS. **Step 5: Commit** `feat: export and import`

### Task 11: Release signing and install notes

**Files:**
- Create: `README.md` (build, signing, install)
- Modify: `.github/workflows/build-apk.yml` (decode keystore from `KEYSTORE_BASE64` secret)

- [ ] **Step 1:** README: how to create the keystore once (`keytool -genkeypair ...`), store it plus the four secrets, download the APK artifact, enable "install unknown apps", install on each phone; warn that losing the key means uninstalling the app on every phone to update.
- [ ] **Step 2: Verify** a workflow run on the branch produces `app-release.apk`; install on a real phone and manually check: add by link, add by search on each site, forced check (`adb shell cmd jobscheduler run` or a debug "Check now" button in Settings), notification appears.
- [ ] **Step 3: Commit** `docs: release and install guide`

## Self-review notes
- Spec coverage: search+paste+share (T5–7, 9), daily check (T8), history+chart (T2, 9), alerts (T3, 8), plug-in extensibility (T4), export/import (T10), APK/signing (T1, 11), failure-not-price rule (T2, 8).
- Manual-only verification: background scheduling timing and real notifications (T11 step 2). Site plugin tests depend on hand-captured sample pages; live pages may differ, which is the expected maintenance cost.
