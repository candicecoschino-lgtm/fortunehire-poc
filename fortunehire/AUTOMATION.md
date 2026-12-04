# Official job collection pilot

The collector reads published XML sitemaps, official individual JobPosting/page data, and explicitly reviewed public job-search interfaces for the 73 employers enabled in public/data/job-sources.json. See FEED-EXPANSION.md for the audit and remaining work. It does not call excluded endpoints, sign in, collect applicant information, or use a paid provider. It checks crawler rules on every run and stops on access denial or rate limiting.

## Scope and schedule

Show only employer postings dated within the last 14 days, including a posting exactly 14 days old. Unknown dates and future dates are excluded. This uses the employer's posting date, not a LinkedIn date or the collector's last check. Both collection and browser filtering enforce the window. Aging out is separate from an employer closing a role; window exclusions are counted in the status record. A new review never resets a job's original posting date.

This is a bounded US pilot, not complete coverage of the connected employers. Each run considers up to 20 new sitemap candidates per employer and rechecks existing active pilot jobs. Non-US candidates are skipped. There is a cap of 100 tracked active jobs per employer. Sitemap ordering and numeric posting identifiers prioritize discovery; they do not prove posting dates. The published job's date controls the site's date ordering. The status JSON records discovery counts, checks, additions, changes, closures, skipped geography, errors, and last successful checks.

GitHub Actions runs at 10:17 and 22:17 UTC daily and can be run manually through **Actions → Refresh official jobs → Run workflow**. Scheduled runs can be delayed by GitHub. It requires no employer credentials or extra dependency packages. The existing Netlify connection publishes data commits. The workflow validates before committing and does not force-push across concurrent user edits.

## Job lifecycle

- New: validate employer host, requisition identity, structured posting, and explicit US location before publication.
- Changed: replace fields from current employer evidence, keeping the stable employer/requisition ID. A source hash detects edits without retaining full descriptions.
- Closed: honor structured expiry, or require two HTTP 404/410 checks at least six hours apart. Sitemap absence alone never closes a job. An exact missing response hides the job from active search while closure confirmation is pending. A successful individual check restores availability. A bulk closure guard retains previous jobs when missing responses could indicate an outage.
- Conflicting dates: a deadline before the employer's own posting date is flagged in the listing's source note, left unverified, and never used to declare the job closed.
- Failure: preserve the previous record and its last successful check date. Invalid pages and access failures never refresh freshness. Existing seven-day expiry continues to hide stale records.
- Interrupted downloads: retry up to three times with short delays. Access denials and rate limits stop collection immediately. A persistent failure still marks the workflow failed and retains previous records; failure notifications remain enabled.
- Unknown: do not infer remote eligibility from a job's title or office address, pay scope from another state, or job type from generic benefits language. Conservative extraction means some filters remain unspecified even when a human could interpret the description.
- Pay: read structured pay and employer-specific published pay paragraphs. Explicit hourly/annual ranges can support numeric filters when their geography is clear. Display other published bands verbatim with their labels and scope, without guessing a period or combining different level/location bands into one numeric range. Citi primary-location ranges never apply to a secondary state. Displayed pay can therefore be available even when a numeric pay filter cannot safely use it.
- UHG wording: handle salary-for-this-role statements, visible Travel: Yes percentage labels, and explicit nationwide telecommuting. Generic home-internet requirements do not restrict states. Actual state/radius residency restrictions prevent a nationwide assumption. An unqualified role-wide pay range on a confirmed nationwide U.S. role is not restricted to its listed office address.
- Unsupported new candidates: quarantine without publication and retry after 24 hours. Warnings remain in the public status record. An unparseable existing listing is a check failure and retains its prior successful check date.

## Validation

Run `python -m unittest discover -s test -p 'test_*.py' -v`, `npm test`, and `node scripts/validate-jobs.mjs`. Lifecycle fixtures are explicitly synthetic and are never published. The original 22 reviewed roles remain filter regression fixtures; the current production dataset is validated separately. Live runs prove connectivity and current field extraction. Simulated lifecycle tests prove handling of changes and closures; observing a real employer change over time requires later runs.

For an interrupted run, open the GitHub Actions **Check employer postings** step and look for `refresh_progress` JSON lines. The collector flushes each event to the step log as it happens, before it writes the final report. The start event lists every selected source. Per-source events report worker queue time, shared ATS lock wait, setup and discovery, planned and processed existing and new posting checks, retries, errors, and final counts when available. These events describe in-progress work. The validated publication step determines what reached the catalog.

