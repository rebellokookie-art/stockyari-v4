# StockYari V5.2 — Security and Execution-Boundary Report

**Status:** PARTIAL SOURCE REVIEW; FULL SECURITY SCANS NOT RUN.

## PAPER_ONLY boundary

Source declares immutable `RISK_POLICY.EXECUTION_MODE = "PAPER_ONLY"`. The README states there is no broker order route. Kotak and Upstox provider modules describe market-data-only use. The paper orchestrator has a dedicated paper gateway and rejects option proposals until safe leg valuation/exit support is implemented.

This is a strong source-level safety design, but V5.2 must still prove the absence of broker order methods/routes through repository-wide source and Git-history scans and test that no path can call an order endpoint. No real order was sent.

## Security evidence and gaps

| Control | Status |
|---|---|
| Immutable PAPER_ONLY policy in source | VERIFIED BY SOURCE REVIEW |
| No live order sent in this audit | VERIFIED |
| API authentication and existing security tests | PRESENT; full rerun NOT RUN |
| Secret scanning of current tree | NOT RUN |
| Secret scanning of full Git history | NOT RUN |
| Dependency CVE audit (pip/npm/Gradle) | NOT RUN |
| SAST / type checking / circular import analysis | NOT RUN |
| Render environment secret values | NOT ACCESSIBLE / NOT VERIFIED |
| Broker and Telegram credential handling in production | NOT VERIFIED |
| Production signing key / release provenance | NOT VERIFIED |

The CI workflow includes compileall and automated tests but no explicit `pip-audit`, `npm audit`, Git-history secret scanner or SAST job in the inspected workflow. The Android project contains a debug keystore and hard-coded public Android debug signing credentials; those are not broker secrets, but the resulting APK is a debug artifact and must not be represented as a production-signed release.

## Required remediation

1. Add dependency vulnerability checks for Python, npm and Gradle with reviewed lockfile/SBOM output.
2. Run secret scanning against all refs and Git history; rotate any exposed credential rather than merely deleting it.
3. Add static analysis, type checks and import-cycle detection.
4. Assert there are no broker order placement methods, endpoints, SDK calls or reachable execution paths.
5. Test emergency stop across central cycle, ten agents and manual paper-entry API, including concurrent entry races.
6. Ensure logs redact API keys, tokens, MPIN/TOTP and Telegram bot tokens.
7. Use a separate protected release-signing key outside GitHub source; do not reuse debug signing material for production distribution.

## Verdict

PAPER_ONLY is supported by the reviewed source design. A full security sign-off is NOT VERIFIED until the scans and runtime boundary tests are executed.
