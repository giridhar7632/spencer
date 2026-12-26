# Spencer mobile

Expo SDK 58, Expo Router, expo-sqlite + Drizzle. Works fully offline; the local SQLite database
is what every screen reads.

```bash
cd mobile
npm install
npm run ios          # builds a development client (needs Xcode); `npm run android` for Android
npm start            # dev server only, once a development build is installed
```

Expo Go cannot run this app (it needs native modules such as expo-sqlite in a dev build).

Checks (the same as CI):

```bash
npm run typecheck && npm run lint && npm test
```

After editing `src/db/schema.ts`, run `npm run db:generate` to add a migration. Migrations run
on app start before any screen opens.

Layout:

- `src/app/` routes (onboarding, temporary home)
- `src/db/` schema, generated migrations, the app's database client
- `src/domain/` pure rules mirrored from the backend (money, account inference, ids, dates, seed)
- `src/repositories.ts` every write: row + outbox entry in one transaction
- `src/features/` onboarding logic (tested) and its screens
- `src/ui/` theme tokens, all base components in one file, icons from `docs/icons.tsx`
