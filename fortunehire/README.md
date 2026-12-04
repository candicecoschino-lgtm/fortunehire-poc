# FortuneHire proof of concept

**Directory branding:** the company directory uses locally hosted official-site brand icons for 86 of the 97 reviewed employers. Adobe, ClickHouse, Cresta, Databricks, GitLab, Grafana Labs, Huntress, Intel, Slalom, Stripe, and Warner Bros. Discovery retain the initials fallback because a suitable icon could not be approved or obtained. Sources and review dates are recorded in `public/data/company-logos.json` and linked from each card. Icons load as they come into view; company initials remain the fallback if a file is unavailable. The directory makes no external logo-service requests. This visual update does not change job collection.

**Automation pilot:** 73 reviewed employers have enabled first-party career-page and public-search connections, with twice-daily GitHub checks and bounded U.S. collection. See [FEED-EXPANSION.md](FEED-EXPANSION.md) for the 52-employer audit and [AUTOMATION.md](AUTOMATION.md) for limits and lifecycle behavior. The company directory and connected job coverage are separate.

**Current product:** the main page is now an individual-job board with State and Work arrangement first, plus company, industry, sector, job type, posted minimum pay and travel filtering. See [JOB-BOARD-SPEC.md](JOB-BOARD-SPEC.md) for current behavior and [JOB-DATA-REVIEW.md](JOB-DATA-REVIEW.md) for coverage, sourcing and maintenance. The 97-company directory is preserved at `public/companies.html`. The directory-specific notes below describe that secondary page.

A static, independent employer directory. Search names and combine company, industry, headquarters state, and headquarters city filters. Open the employer's own career page to find jobs and work arrangements. No accounts, personal data, uploads, or tracking. Directory filters describe headquarters; job filters use evidence from individual employer postings.

**Coverage:** 97 reviewed employers, including 72 from the 2026 Fortune 500 and twenty-five additional companies. Every record links to its company profile and official careers page and shows its review date. Cards with verified Fortune 500 membership also link to the ranking source. No rankings, financial figures, or company descriptions are republished. Brand icons are sourced separately as described above.

## Preview and checks

Install Node.js 22 or later if needed. No package installation is required.

```sh
npm test
npm start
```

Open http://127.0.0.1:4173. Keep that terminal open while previewing; stop with Ctrl+C. Opening index.html directly is unsupported because the site fetches its JSON data.

## GitHub → Netlify

1. Sign in to GitHub and create a repository named `fortunehire-poc`. Choose visibility yourself. Initialize it with a README if uploading through the website. [GitHub instructions](https://docs.github.com/en/repositories/creating-and-managing-repositories/creating-a-new-repository).
2. Unzip the supplied source archive. Preserve its structure: the repository contains a `fortunehire` folder with `public`, `scripts`, `test`, `package.json`, and `netlify.toml`, plus `.github/workflows` at the repository root. Upload the `fortunehire` folder through **Add file → Upload files** if using the GitHub website. Hidden `.github` workflow files can be included using Git. The existing connected repository already has this layout; a backup does not need to be uploaded again.
3. Sign in to Netlify. Choose **Add new project → Import an existing project → GitHub**, authorize the intended repository, and select `fortunehire-poc`.
4. For this repository layout, set production branch to `main`, base directory to **fortunehire**, publish directory to **public**, and leave the build command blank. The publish directory is relative to the base directory. The included `fortunehire/netlify.toml` declares `public` as well. No environment variables are required. The existing FortuneHire deployment already uses this layout. [Netlify build settings](https://docs.netlify.com/build/configure-builds/overview/).
5. Deploy and open the assigned `https://…netlify.app` address. No purchased domain is needed. Review the account's plan/usage settings yourself; do not select paid upgrades for this prototype. [Netlify deployment instructions](https://docs.netlify.com/deploy/create-deploys/).
6. Run the smoke checks below on the deployed address. Share the repository URL and deployed URL in this chat so we can verify the actual deployment together.

Quick alternative: drag the **public** folder into Netlify's manual deployment flow. This publishes the site assets but does not establish continuous deployment from GitHub. Use the repository import for ongoing updates.

## Deployment smoke checks

- Header and cards load; there are 97 companies with no filters. Check desktop and a narrow phone window.
- Search `micro` → Microsoft; change case → same result.
- Clear. Select General Merchandisers + Washington → Costco Wholesale.
- Select Apple + Minnesota → no results. Clear all filters restores 97 cards.
- Select Atlanta → Coca-Cola, Delta Air Lines, Home Depot and UPS. This is headquarters filtering, not job location filtering.
- Sort Z–A. Copy the URL into a fresh tab and reload: selections, sorting and results persist.
- Tab through controls, open a source disclosure with the keyboard, and follow an official career link. It should open a new tab with the employer's site.
- Verify at least Apple, Walmart, and Microsoft career destinations after deployment. Review destinations for all added companies before accepting them.
- Open `/data/companies.json`, `/styles.css`, and `/app.js` at the deployed origin. Each must return content, not a hosting error.

## Expand the directory

Edit `public/data/companies.json`. Each entry requires a unique ID, name, sourced industry, headquarters city/state or a sourced headquarters note, list year, official career URL, company-profile source, membership source and review date. Confirm ownership of the destination through the corporate site, especially when using an external applicant-tracking domain. Store a specific verification note when there is an exception. Do not invent missing fields or use guessed `/careers` addresses. Recheck list membership for the chosen year. Run `npm test` after updates; update the coverage assertion and documentation when the verified record count changes. Filters derive from the data automatically.

Before calling the directory complete, verify all 500 records against appropriate sources and review permission to redistribute any third-party dataset used. The current UI deliberately avoids claiming that milestone. Metadata is a reviewed snapshot, not an automatic live feed. Headquarters can differ from operational locations and the employer's legal address.

## Layout

- `IMPLEMENTATION-SPEC.md`: concise scope and acceptance criteria.
- `public/`: everything Netlify serves; all assets are local and relative.
- `public/data/companies.json`: curated factual records and sources.
- `public/directory.js`: pure filtering, URL-state and validation logic.
- `test/`: Node's built-in tests. GitHub Actions runs these on pushes and pull requests.
- `scripts/serve.mjs`: local preview only, not a production backend.
- `netlify.toml`: publish directory and browser security headers.

GitHub Pages is also compatible when the contents of `public/` are published; Netlify is the primary V1 deployment target. No service-specific API is required.


Current feed statuses for all 97 directory companies are in [company-feed-status.json](public/data/company-feed-status.json). Earlier checks are documented in [COMPANY-FEED-STATUS.md](COMPANY-FEED-STATUS.md). Select State-restricted remote for jobs limited to specified states. Select both remote options to include all remote jobs.
