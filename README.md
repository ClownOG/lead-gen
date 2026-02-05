# Lead Generation Tool

A Python CLI that scans websites and generates lead records with:

- first name (best-effort guess)
- channel/business name
- YouTube/social media links
- **email (required — no email means no lead output)**
- source website + targeting fields (`niche`, `location`, `country`, `city`)

It includes:

- ✅ no-repeat deduplication by email
- ✅ restart protection with a persistent state file
- ✅ optional direct upload to Google Sheets (organized columns)

## Project structure

- `lead_gen_tool.py` - main crawler + exporter + Google Sheets sync
- `tests/test_lead_gen_tool.py` - unit tests
- `requirements.txt` - installable dependencies

## Install

```bash
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
```

## Basic usage

```bash
python3 lead_gen_tool.py \
  --websites "example.com,another-site.org" \
  --niche "fitness" \
  --location "north" \
  --country "USA" \
  --city "Austin" \
  --max-pages 10 \
  --output leads.csv \
  --format csv
```

## Restart protection + no repeat

The tool stores progress in `lead_gen_state.json` (default):

- visited pages per website
- queue of pages still to crawl
- all discovered leads by email
- processed websites

So if stopped mid-run, run the same command again and it resumes from where it stopped.

> `--max-pages` is a per-run crawl cap. If reached before queue is empty, the tool keeps pending pages and resumes them next run.

Use a custom state file:

```bash
python3 lead_gen_tool.py --websites "example.com" --state-file my_state.json
```

## Google Sheets upload

1. Create a Google Cloud service account.
2. Enable Google Sheets API.
3. Download service account JSON key.
4. Share your target sheet with the service account email.

Then run:

```bash
python3 lead_gen_tool.py \
  --websites "example.com" \
  --google-credentials "/path/to/service-account.json" \
  --google-sheet-id "YOUR_SHEET_ID" \
  --google-worksheet "Leads"
```

The sheet columns are:

`first_name, channel_name, email, youtube_or_social_links, source_website, niche, location, country, city`

## Notes

- Same-domain crawling only.
- Social extraction includes YouTube, LinkedIn, Facebook, Instagram, Twitter/X, TikTok.
- Uses publicly available website content and pattern matching.
