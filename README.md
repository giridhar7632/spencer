<p align="center">
  <img src="docs/assets/banner.svg" alt="Spencer. Log an expense in a few seconds. Even offline." width="100%">
</p>

<p align="center">
  <a href="https://github.com/giridhar7632/spencer/releases/latest"><b>Download for Android</b></a>
</p>

Spencer is an expense tracker for people who pay with UPI, card and cash in the same day. Tap
Add, type 450, pick Food, done. It works with no account and no signal, because everything is
stored on your phone. Sign in later to back up and sync.

## What it does

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>Quick add</h3>
      A number pad that opens instantly, your last payment method already picked, and recent
      categories first. Undo right after you save.
    </td>
    <td width="50%" valign="top">
      <h3>UPI, card and cash</h3>
      Expenses, income, refunds, investments and transfers. Cash withdrawals and card bills
      never count as spending twice.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>Insights</h3>
      Income against spending, a category ring, savings over a year, and a monthly report in
      plain sentences.
    </td>
    <td width="50%" valign="top">
      <h3>Regular payments</h3>
      Salary, SIPs and EMIs appear on their day. The ones you want to check wait for Approve or
      Skip.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>Voice</h3>
      Hold Add and say "450 on lunch and 200 on auto". Each amount becomes a card you can edit
      before saving.
    </td>
    <td width="50%" valign="top">
      <h3>Your data</h3>
      Reminders made on the phone, an export of everything as spreadsheets, and account
      deletion that removes it all.
    </td>
  </tr>
</table>

## Built with

Expo and React Native with SQLite on the phone. FastAPI and Postgres on the server, with
Supabase for sign-in.

## Run it

```bash
cd mobile
npm install
npm run android
```

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install uv && uv sync --active --inexact
cp .env.example .env
alembic upgrade head
uvicorn app.main:create_app --factory --reload
```
