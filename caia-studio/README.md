# CAIA Studio — Level 1 Exam Prep

A personal study app that takes you **from zero to CAIA Level 1 ready inside a 300-hour budget**.

## Run it

```bash
cd caia-studio
npm install
npm run dev   # http://localhost:5173
```

## Android APK

The app includes a Capacitor Android wrapper (`android/`, package `com.caia.studio`). On a machine with JDK 21 and Android SDK 36 installed:

```bash
npm run android:apk
# Output: android/app/build/outputs/apk/debug/app-debug.apk
```

The GitHub workflow **CAIA Studio Android APK** also builds and verifies the same debug APK and uploads it as the `CAIA-Studio-debug-apk` artifact. This is a sideloadable test build, not a Play Store release build.

## Official 2027 exam windows

CAIA Level I is **not** offered in April. The official 2027 Level I windows are:

- **1–12 March 2027** — registration closes **1 February 2027**
- **30 August–10 September 2027** — registration closes **2 August 2027**

The app plans backwards from the first day of the selected window, leaving the rest of the window available for your booked appointment and final revision.

## What's inside

- **Dashboard (strategic planner)** — exam-window countdown, days left, daily-hours target, study streak, and a 300-hour budget bar.
- **Notification bar** — the bell in the top bar opens *Strategic Alerts*: registration deadlines, pace warnings, heavy-topic reminders, and “take the chapter test” nudges generated from your actual progress.
- **6 chapters · 29 lectures** — covering all seven official 2027 Level I topic areas (Private Equity and Private Debt are combined into one study chapter; Funds of Funds is no longer a standalone Level I topic in 2027):
  1. Introduction to Alternative Investments (24% · 72h)
  2. Real Assets (19% · 57h)
  3. Hedge Funds (18% · 54h)
  4. Private Equity & Private Debt (24% · 72h)
  5. Digital Assets (6% · 18h)
  6. Ethics & Professional Standards (9% · 27h)

  Hour splits are normalized from the official 2027 topic-weight ranges and always add up to your budget (default **300h**).
- **Each lecture** explains every term in plain language with a collapsible **key-terms glossary**, **formulas**, and **exam tips** — plus a live study timer and a per-lecture notes box.
- **Chapter test after every chapter** — unlocks when all its lectures are read; 70% to pass, instant explanations, unlimited retries. Passing a test is what "completes" a chapter.
- **Mark lectures done** with one tap ("tick marks"); progress, quiz scores, notes, study time and streak persist in your browser (localStorage).
- **AI Doubt Solver** — ask anything, e.g. *"Explain cap rate vs NOI"*.
  - **Offline mode (default):** a built-in tutor retrieves the exact curriculum passages and glossary definitions — works with no key and no internet.
  - **Live AI mode:** turn off *Use built-in offline tutor* in **Settings** and paste any OpenAI-compatible API key + base URL + model (OpenAI, Azure, Ollama/LM Studio via `/v1`, …). The key never leaves your browser except to the endpoint you set.

## The 300-hour strategy

1. Pick a real CAIA window in **Settings**. From 25 December 2026, 300 hours before 1 March 2027 requires about **4.5 focused hours/day**; choosing the 30 August 2027 window lowers that to about **1.2 hours/day**.
2. Lectures first, then re-read weak spots, drill quizzes, and revise — the chapter budget above tells you how deep to go per topic.
3. Prioritize the largest areas: Introduction, PE & Private Debt, Real Assets, and Hedge Funds.
4. Keep the streak alive — the planner warns you when you fall behind pace or approach a registration deadline.

## Settings

Exam-window presets, target date, total budget, and daily-target override live in **Settings**. Reset wipes all progress stored in the browser.
