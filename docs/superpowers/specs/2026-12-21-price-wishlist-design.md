# Price Wishlist (Android) — Design

Status: awaiting approval. Date: 2026-12-21.

## Intent
A personal Android app. The owner keeps a wishlist of products from Amazon, Flipkart and Myntra
(more sites later) and gets a notification when a product hits its lowest recorded price or a target price.
Own use only; installed by sideloaded APK on several of the owner's phones. No paid services.

## Goals
- Add products by searching the three sites inside the app, or by pasting/sharing a product link.
- Check every wishlist item's price roughly once or twice a day in the background.
- Store price history per item; show current price, lowest price, and a small history chart.
- Notify on: (a) new all-time-low price in recorded history, (b) price at or below a user-set target.
- Adding a new site = adding one small "site plug-in"; no changes elsewhere.

## Non-goals
- No server, no accounts, no sync between phones (each phone keeps its own list; export/import button covers copying a list).
- No Play Store release, no multi-user support, no coupons/offers tracking.
- No guarantee of exact-time alerts (Android may delay background work).

## Anti-goals (failure even if it "works")
- Silently showing a wrong price (e.g. a different size/variant, or a stale value) without telling the user.
- Alerting on a bogus "lowest" because the first reading was a parse error.
- Needing any paid subscription.

## Constraints
- Prices come from reading the shops' own web pages from the phone (no public price APIs exist). Sites may change or block; plug-ins can break and need fixing.
- Search is the most fragile part. Paste/share-link always works as the fallback.
- "Lowest" only means lowest since the item was added; history starts at zero.
- Android SDK is not installed in the dev container. Build path: try installing SDK locally; otherwise a GitHub Actions workflow builds the APK for download.

## Approaches considered
- A. Phone-only (chosen by the owner): fetch from the phone, local DB, local notifications. No cost, least blocking (home IP). Fragile to site changes.
- B. Phone + paid scraping service: sturdier, but monthly cost. Rejected (no paid subscription).
- C. Phone + own server scraper: most work, most likely blocked. Rejected.
- Multi-phone: independent phones (chosen) vs Firebase sync (rejected for now; can be added later).

## Design (calls marked "builder's call" were made by me, not agreed with the owner)
- Platform: Kotlin, Jetpack Compose, Room (local DB), WorkManager (daily check), OkHttp (fetch), Jsoup (HTML parse). (builder's call)
- Site plug-in interface: `matches(url)`, `search(query) -> results`, `fetchPrice(url) -> price`. A shared reader first tries the page's structured product data (schema.org JSON-LD); a plug-in adds site-specific parsing only when needed. Registry list of plug-ins; adding a site = one new class + one line.
- Plug-ins shipped: Amazon (India amazon.in by default, builder's call), Flipkart, Myntra.
- Data: Item(id, title, url, site, imageUrl, targetPrice?, addedAt); PricePoint(itemId, price, currency, timestamp); a failed check is stored as a failure, not a price.
- Price check rules: ignore a reading if it fails to parse or differs wildly (>70% drop) from the previous one on first sight — mark it "needs verification" rather than alerting. (builder's call)
- Notifications: one per item per new low or target hit; no repeat unless price falls further.
- Screens: Wishlist (list with current/lowest price and trend), Add (search box across all sites + paste link; share-sheet receiver), Item detail (history chart, target price, open in browser/app), Settings (check frequency, export/import list).
- Export/import: JSON file via Android file picker.
- Distribution: signed release APK; the same signing key must be used on every phone/update (owner keeps the key).

## Left to the builder
Exact UI styling, chart library, retry/backoff timings, per-site parsing details, test fixtures (saved sample pages per site).

## Testing
Unit tests for plug-in parsing against saved sample pages, price-check/alert rules, and Room queries. A manual check on a real phone is needed for background work and notifications.
