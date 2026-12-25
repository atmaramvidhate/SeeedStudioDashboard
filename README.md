# Seeed Studio dashboard

Two pages for a reTerminal E1001: **AI News** and **Markets**.

## AI News

Picks the AI stories worth knowing about, writes short summaries, and publishes them as a small
`news.json` for a reTerminal E1001 e-paper display. It runs free on GitHub Actions every 30 minutes.

## Set up the Gemini key

1. In this repository, open **Settings > Secrets and variables > Actions**.
2. Choose **New repository secret**.
3. Name: `GEMINI_API_KEY`. Secret: paste your key. Save.
4. Open **Actions > Build AI news > Run workflow** to try it straight away.

GitHub encrypts the secret, hides it in logs, and never shows it again, even to you. Never put the
key in a file in this repository: the repository is public.

To keep this free, use a key from a Google AI Studio project **without billing turned on**.

## How it works

1. `build_news.py` reads Kagi News, The Decoder, Techmeme, OpenAI, Google DeepMind, Ars Technica,
   MIT Technology Review, Hugging Face Papers and popular Hacker News titles.
2. Gemini groups items about the same event, drops the noise, gives each story a topic (Models &
   Tools, Business, Policy & Safety, Research) and an importance score, and writes the text to fit.
3. The 12 best stories form three sets of four that take turns on the display; a big story that
   just broke goes first. Scores fade with age, and every topic with real news gets a place.
4. The result goes to the `data` branch: `news.json` for the display, `news.md` (the
   page behind the QR code, with links to every article) and `state.json`, which
   remembers earlier stories so only new items are sent to Gemini.

If Gemini is unavailable, the last stories stay up. Without a key, the feeds' own summaries are used.

The display reads
`https://raw.githubusercontent.com/atmaramvidhate/SeeedStudioDashboard/data/news.json`
with fields such as `now.s1.title`, `now.s2.text` and `updated`.

## Markets

Two columns of up to 8 tickers each, with the price and the day's change.

**Change the tickers:** open [`tickers.txt`](tickers.txt) on GitHub, tap the pencil, edit, and commit.
One ticker per line, with an optional name after a comma. A line ending in a colon, such as
`Stocks:`, starts a column. The display follows on its next refresh.

**Set up:** add two more repository secrets, the same way as the Gemini key:

- `TWELVE_DATA_API_KEY`: a free Basic key from twelvedata.com, for personal use only.
- `SENSECRAFT_API_KEY`: shown in the SenseCraft designer under **Data > Push to SenseCraft**.

`build_stocks.py` runs every 15 minutes around US market hours and sends the table straight to the display. Prices are not
stored in this repository or printed in its logs, because the free plan does not allow publishing
them. The free plan also has no raw index levels, so indices are shown through the funds that follow
them (SPY for the S&P 500, and so on). Prices can be late or wrong, so check before relying on them.

## Run it on your computer

```
cp .env.example .env      # then paste your key into .env
python3 build_news.py     # writes out/news.json
python3 build_stocks.py --preview   # prints the Markets table
python3 -m unittest       # tests
```

`.env` is ignored by git. The scheduled job does not use it.

## Adjusting it

- Topics, story counts and text lengths are at the top of `build_news.py`.
- What counts as important is described in `PROMPT` in the same file.
- To try other models, add a repository **variable** named `GEMINI_MODELS`, comma-separated.

## Credits

Summaries are written from the sources above; each story in `news.json` links to them. Kagi News
data is licensed CC BY-NC 4.0, so keep this project non-commercial.
