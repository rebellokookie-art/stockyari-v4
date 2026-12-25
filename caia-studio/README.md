# CAIA Studio — Level 1 Exam Prep

A personal study app that takes you **from zero to CAIA Level 1 ready inside a 300-hour budget**.

## Run it

```bash
cd caia-studio
npm install
npm run dev   # http://localhost:5173
```

## What's inside

- **Dashboard (strategic planner)** — exam countdown (default target **15 April 2027**, changeable), days left, daily-hours target, study streak, and a 300-hour budget bar.
- **Notification bar** — the bell in the top bar opens *Strategic Alerts*: pace warnings, heavy-topic reminders, and "take the chapter test" nudges generated from your actual progress.
- **7 chapters · 31 lectures** — every CAIA Level 1 topic broken into beginner-friendly lectures:
  1. Introduction to Alternative Investments (12% · 36h)
  2. Real Assets (18% · 54h)
  3. Hedge Funds (18% · 54h)
  4. Private Equity & Private Debt (18% · 54h)
  5. Digital Assets (10% · 30h)
  6. Funds of Funds (8% · 24h)
  7. Ethics & Professional Standards (16% · 48h)

  Hour splits follow exam weight and always add up to your budget (default **300h**).
- **Each lecture** explains every term in plain language with a collapsible **key-terms glossary**, **formulas**, and **exam tips** — plus a live study timer and a per-lecture notes box.
- **Chapter test after every chapter** — unlocks when all its lectures are read; 70% to pass, instant explanations, unlimited retries. Passing a test is what "completes" a chapter.
- **Mark lectures done** with one tap ("tick marks"); progress, quiz scores, notes, study time and streak persist in your browser (localStorage).
- **AI Doubt Solver** — ask anything, e.g. *"Explain cap rate vs NOI"*.
  - **Offline mode (default):** a built-in tutor retrieves the exact curriculum passages and glossary definitions — works with no key and no internet.
  - **Live AI mode:** turn off *Use built-in offline tutor* in **Settings** and paste any OpenAI-compatible API key + base URL + model (OpenAI, Azure, Ollama/LM Studio via `/v1`, …). The key never leaves your browser except to the endpoint you set.

## The 300-hour strategy

1. Study ~2–3 focused hours/day (the dashboard computes the exact daily target from your exam date).
2. Lectures first (≈20h of reading), then re-read weak spots, drill quizzes, and revise — the chapter budget (above) tells you how deep to go per topic.
3. Protect the big four: Real Assets, Hedge Funds, PE/Private Debt (18% each) and Ethics (16%).
4. Keep the streak alive — the planner warns you when you fall behind pace.

## Settings

Exam name/date, total budget, and daily-target override live in **Settings**. Reset wipes all progress stored in the browser.
