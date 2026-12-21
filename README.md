# Price Wishlist (Android)

A personal, sideloaded Android app. Put products on a wishlist and get a notification when a price hits a **new all-time low** (in the history the app has recorded) or drops to your **target price**. No server, no accounts, no paid services.

Package: `com.pricewishlist` · version 1.0.0 · min Android 8.0 (API 26).

## What it does

- Add an item by pasting a product link (short links such as `amzn.to` and tracking parameters are resolved/normalised; the same product twice is rejected) or by searching a site and picking a result.
- Checks prices in the background once or twice a day (WorkManager; exact timing is not guaranteed by Android) and via **Settings → Check now**.
- Notifies once per new low / target hit; no repeat unless the price falls further. Tapping a notification opens the item detail.
- A failed check (offline, HTTP error, bot-check page, no price on page) is stored as a failure, never as a price. A reading more than 70% below the previous price is marked "needs verification" and does not alert.
- Settings → Export / Import wishlist as JSON via the Android file picker.

Supported sites: **Amazon (amazon.in default), Flipkart, Myntra**.

## Honest limitations

- **Each phone keeps its own list.** There is no sync. Use Settings → Export on one phone and Import on another to copy a list.
- The three site plugins read the shops' **public web pages**. They can break whenever a site changes its markup, and shops may block or bot-check automated requests; such checks show as failed.
- Tests parse saved sample pages, never the live web. The **Amazon and Myntra fixtures are hand-written**; only **Flipkart's are real captures (2026-12-21)**. Amazon/Myntra behaviour against the live sites is therefore less proven.
- Release minification (R8) is off; it could not be tested on a device.

## Adding another site

1. Implement `SitePlugin` (`app/src/main/java/com/pricewishlist/sites/SitePlugin.kt`): `id`, `displayName`, `matches(url)`, `normalizeUrl(url)`, `search(query)`, `fetchPrice(url)`. `JsonLdReader` helps for pages that expose schema.org JSON-LD.
2. Add one line in `SiteRegistry.default(...)` (`sites/SiteRegistry.kt`).
3. Add a saved sample page under `app/src/test/resources/samples/` and a test that parses it.

## Build and test

```bash
export ANDROID_HOME=/path/to/android-sdk   # needs platform 35 and build-tools
./gradlew assembleDebug                    # app/build/outputs/apk/debug/
./gradlew testDebugUnitTest                # unit tests (Robolectric, no device needed)
./gradlew assembleRelease                  # app/build/outputs/apk/release/app-release.apk
```

Without signing env vars, `assembleRelease` falls back to the **debug** key (fine for trying it out, not for long-term use).

## Release signing (do this ONCE)

> **WARNING — keep the keystore safe forever.** Android only installs an update if it is signed with the same key as the installed app. If you lose the keystore, or generate a new one, phones will refuse to update the app and you must **uninstall it, which erases the local wishlist and price history on that phone**. Use **Settings → Export** first. Back the `.jks` file and its passwords up somewhere private (never in git; `*.jks`, `*.keystore` and `*.apk` are git-ignored).

1. Create the keystore:

   ```bash
   keytool -genkeypair -v -keystore price-wishlist-release.jks -alias pricewishlist \
     -keyalg RSA -keysize 4096 -validity 10000
   ```

2. Base64 it for GitHub:

   ```bash
   base64 -w0 price-wishlist-release.jks > keystore.b64            # Linux
   base64 -i price-wishlist-release.jks > keystore.b64             # macOS
   ```

3. In the GitHub repo: Settings → Secrets and variables → Actions → New repository secret. Set these four:

   | Secret | Value |
   |---|---|
   | `KEYSTORE_BASE64` | contents of `keystore.b64` |
   | `KEYSTORE_PASSWORD` | the keystore password you chose |
   | `KEY_ALIAS` | `pricewishlist` |
   | `KEY_PASSWORD` | the key password you chose |

   `keytool` creates PKCS12 keystores by default; for PKCS12, `KEY_PASSWORD` must equal `KEYSTORE_PASSWORD`.

   Delete `keystore.b64` afterwards. If `KEYSTORE_PATH` is set but a password/alias is missing, the build fails with a clear message. If `KEYSTORE_BASE64` is empty the workflow warns and produces a debug-signed APK.

## Get the APK and install it

1. GitHub → Actions → latest **Build APK** run → download the **price-wishlist-release-apk** artifact (a zip containing `app-release.apk`). Unzip it.
2. Send the same `app-release.apk` to each phone (cable, Drive, messaging, ...).
3. On each phone, allow "install unknown apps" for the app you open the file with (Settings → Apps → Special access → Install unknown apps; wording varies by maker).
4. Open the APK and install. Use the **same signed APK on every phone**; later versions install over it as updates as long as the key is unchanged (raise `versionCode` in `app/build.gradle.kts` for each new release).
5. If an earlier test APK is installed (debug-signed or from a different key), export your list, uninstall it, install this one, then import. Android refuses to install over an APK signed with a different key.

## First-run checklist on a real phone

This app has been verified by unit tests and builds only; it has **not** been run on a real device by its author. Please check:

- [ ] Install the APK.
- [ ] Allow notifications when asked.
- [ ] Settings → Battery → set the app to Unrestricted / disable auto-optimisation (Xiaomi, Oppo, Vivo, Realme and Samsung often kill background jobs for sideloaded apps).
- [ ] Add one item by pasting a product link from each site (Amazon, Flipkart, Myntra).
- [ ] Search each site and add a result.
- [ ] Save a target price at or above the current price → you are alerted immediately on **Save** (from `setTarget`); a later **Check now** will not alert again for the same price.
- [ ] Tap the notification while the app is open, and again while it is closed → the item detail opens.
- [ ] Settings → Export, then delete the item, then Import → the item returns.
- [ ] Rotate the phone during a search → no crash/lost state.
- [ ] Turn off the network and tap **Check now** → no crash; the item shows a failed check.
- [ ] Leave the phone idle for a day → the scheduled check has run.