Check `public/data/collection-status.json` and the workflow summary after each run. If coverage is reliable, increase scope deliberately and add adapters rather than removing the pilot limits silently.

## Shared format handling

The source registry records the exact reviewed career host and broad sector group for each employer. Sitemap indexes and translated routes are deduplicated by posting identity, with English preferred. Encoded HTML descriptions are decoded before interpreting labeled work arrangements and pay text. Generic company-wide boilerplate does not establish a role’s arrangement. Location-dependent and period-ambiguous published pay stays visible without inventing a numeric filter value. Independent hosts may collect in parallel, with each host still paced separately. Code pushes refresh existing records; scheduled and manual runs consider new candidates.
See ARRANGEMENT-REVIEW.md for role declarations, structured location labels, false-positive protections, and bounded remote discovery hints. URL hints prioritize inspection only; they never set a job category or eligibility.

Current feed coverage is recorded in [company-feed-status.json](public/data/company-feed-status.json). Earlier checks are documented in [COMPANY-FEED-STATUS.md](COMPANY-FEED-STATUS.md). Select State-restricted remote for jobs limited to specified states. Select both remote options to include all remote jobs.

## November 14 public portal readers

Humana uses its current canonical JobPosting pages. Verizon reads the public server-rendered role metadata and scoped description, using DisplayDate rather than UpdateDate. Explicit role work-model statements drive arrangement; mobile/field work is not automatically hybrid. Dell and Kroger use the credential-free public Oracle search and individual requisition details linked by their career portals. Discovery reads at most 60 recent candidates and retains only U.S. rows; every selected job page is checked separately. Kroger’s separately reviewed Oracle data host has its own crawler-rule check and pacing. Never use internal qualifications or responsibilities in published descriptions. External posting timestamps with an explicit offset are converted to the site’s New York calendar date.

Humana’s explicitly labeled annual base range can drive the pay filter; mixed per-visit compensation remains text. Verizon’s explicit annual location range can drive it. Missing periods and ambiguous scopes remain unverified.

Valero uses the query-based public Taleo job ID. Display fields are read from the employer’s explicit field map without executing scripts; repeated UI-control fields are ignored, while conflicting job fields are rejected. Posting dates and primary U.S. locations are verified independently. Discovery covers only roles featured on Valero’s official career page. Costco’s numeric public posting IDs are distinguished from requisitions, but the feed stays disabled: all twenty inspected roles were too old for the posting window. No sitemap modification date is substituted for an employer posting date.

Workflow health: an explicit upstream HTTP 5xx response or a tenant-matched official Workday outage redirect produces a warning and remains in the published source-error report and site banner. It retains previous job verification dates. Authentication/access problems, identity errors, missing diagnostics, failed tests, and invalid publication data still fail their checks. This separates employer availability from code/data validation without claiming every source refreshed successfully.

Workday outage redirects are recognized only for the exact HTTPS vendor outage host/path and matching employer tenant. They are never followed. All other cross-host/protocol redirects remain rejected; a generic empty discovery result remains a failure requiring investigation.

## Additional public searches — November 14

Amazon uses the credential-free public /en/search.json recent-results interface and an independent base_query job-ID lookup for older tracked roles. Every record is checked against the individual role page’s ID and title; metadata title whitespace is normalized. Posting dates come from the employer’s posted_date value, never updated_time. Pay is taken from the scoped role page, because search descriptions omit some pay information. Explicit single-location USD hourly/annual base bands support numeric filtering; mixed locations and pay components remain text. An office-location type is not used to invent a work arrangement.

Costco uses the public /api/jobs interface sorted by posted_date, then checks individual JobPosting dates. The earlier sitemap sample consisted of older evergreen roles; sorting by genuine posting date found four eligible roles. Explicit hourly Salary Range labels support pay filtering; experience/year-dependent intern wages remain text.

UPS uses employer-published eagerLoadRefineSearch data from the current U.S. search page. UUIDs and canonical UPBUPSGLOBAL identifiers resolve to the same posting; missing requisitions are labeled public posting IDs. Role JobPosting dates control eligibility; the separate dateCreated field is not substituted. A matching jobDetail.openingPayRate with an explicit hourly period and a single U.S. state supports a starting-rate pay filter.

The exact Salesforce robots redirect to its own corporate HTTP 404 page is followed only for robots retrieval, following RFC 9309 sections 2.3.1.2–3: https://www.rfc-editor.org/rfc/rfc9309.html#section-2.3.1.2 . Job redirects retain the strict host restriction. The Salesforce feed is now enabled after individual-role and public-details verification; access denials are not bypassed.

## Fannie Mae — November 14

