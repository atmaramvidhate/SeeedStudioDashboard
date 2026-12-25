# Seeed Studio AI news display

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
3. The 12 best stories form four sets of three that take turns on the display; a big story that
   just broke goes first. Scores fade with age, and every topic with real news gets a place.
4. The result goes to the `data` branch: `news.json` for the display and `state.json`, which
   remembers earlier stories so only new items are sent to Gemini.

If Gemini is unavailable, the last stories stay up. Without a key, the feeds' own summaries are used.

The display reads
`https://raw.githubusercontent.com/atmaramvidhate/SeeedStudioDashboard/data/news.json`
with fields such as `now.lead.title`, `now.top.text` and `updated`.

## Run it on your computer

```
cp .env.example .env      # then paste your key into .env
python3 build_news.py     # writes out/news.json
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
