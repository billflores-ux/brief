# The Brief, automatic version

Same app you already have. The page now reads its stories from docs/stories.json,
and pipeline.py refreshes that file on a schedule. Each tab refreshes on its own timer
(set in feeds.json, "refresh_hours"): U.S. News and Politics every 2h, Arizona, Israel,
Middle East and Oil every 3h, Vatican every 6h, Protestant once a day.

## Setup (about 15 minutes, once)
1. Make a free account at github.com. Create a new PRIVATE repository called "brief".
2. Upload everything in this folder to it (drag and drop on the repo page, keep the folders).
3. Summaries (optional): make a DeepInfra or OpenRouter account, add a few dollars,
   copy an API key. In the repo go to Settings > Secrets and variables > Actions >
   New repository secret. Name it LLM_API_KEY and paste the key.
   Skip this and every story is a headline plus link, with no AI summary.
4. Repo Settings > Pages: deploy from branch "main", folder "/docs".
   (Private repos need a paid GitHub plan for Pages. If you want free Pages, make the repo
   public. It then holds only news links and no secrets.)
5. Actions tab > "Update the brief" > Run workflow. After that it runs by itself every hour.
   Your page is at https://YOUR-NAME.github.io/brief/

## Notes
- Feed addresses in feeds.json were not tested live. Any that fail are skipped and printed in
  the Actions log. Fix or swap them there.
- Automatic stories are labeled "not checked by a person". Hand-written stories keep their notes.
- Stories stay 7 days (keep_days). Change refresh_hours per tab any time.