For one explicitly U.S. office, retain the state from the employer sitemap URL when the canonical role URL drops it. Keep the employer office name; multiple ambiguous offices remain unpublished. Generic TELECOMMUTE metadata conflicts with the portal’s office policy, so only explicit role labels establish Hybrid or Remote. Annual Pay Range labels may appear inside a paragraph; numeric filtering requires an explicit annual period, one unique range and one state. Initial collection and independent repeat refresh must both pass.

## Apple — November 14

Read direct public /en-us/details/<job-location-id>/<slug> links from the search page. Decode the literal JSON string assigned to __staticRouterHydrationData with JSON parsers; never execute employer JavaScript. Match the full jobNumber and selectedLocation.postingIdentifier. Require an active U.S. city/state and the matching location-specific postingPostLocationData.en_US entry. Ignore changing general postingDateMeta/longPostingDate fields. Country-wide retail pipelines are excluded. Include only selected-office pay and deadline footers. Do not infer Remote from homeOffice or annual pay from the size of a dollar range. Exact robots-only corporate redirect hops end at verified HTTP 404; job redirects remain host-restricted.

## Salesforce — November 14

The public corporate careers page loads https://a.sfdcstatic.com/digital/xsf/careers/prod/jobs_1.json. This complete credential-free employer snapshot supplies requisition IDs, original posting dates, countries and exact Workday application URLs. Require matching Count/Total_Jobs/entry count and a snapshot fetched within 24 hours. Validate the Salesforce tenant and requisition in every URL. Use snapshot dates only to prioritize discovery; individual Workday JobPosting dates control publication. Initial collection and independent repeat refresh each verified nineteen jobs without errors or warnings.

Parse explicit U.S. state/city labels such as New York - New York. Generic TELECOMMUTE tags are not enough to label these roles remote. Location labels alone do not establish the work setting. Office - Flexible means Hybrid; Remote Home-Based establishes Remote, subject to conflicting explicit role declarations. State-restricted eligibility is inferred from explicit Remote location labels only after the role work setting is verified as Remote. Office addresses alone do not establish remote eligibility. Keep multiple location-dependent pay bands as published text when they cannot support one numeric range.

IBM research resolved the published two-hop robots redirect using RFC 9309 sections 2.3.1.2 and 2.3.1.5: https://www.rfc-editor.org/rfc/rfc9309.html . The API search works but individual role requests receive an explicit robot-verification challenge; IBM remains disabled. Delta remains disabled during its announced career-site maintenance.

### Salesforce role-details verification

The individual role page loads the public GET /wday/cxs/salesforce/External_Career_Site/job/<posting-id> interface, allowed by the employer robots policy. Require matching requisition, title, original posting date, posting-site ID, application host and explicit posted/canApply flags. Preserve additional U.S. location labels. Use the employer remoteType field rather than a primary location name to set Hybrid/Remote/On-site; conflicts remain unknown. Employer explanation: https://www.salesforce.com/news/stories/hybrid-workplace/ .

Code pushes cancel an outdated in-progress refresh in the same group so old code cannot publish stale classifications or fail when trying to overwrite a newer commit. Scheduled/manual runs remain serialized.

## NVIDIA and Home Depot — November 15

See FREE-SOURCE-VERIFICATION.md for verified free public interfaces, field provenance and request limits. Crawler rules use RFC 9309 longest-match precedence; explicit Allow rules can permit career paths under a general exclusion. Excluded paths, security challenges and HTTP 403/429 still stop collection. Home Depot uses distinct public posting IDs for shared store requisitions. Employer soft-404 and exact empty per-ID Oracle lookups enter the same two-check/six-hour missing guard; generic errors and malformed results do not close jobs.

JPMorgan has a user-approved source-specific public-job policy: maximum five new candidates and twenty tracked jobs, minimum two-second pacing, strict public-route allowlist. Its unavailable robots.txt HTTP 403 exception does not apply to other employers or actual job denials. Published exclusions, rate limits and challenges stop requests.

## User-selected location-based On-site classification

As of November 17, 2026, a posting with physical city/state locations and no stated work arrangement defaults to On-site after employer evidence is extracted. It carries arrangementBasis: listed-location and a disclosed arrangementNote; it is not an employer-stated On-site assertion. Explicit Remote and Hybrid evidence takes priority. Remote placeholders and unresolved worksite conflicts do not receive this default. See LOCATION-WORKSITE-POLICY.md.

## Explicit part-time titles

