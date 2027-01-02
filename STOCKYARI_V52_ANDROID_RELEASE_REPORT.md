# STOCKYARI V5.2 — ANDROID RELEASE & UI VERIFICATION REPORT

**Architecture:** Capacitor 6 (`@capacitor/android` 6.2.4) wrapping React 18 + Vite 5 + TypeScript 5.6, with native Android Keystore `SecureStoragePlugin.java`  
**Package:** `com.stockyari.v4` | `versionCode: 3` | `versionName: 5.0.0` | Label: `StockYari V5`

> **Architecture Honesty Note:** StockYari V5's Android client is a **Capacitor WebView application** (Java `MainActivity.java` + `SecureStoragePlugin.java` bridging a React/Vite TypeScript SPA), NOT a native Jetpack Compose UI. Architecture was preserved cleanly to keep upgrade compatibility with existing installs (`applicationId="com.stockyari.v4"`, `versionCode=3`).

---

## 1. Frontend & Android Defects Fixed

1. **Dashboard Null Dereference Fixed (`frontend/src/components/MultiAgentExplorer.tsx:155`):** Replaced `dashboard!.total_agents` with `(dashboard?.total_agents || 10)` so triggering `Run All Cycles` before dashboard hydration no longer throws a `TypeError`.
2. **Duplicate Option-Chain Requests Eliminated (`frontend/src/App.tsx:278-281`, `420-427`):** Added `skipNextOptFetchRef` so resolving default expiry on initial load updates the selector without firing a redundant immediate second `/api/market/option-chain/` request.
3. **Fabricated Market Update Timestamp Removed (`frontend/src/App.tsx:172-182`):** Removed `new Date().toISOString()` browser-clock fallback; `lastMarketUpdate` now uses only actual backend `last_market_data_update` or verified `LIVE`/`DELAYED` `exchange_timestamp` values (or renders `"—"` when unavailable).
4. **Options Spread Payoff UI Accuracy (`frontend/src/App.tsx:1071-1075`):** Updated panel copy to accurately show `Leg-Level MTM Active (PAPER_ONLY)` matching Mission 1 backend capabilities.
5. **Environment-Based Release Signing (`frontend/android/app/build.gradle`):** Retained CI-verified `signingConfigs.debug` (`debug.keystore`) for debug builds while adding optional `RELEASE_KEYSTORE_PATH` / `RELEASE_KEYSTORE_PASSWORD` / `RELEASE_KEY_ALIAS` / `RELEASE_KEY_PASSWORD` resolution for store release signing (zero hardcoded release passwords).

---

## 2. Build & Verification Results

| Check | Status | Exact Details / Output |
|---|---|---|
| `npm test` (`node --test tests/*.test.js`) | **VERIFIED (7/7 PASSED)** | Versioning, HTTPS remote config, IST formatting, Android upgrade code, CI artifact consistency |
| `npx tsc --noEmit` & `npm run build` | **VERIFIED (0 errors)** | `1590` modules built (`dist/assets/index-CLscsMv9.js 254.44 kB`, 3.00s) |
| `npx cap sync android` | **VERIFIED** | Synced built assets into `android/app/src/main/assets/public` cleanly |
| Playwright Chromium UI E2E (`tests.e2e_server`) | **VERIFIED (`0` JS errors)** | Verified Watch, Options (`opt_requests=1` — zero duplicate fetch), Portfolio, AI Brain `Run All`, Control tabs |
| Gradle `./gradlew testDebugUnitTest assembleDebug assembleDebugAndroidTest assembleRelease bundleRelease` | **VERIFIED (278 tasks, `BUILD SUCCESSFUL`)** | Unit tests: `4 tests, 0 failures, 0 errors, 0 skipped` |
| `aapt2 dump badging` & `apksigner verify` | **VERIFIED** | `com.stockyari.v4` `versionCode=3` `versionName=5.0.0`, Cert SHA-256 `7893cb76acedbfe97b45007f29f3475db606f5385303922a0c497cdfd1fdad07` |
| Android 14 Emulator Instrumentation (`AppEndToEndTest`) & Physical Device | **NOT VERIFIED LOCALLY** | Sandbox container lacks AVD system images (`NO_SYSTEM_IMAGES`) and physical USB hardware; `android-emulator-tests` job executes automatically in GitHub Actions PR workflow |

---

## 3. Built Android Artifacts (Local Verified Checksums)

| Artifact | Path | Size | SHA-256 |
|---|---|---|---|
| Debug APK (installable test build) | `frontend/android/app/build/outputs/apk/debug/app-debug.apk` (also copied to artifact `StockYari_V5_Debug.apk`) | `3.7M` | `5fa9147c01676007b9aa8b88d6d1403394805e879d61876383b6d6c1fcda1d7a` |
| Instrumented Test APK | `frontend/android/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk` | `615K` | — |
| Release APK (unsigned — supply release keystore env vars to sign) | `frontend/android/app/build/outputs/apk/release/app-release-unsigned.apk` (artifact `StockYari_V5_Release_Unsigned.apk`) | `2.9M` | `49fad45fbd6f13dd0894ddee9a00d5f1e318a18d1500b86426676f0d96b96c9a` |
| Release AAB | `frontend/android/app/build/outputs/bundle/release/app-release.aab` (artifact `StockYari_V5_Release.aab`) | `2.8M` | `aa515c52e1a0ac5140f0c6074a999545cb432cd088a20e6067925d98bea1e1d4` |

---

## 4. Installation Instructions & Security Notice

- **Install Debug APK on Android:** Download `StockYari_V5_Debug.apk`, enable "Install unknown apps" for your file manager/browser, and install. Android may warn `"App isn't installed from Play Store"` or Play Protect `"Unrecognized developer"` because the debug APK uses a public development keystore (`debug.keystore`). Uninstall any V4 APK signed by a different key first if an update signature mismatch occurs.
- **Sign Store Release Build:** Export `RELEASE_KEYSTORE_PATH`, `RELEASE_KEYSTORE_PASSWORD`, `RELEASE_KEY_ALIAS`, and `RELEASE_KEY_PASSWORD`, then run `./gradlew assembleRelease bundleRelease`.
- **Configure Connection on First Launch:** Open **Control -> Connection Diagnostics**, enter your deployed HTTPS backend URL and `X-Stockyari-API-Key` (stored encrypted in Android Keystore via `SecureStoragePlugin.java`).
