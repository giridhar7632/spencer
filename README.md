<p align="center">
  <img src="docs/assets/banner.svg" alt="Spencer. Log an expense in a few seconds. Even offline." width="100%">
</p>

<p align="center">
  <a href="https://github.com/giridhar7632/spencer/releases/latest"><b>Download for Android</b></a>
  &nbsp;·&nbsp;
  <a href="#run-it-yourself">Run it yourself</a>
  &nbsp;·&nbsp;
</p>

<p align="center">
  <a href="https://github.com/giridhar7632/spencer/actions/workflows/mobile.yml"><img src="https://github.com/giridhar7632/spencer/actions/workflows/mobile.yml/badge.svg" alt="mobile checks"></a>
  <a href="https://github.com/giridhar7632/spencer/actions/workflows/backend.yml"><img src="https://github.com/giridhar7632/spencer/actions/workflows/backend.yml/badge.svg" alt="backend checks"></a>
  <a href="https://github.com/giridhar7632/spencer/actions/workflows/build-release-apk.yml"><img src="https://github.com/giridhar7632/spencer/actions/workflows/build-release-apk.yml/badge.svg" alt="Android APK"></a>
</p>

<br>

Spencer is an expense tracker for people who pay with UPI, card and cash in the same day. I
built it to replace a Notion table I kept forgetting to update. Opening Notion, finding the
database and filling six columns took long enough that small expenses never made it in.

So the bar for Spencer is simple. Tap Add, type 450, pick Food, done. The app works with no
account and no signal, because everything lives in a database on your phone. Sign in later
and it backs up to the cloud and keeps a second phone in sync.

<br>

## What it does

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>Add it before you forget</h3>
      A number pad that opens instantly, your last payment method already picked, and
      categories sorted by what you used recently. Today and Yesterday are one tap; older
      days open a calendar. Undo sits in the toast right after you save.
    </td>
    <td width="50%" valign="top">
      <h3>Money as it actually moves</h3>
      Expenses, income, refunds, investments and transfers. A cash withdrawal or a card
      bill moves money between your own accounts, so it never counts as spending twice.
      Balances for Cash, UPI and Card are on the home screen.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>See where it went</h3>
      Income against spending for the last six months, a category ring, savings over a
      year, and what changed since last month. A monthly report sums it up in plain
      sentences, like "Food rose 40% to ₹12,000".
    </td>
    <td width="50%" valign="top">
      <h3>Salary, SIPs and EMIs on their own</h3>
      Regular payments appear on their day. Automatic ones post themselves; the ones you
      want to check first wait under "To review" with Approve and Skip.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>Say it instead</h3>
      Hold Add and say "450 on lunch and 200 on auto". Speech becomes text on the phone, you
      fix any misheard words, and each amount comes back as a card to edit or remove before
      anything is saved. Notes recorded offline wait and are read when you reconnect.
    </td>
    <td width="50%" valign="top">
      <h3>Reminders that stay on the phone</h3>
      A note on the 1st that last month's summary is ready, a heads-up when a payment needs
      your OK, and an optional daily nudge at a time you pick. All scheduled locally, with
      nothing sent anywhere.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>Offline first, synced later</h3>
      Every screen reads the phone's own database. Changes queue up and sync when you're
      online; if two phones edit the same record, the latest edit wins and the other is
      kept in a conflict log.
    </td>
    <td width="50%" valign="top">
      <h3>Your data, your call</h3>
      Export everything as a zip of spreadsheets plus a full JSON copy, straight from the
      phone, even offline. Deleting your account removes every row on the server and your
      sign-in with it.
    </td>
  </tr>
</table>

<br>

## How it works

```mermaid
flowchart LR
  subgraph Phone["Phone (Expo, React Native)"]
    UI[Screens] --> DB[(SQLite)]
    DB --> Outbox[Outbox queue]
    Mic[On-device speech] --> Drafts[Voice drafts]
  end
  subgraph Server["Server (FastAPI)"]
    API[REST API] --> PG[(Postgres with row-level security)]
    Worker[Worker: regular payments, account deletion] --> PG
    API --> LLM[OpenAI, structured output]
  end
  Outbox -- push / pull --> API
  Drafts -- transcript only --> API
  Supa[Supabase Auth] -. JWT .-> API
```