An employer title stating Part-Time or Part Time is classified as Part-time, including parenthetical, case and common Unicode hyphen variants. The role title takes priority over generic employment-type metadata. Benefits text, PT and hour counts alone do not supply this classification. Title evidence is retained and normal refreshes apply the same rule. See TITLE-EMPLOYMENT-VERIFICATION.md.


## Intuit, Spectrum, and Uber — November 22

Intuit uses its [official public jobs search](https://jobs.intuit.com/en/search-jobs). Charter Communications uses the [Spectrum retail jobs category](https://jobs.spectrum.com/category/retail-jobs/4673/21675/1), which is linked from the official career site and allowed by its crawler policy. This sample covers the first retail category page. Uber uses its [official jobs sitemap](https://jobs.uber.com/en/jobs/sitemap.xml), linked from the sitemap declared in its crawler policy. The collector checks those policies and uses its standard per-host pacing. Discovery reads one page or sitemap per employer and checks up to 20 new candidate roles.

Each role must have matching official structured posting data, verified U.S. geography, and a requisition-specific employer application route. The published URL is the employer's exact role page, which presents the application. Intuit uses its linked Avature tenant, Spectrum uses its linked iCIMS tenant, and Uber uses the Oracle application path included in its individual role data. Generic destination URLs are quarantined. Spectrum compares the labeled date on the public posting with its structured date and retains the earlier employer date when they differ. Missing or conflicting visible dates fail verification. Sitemap and posting IDs prioritize discovery. The posting evidence determines freshness.

These sources preserve unspecified employment type and work arrangement. All three use the existing deduplication, closing-date, repeated missing checks, bulk-closure guard, and failure retention rules.

## OpenAI, Perplexity, and Anthropic — November 22

[OpenAI](https://openai.com/careers/search/) and [Perplexity](https://research.perplexity.ai/en-GB) link to their public Ashby boards. The collector reads the listed board inventory, then verifies the employer and posting ID on the public role and application pages. Only each role's explicit JobPosting date is used for freshness. The inventory supplies no posting dates, so new links are prioritized by first observation and every candidate must pass the normal freshness check. The two tenants share one paced client. An access denial or rate limit stops further requests to the shared host for that run.

[Anthropic](https://www.anthropic.com/careers/jobs) links to its Greenhouse board. The [public Job Board API](https://docs.greenhouse.io/job-board.html) supplies the original `first_published` timestamp and role detail. Each candidate must match the employer, individual page title, and application form. U.S. locations are limited to verified office labels, and duplicate employer requisitions are quarantined. Employment type stays unspecified where the employer does not supply it.

Each new feed is capped at 40 active jobs and 20 new candidates per run. Brown & Brown's employer-linked Workday host returned HTTP 429 to the collector's crawler-policy request, so its feed remains disabled.

## GE Vernova and ServiceNow — November 22

[GE Vernova](https://careers.gevernova.com/jobs?filter%5Bcountry%5D%5B0%5D=United+States+of+America) uses two pages of its public U.S. careers search. The role page supplies the labeled posting start date, closing date, job type and matching Workday application. If role text names an earlier posting date, the earlier employer date controls freshness. When an internship title names an already-past summer, the role is quarantined for review. City placeholders do not create search locations.

[ServiceNow](https://careers.servicenow.com/sitemap.xml) uses its published sitemap, individual JobPosting data, and matching ServiceNow SmartRecruiters application links. Sitemap dates only prioritize discovery. Per [ServiceNow’s work-persona definitions](https://careers.servicenow.com/life-at-servicenow/), Flexible maps to Hybrid, Required in Office to On-site, and Remote to Remote. Roles labeled Flexible or Remote retain that evidence and remain unspecified in the single-arrangement filter.

Both sources require a matching individual role and application. Existing validation and lifecycle rules apply. The classifier uses role duties to distinguish ServiceNow’s application software engineers and GE Vernova’s materials-process internship. GE Vernova tool crib roles are categorized under Supply Chain & Logistics.

## Cresta, Ramp, Rippling, and Slalom — November 30

Cresta uses the public Greenhouse board API and the matching individual posting and application form. The original `first_published` timestamp controls freshness. An explicit U.S. Remote label verifies country and work arrangement. State eligibility requires separate employer evidence.

Ramp's corporate careers page publishes an inventory of exact Ashby posting and application links. The inventory's publication timestamp orders discovery. The individual JobPosting date controls freshness. Ramp's explicit `Remote (US)` label means nationwide remote unless the individual posting states a restriction. When the board also lists U.S. offices, the same posting matches on-site and hybrid in those office states. The individual Ashby workplace setting applies to postings without those combined options.

Slalom uses the U.S.-English sitemap listed by its public career portal. The individual page must match the canonical public posting ID, Slalom page title, role heading, JobPosting date, and exact Apply route. Sitemap modification dates order discovery. A city/state label confirms the listed office, with job arrangement left unspecified where the employer gives no work setting.

Rippling's corporate open roles page links to its public ATS. The inspected ATS pages lacked an original publication date, so the source remains marked verification-needed.

For a local review of these sources, run `python scripts/collect_jobs.py --company cresta --company ramp --company slalom` from the FortuneHire directory. A scoped refresh leaves other employers' records and résumé qualification data alone. Run the normal validator against the resulting local preview data.

## Stripe — December 1

The collector matches the public Stripe careers index to its employer-linked Greenhouse Job Board inventory by posting ID. It uses the earlier of the original Greenhouse publication date and the verified date on Stripe’s individual role page. A listing must have a matching title and posting ID across the official role and Stripe-hosted application. The application must contain the exact Greenhouse form for that posting. The published URL opens that application. Both exact routes are checked before publication, and the normal unavailable-posting and retry rules apply.

Stripe’s U.S. office labels supply verified city and state locations. An explicit U.S. remote label establishes the work arrangement. The listing’s remote distance policy and any explicit role restrictions limit eligibility, so a radius condition alone does not put the role in the Michigan state filter. Office labels leave the arrangement unspecified unless the role provides additional evidence. The regular 14-day window and per-run limits apply.

## Supabase

Supabase uses the public careers inventory for discovery and its employer-linked Ashby tenant for individual role and application verification. Inventory publish timestamps prioritize checks. The exact Ashby role's employer-posted date controls freshness. Remote, USA supports nationwide eligibility where the role lists no restriction. Global and Americas listings keep state eligibility unknown unless the employer provides more specific evidence. The Ashby tracking and per-run collection caps still apply.


## Chime and Reddit

The employer-linked Greenhouse boards provide discovery and first-published dates. Each candidate must match the employer, title, posting ID and application form on its individual page. Chime’s older Greenhouse links normalize to the exact posting on the current board. Both feeds key records by public posting ID because multiple locations can share one employer requisition. Reddit’s explicit U.S. remote label supports nationwide matching subject to any residency limits stated on the posting.

## Chainguard, Temporal, and Cribl

The existing capped refresh checks Chainguard and Cribl against public Greenhouse first-published dates. Chainguard uses the individual Greenhouse application page. Cribl uses its exact employer-hosted application route with the matching Greenhouse posting ID. Temporal uses the public Ashby board for discovery and matches each role and application using Ashby’s posted date and role workplace field. Its inventory does not expose dates, so first-seen ordering prioritizes checks while role dates control publication. Regional labels establish U.S. scope only where supported. State eligibility stays unknown without precise employer evidence.

## ClickHouse, Grafana Labs, and Tailscale

ClickHouse uses the employer-linked public Ashby board and exact dated roles and application forms. The separate inventory API returned HTTP 401 during onboarding and is unused. Grafana Labs and Tailscale use the employer-linked Greenhouse boards and exact applications with original first-published dates. U.S. location labels prioritize Greenhouse discovery. Exact role text can narrow country-level remote evidence to an employer region or time-zone requirement. A regional or city label alone does not establish statewide eligibility. All three use the existing ATS pacing, tracking limits, and refresh schedule.

## Deel, Ashby, and Huntress

Ashby embeds its own public Ashby board. Discovery uses the listed U.S. locations and exact role and application pages verify identity and posted dates. Huntress uses its employer-linked Greenhouse board and original first-published dates. A role's Remote US location verifies the work arrangement. Region and time-zone restrictions still control state eligibility. Deel uses its public sitemap and exact individual overview URLs. The collector checks the portal’s crawler rules, then verifies the overview’s canonical URL, Deel JobPosting identity, original posting date, and U.S. location. Remote and state eligibility depend on the role’s work arrangement and restrictions. Deel’s outbound links say “View job on Deel” and open the verified overview. The collector does not fetch the portal’s application or API routes. Existing caps, pacing, scheduling, and closure checks apply.

## GitLab, TRM Labs, and ElevenLabs

GitLab uses the Greenhouse openings board and first-published date. Its separate Prospects tenant and expressions of interest are excluded. TRM Labs and ElevenLabs use their official Ashby boards and exact individual roles and application forms. The employer-posted JobPosting date controls freshness on Ashby. Explicit role text can narrow the ATS location label or override its workplace setting. State eligibility stays unknown where a metro or time-zone residency restriction cannot be verified at the state level. The existing ATS caps, pacing, and schedule apply.
