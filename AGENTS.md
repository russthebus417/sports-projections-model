# For any coding tool working on this site

Several tools publish to `main`, often at the same time. Overlapping pushes have broken the site more than once.

**Publish with `bash scripts/publish.sh "What changed"`.** It merges the latest `main`, sets one new version on every site file, runs all the tests and only then pushes. Don't edit the `?v=` tags yourself, and never force push. If you work through a pull request, merge the latest `main` into your branch right before it goes in, and wait for one tool's push to finish before starting another.

- A failing test doesn't stop updates: the site's data keeps coming from the last version that passed, so your change won't take effect until the test is fixed. Tests run from `.github/workflows/free-projections.yml`; add yours there.
- A new data file for the site goes on its own line in `.github/published-files.txt`.
- The site and this repository are public. No keys, passwords or private addresses in any file, log or commit message; use GitHub secrets.
- Say what testing showed and no more. A play or factor that hasn't been proven is labeled that way, and losing records stay visible.

## Supabase (accounts and community picks)

- Only the **anon / publishable** key may appear in the site. The `service_role` / `sb_secret_` key and the database password skip every access rule and must never be in this repository.
- Turn on Row Level Security for **every** table, with policies for reading and writing. People can add, change or delete only rows where `user_id = auth.uid()`. Keep emails out of any table others can read; show a chosen username.
- Lock a pick at game time in the database (a policy or trigger using the database's clock), not only in the browser, or people can post picks after the result. Results should be set by the server, never by the person who made the pick.
- Treat usernames and comments as untrusted: pass them through `esc()` before putting them on the page.
- The site must still work signed out, and when Supabase is down. Don't move or delete picks already saved on someone's device without asking them.
