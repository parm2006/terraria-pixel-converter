# Terraria Pixel Art Converter

Turn an image into a Terraria block/wall build preview and materials list. The web app detects the source pixel grid, cleans cell colors, optionally removes the outside background, and matches each cell to the included palette.

## Run locally

Requires Python 3.11 or newer. From the repository root:

```bash
python -m venv .venv
```

Activate with `.venv\Scripts\Activate.ps1` on Windows PowerShell or `source .venv/bin/activate` on macOS/Linux. Then:

```bash
python -m pip install -r requirements.txt
python -c "from http.server import ThreadingHTTPServer; from api.convert import handler; ThreadingHTTPServer(('127.0.0.1', 8000), handler).serve_forever()"
```

Open [localhost:8000](http://localhost:8000). This serves the static UI and Python endpoint; no separate frontend build is needed.

## Using the web app

1. Upload a PNG, JPG/JPEG, WebP, GIF, BMP, AVIF, TIFF, ICO, or TGA image (maximum 4,000,000 bytes; 16 megapixels decoded). Multi-frame inputs such as animated sprites or camera MPO JPEGs use their first frame.
2. Leave pixel size on **Auto**, or enter source-image pixels per output tile.
3. Choose blocks, walls, or both and adjust background removal if needed.
4. Convert, inspect the preview and materials list, and download the results.

Auto displays the estimated size without switching to manual mode. Editing the slider or number selects a manual size; entering `0` restores Auto. Ambiguous estimates are labeled **uncertain**.

Downloads include a cleaned logical PNG, a mapped PNG at the original image size, a one-tile-per-pixel mapped PNG for importing into TEdit, and a materials CSV. The TEdit download is an image, not a world file. Conversion does not require TEdit.

## Cleanup and matching

The web pipeline checks repeating boundaries on both axes and uses independent detectors from [Pixel Art Fixer](https://github.com/Retro-Diffusion/pixel-art-fixer). When they disagree, [Proper Pixel Art](https://github.com/KennethJAllen/proper-pixel-art) provides a fallback. Cell colors are reconstructed from dominant color groups and center-weighted source pixels. Small images without reliable upscale evidence are preserved at native resolution.

The old harmonic reconstruction-error refinement is no longer used by the web endpoint. See [cleanup details and benchmark results](GRID_CLEANUP.md).

Material matching uses Euclidean distance in CIE Lab (CIE76). Each cleaned color is matched independently; multiple colors can use the same material. The tooltip and shopping list show the **material's sampled color**, not the source color. A limited palette can produce visibly different matches for neighboring shades; matching does not preserve their relative brightness or guarantee exact reproduction.

## Included datasets

- [cleaned_blocks.json](data/cleaned_blocks.json): 258 block entries.
- [cleaned_walls.json](data/cleaned_walls.json): 286 wall entries.

These are the only datasets required at runtime. Each entry has a `name` and an `avg_color` RGB triple, with additional source metadata. Red Candy Cane Wall uses a saved color fallback without a sprite URL. Sprite averages approximate appearance; they are not guaranteed in-game colors under every lighting condition.

The wiki utilities are `scrape_blocks_from_attachment.py`, `scrape_walls.py`, and `merge_block_palettes.py`. Their raw/review inputs are not bundled; rerunning them requires supplying those inputs. No scraping is needed to run the app.

## Checks and benchmarks

```bash
python -m unittest test_grid_cleanup -v
python benchmark_grid.py --engine current
```

The regression suite covers known grids with noise, blur, JPEG compression, integer/fractional scaling, transparency, manual sizing, and API responses. The benchmark processes local images in `images/` and writes measurements and previews to `local_outputs/grid_benchmark/`. The wizard is included; other local test images and generated outputs are ignored by Git.

`pixel_art.py` is a separate CLI using direct Proper Pixel Art, rather than the web consensus pipeline. Run `python pixel_art.py --help` for supported options. `local_mode_cleaner.py` retains the older experimental workflow for comparison.

## Deployment and third-party code

The Vercel configuration points to `api/convert.py`; static assets are in `site/dist/`. Keep the two cleaned datasets and `vendor/` available to the function. Test images and local outputs are excluded from deployment.

Pixel Art Fixer's pinned source, MIT license, and local modifications are documented in [vendor/README.md](vendor/README.md).

## Upload security

Uploads are never written to disk: request bytes are decoded in memory and the
only returned images are newly generated PNG data URLs. This means there is no
upload filename, upload directory, or user-uploaded file URL that could be
executed as a script.

The API accepts only allowlisted raster image MIME types (`PNG`, `JPG/JPEG`, `WebP`, `GIF`, `BMP`, `AVIF`, `TIFF`, `ICO`, `TGA`) and
then independently verifies the actual file structure with Pillow. Files are
accepted only when their detected format is in the allowlist (including camera
`MPO` JPEGs), are complete, and stay within the byte and decoded-pixel limits
(multi-frame inputs use their primary first frame). The static
site is served from an explicit fixed-file allowlist with `nosniff` and a
Content Security Policy; uploaded content is never served back directly.

## Private insights deployment

This branch adds private analytics and feedback to the existing Vercel Python handler. Use the existing project and production hostname. The converter still works independently of the private service. No production credentials belong in the repository, client JavaScript, screenshots or chat.

The private dashboard is served only after GitHub authentication. Keep this source in a private deployment if you want the dashboard's existence to stay out of public Git history. Even an unmerged branch in a public repository is visible to others. Avoid publishing the source or deployment logs. The private path is an extra layer of discretion. Anyone who learns it still has to pass the account check.

### Configure an isolated preview first

1. Choose a stable HTTPS preview URL, a dedicated Upstash Redis database with eviction disabled, and a separate GitHub OAuth app for testing. Use free plans only when available. Do not use production secrets, the production database or the production OAuth app on a preview. Keep the database close to the Vercel function.
2. Register an [OAuth app](https://github.com/settings/applications/new). Enter the site origin as the homepage and the same origin plus `/api/convert` as the authorization callback. Leave device flow disabled. Use this app for identity only, with no additional scopes. Enable two-factor authentication or a passkey on the owner GitHub account. The server accepts only the repository owner's verified numeric GitHub ID (150487691). A username alone cannot grant access.
3. Open the existing project in Vercel → Settings → Environment Variables. Set the variables below for the test branch only. Leave system environment variables enabled. Keep the origin exact, including https and without a trailing slash. Mark credentials and key material as Secret. Do not give untrusted PRs access to the secrets.

| Server variable | Source |
| --- | --- |
| OWNER_ORIGIN | Stable preview origin. Production defaults to https://terraria-pixel-art-converter.vercel.app |
| OWNER_PATH | Optional admin entry path without a leading slash. Defaults to `admin-panel` (access is always enforced by GitHub OAuth checking owner ID `150487691`; set to empty string to disable or to a custom slug / 48-char hex value). |
| OWNER_GITHUB_CLIENT_ID | OAuth app client ID |
| OWNER_GITHUB_CLIENT_SECRET | OAuth app client secret |
| UPSTASH_REDIS_REST_URL | Dedicated database's HTTPS REST URL |
| UPSTASH_REDIS_REST_TOKEN | Its read/write REST token |
| IP_HASH_KEY | Independent random key, generated privately with `python -c "import secrets; print(secrets.token_hex(32))"` |
| FEEDBACK_KEYS | After installing the requirements, run `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` locally. Keep a private backup of this key. |

4. Redeploy the preview. Use the existing Python entry point and lockfile. Confirm `/api/convert` returns ready. Visit the homepage twice from a test browser, convert a PNG and submit a harmless feedback message. Open the exact site origin followed by a slash and the OWNER_PATH value in a separate browser. This is the sign-in bookmark. It starts GitHub sign-in. After authentication, the address changes to a fresh, session-specific URL. Opening that address without the matching active cookie returns the ordinary 404 response. Check that private data is absent before authentication, then sign in with GitHub. Verify one visit, one image and the test comment. Press **Sign out** to revoke the session.
5. Before releasing to production, configure **Production** separately with new keys, a dedicated database and a dedicated OAuth app. Homepage is `https://terraria-pixel-art-converter.vercel.app` and callback is `https://terraria-pixel-art-converter.vercel.app/api/convert`. Deploy and confirm only the owner can access the report. Never deploy the old bearer-token patch alongside this version.

### Private bookmark and one-click exclusion

Bookmark the production origin followed by a slash and the exact OWNER_PATH value. Keep the bookmark private. Bookmark the original sign-in link, not the temporary dashboard URL. The path can appear in browser history and infrastructure logs. Never put it in client assets, robots.txt, sitemaps or GitHub. If the link leaks, change OWNER_PATH and redeploy. The path cannot grant access by itself.

Open this bookmark directly before using the converter on each PC. Sign in as the owner on GitHub and press **Exclude this PC**. Verify **This PC is excluded**, then sign out. Repeat on the second computer. To undo an exclusion on a computer, sign in there and press **Count this PC again**.

Each click creates a random browser marker with a lifetime of up to one year. Redis stores only its digest as the exclusion key. No computer name, hardware ID or IP address is needed to enroll. Clearing cookies, changing browser profiles, using private browsing or changing hostnames requires re-enrollment. The marker cannot read feedback or modify settings. Other visitors sharing the IP still count. Exclusions affect future visits and successful conversions only.

### Security and retention

- OAuth uses PKCE and single-use state tied to a five-minute browser cookie. The GitHub token is used server-side only for the identity check. Cookies are host-only, Secure and HttpOnly. The server checks the exact origin, session and owner on private reads and changes. Sessions expire after ten minutes and are revoked on explicit logout. Discard old deployments and rotate IP_HASH_KEY to invalidate existing sessions if needed. Keep the GitHub account, deployment and storage admin access private.
- Feedback is limited to 1,000 characters and one accepted message per IP per ten minutes. The latest 500 encrypted comments persist until displaced or deleted. To rotate encryption keys, prepend a new key in FEEDBACK_KEYS separated by a comma. Retain old keys while their messages remain. Losing a key makes those messages unreadable. Anyone with control of the deployment can alter the app, so protect admin accounts. Never log request bodies, cookies, OAuth exchanges or credentials.
- JavaScript page loads count at most once per public IP per 600 seconds from the last counted visit. Shared or changing IPs, bots and blocked scripts affect this estimate. The app suppresses HTTP access logging and stores purpose-specific HMACs for ten minutes. Hosting providers may keep separate logs. Use direct Vercel ingress.
- Each successful server conversion counts once per random Idempotency-Key for 24 hours. Reuse the same UUID for retries. Manual conversions are new operations. Analytics receive no filenames or image data. Daily UTC counts and totals persist. A storage outage can lose counts. Failed feedback submissions show an error.

### Local preview (simulated GitHub OAuth & Redis)

To preview both the converter and `/admin-panel` locally without Upstash or a GitHub OAuth app:

```bash
python local_preview.py
```

Then open `http://localhost:8000` (converter) or `http://localhost:8000/admin-panel` (admin dashboard). Use `--as-stranger` to confirm a non-owner GitHub ID gets `404`.

### Optional integration test

After installing the app dependencies in a disposable environment:

```sh
python -m pip install 'fakeredis[lua]' playwright
python -m playwright install chromium
python check_insights.py
```

This exercises the real Python HTTP handler and two Chromium profiles. GitHub responses and Redis with Lua are simulated. Set HTTP_ONLY=1 to skip Chromium or CHROMIUM to an installed executable path. Never use real credentials for this test.