- **The phone is the source of truth for the screens.** Each write updates the local row and
  adds an outbox entry in one transaction. The sync engine pushes those in order and pulls
  changes by a per-user sequence number, so a dropped connection never loses or repeats work.
- **Numbers match on both sides.** The analytics, recurrence and insight rules exist in Python
  and in TypeScript. Both test suites run the same JSON fixtures in `shared/fixtures/`, so the
  phone's offline report and the server's report can't drift apart.
- **The model never writes to your ledger.** Voice extraction returns proposals that the server
  checks again (amount range, your own categories, a 60-day date window, duplicate hints).
  You approve each one on the phone. Transcripts are never stored or logged.
- **Users can't see each other's data, even through a bug.** Postgres row-level security scopes
  every query to the signed-in user, and composite foreign keys stop one user's record from
  pointing at another's.

<br>

## Built with

| | |
|---|---|
| **App** | Expo SDK 58, React Native 0.88, Expo Router, expo-sqlite with Drizzle ORM, Reanimated, react-native-svg |
| **Server** | Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, Postgres 16, structlog |
| **Auth** | Supabase email codes; the API verifies tokens against Supabase's public keys |
| **AI** | OpenAI structured outputs for voice notes, behind an interface with a scripted test double |
| **Quality** | pytest with a real Postgres, Jest, mypy (strict), ruff, import-linter module boundaries, pip-audit and npm audit in CI |

<br>

## Get the app

Android builds are on the [Releases page](https://github.com/giridhar7632/spencer/releases).
Download the latest `spencer-*.apk`, open it, and allow installs from your browser or file
manager when Android asks. Newer builds install over older ones and keep your data.

The app needs no account. Sign-in, sync and voice notes appear once the build is pointed at a
server (see below).

<br>

## Run it yourself

**Phone app**

```bash
cd mobile
npm install
npm run android        # or npm run ios; builds a development client
npm run typecheck && npm run lint && npm test
```

It needs a development build, not Expo Go, because it uses native modules (SQLite, speech,
notifications). To turn on sign-in and sync, copy `mobile/.env.example` to `.env.local` and set
`EXPO_PUBLIC_SUPABASE_URL`, `EXPO_PUBLIC_SUPABASE_PUBLISHABLE_KEY` and `EXPO_PUBLIC_API_URL`.

**Server**

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install uv && uv sync --active --inexact
cp .env.example .env   # DATABASE_URL, SUPABASE_URL, optional OPENAI_API_KEY
alembic upgrade head
uvicorn app.main:create_app --factory --reload
pytest                 # starts a throwaway Postgres by itself
```

Or run `docker compose up --build` from the repo root. More detail is in
[`backend/README.md`](backend/README.md) and [`mobile/README.md`](mobile/README.md).

**Android APK from GitHub.** Push a tag such as `v0.1.0`. The
[build workflow](.github/workflows/build-release-apk.yml) builds a release APK and attaches it to a
GitHub Release. Running it by hand from the Actions tab gives the APK as a download from that
run instead.

<br>

## Repository

```
mobile/     Expo app: screens, local database, sync engine, domain rules
backend/    FastAPI modular monolith, Alembic migrations, background worker
shared/     OpenAPI contract and the golden fixtures both sides test against
docs/       design plan, decision log (ADR), brand assets
```

<br>

## Status

MVP 1 covers everything above. Still to come:

- Notion import screens on the phone (the server and a CLI already import Notion CSVs, with
  preview, duplicate review and one-step rollback)
- Push notifications from the server, error reporting with Sentry, and nightly database backups
- Receipts and attachments

The [design plan](docs/PLAN.md) has the full roadmap and the reasoning behind each choice.
