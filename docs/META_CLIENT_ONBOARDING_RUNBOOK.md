# Meta Client Onboarding Runbook

Use this runbook to prepare a client-owned Meta Ads setup before any campaign is created. It separates client assets from the agency integration and keeps all ad-account writes behind dry-run review and explicit approval.

## Asset Ownership

| Asset | Owner | Purpose |
| --- | --- | --- |
| Business Portfolio, ad account, Page, Instagram account, dataset/pixel | Client | Owns data, billing, tracking, campaigns, and ad spend. |
| Developer app and System User | Agency | Enables API access across authorized client assets. |
| GTM container | Client or authorized website operator | Installs and controls browser tracking. |

Do not create a developer app per client. Use the agency-owned developer app after the client grants the agency access. Do not place any token, app secret, or CAPI token in chat, repository files, or `.env` files that may be shared.

## Intake

Collect and confirm:

- Client display name, business key, backend tenant ID, website, phone, service area, and account owner.
- Total budget, campaign duration, primary objective, and written approval boundary.
- Existing ad account ID, Page, Instagram professional account, and dataset/pixel ID, if they exist.
- Booking or inquiry URLs for each supported language.
- Client-approved creative assets and only claims that can be substantiated.
- The conversion hierarchy: inquiry, qualified lead, booking deposit, and completed sale.

## Client-Owned Meta Assets

1. In the client Business Portfolio, create or confirm one ad account.
   - Record its ID, currency, time zone, billing owner, and administrators.
   - Do not create a second ad account when an existing client-owned account is suitable.
2. Create or confirm a website dataset/pixel.
3. Connect the dataset/pixel to the client ad account.
4. Install GTM on every website page, or use an approved direct Pixel installation if GTM is unavailable.
5. Install the Meta Pixel base tag through GTM.

## Event Design And Verification

Use distinct events for different levels of intent:

| Event | Valid trigger | Must not trigger on |
| --- | --- | --- |
| `PageView` | Base Pixel load | Not applicable |
| `Contact` | One click on the client phone `tel:` link | Address, menu, social, or unrelated links |
| `Lead` | One successful inquiry/message form confirmation, such as a `/contact/success` page | Form starts, generic button clicks, or phone clicks |
| `Purchase` | One completed paid deposit or booking | Page views, contact clicks, form submissions, or confirmation-page reloads |

Before publishing GTM, use Preview and Meta Events Manager Test Events to confirm each event fires exactly once for its intended action. Keep `Purchase` only when it represents a real payment and capture a value plus `USD` currency whenever the booking system supports it.

Publish GTM with a clear version name, for example `Meta Pixel: Contact, Lead, Purchase`.

## Agency Access And API Readiness

1. In the client Business Portfolio, add the agency Business Portfolio as a partner and assign only needed assets.
2. Start with read-performance/read access unless approved campaign management is needed.
3. In the agency Business Portfolio, create an Employee System User and assign the agency developer app.
4. Assign that System User only the authorized client ad account and dataset.
5. Generate a token with `ads_read` for reporting. Add `ads_management` only after campaign-write tooling, dry-run review, and client approval are in place.
6. Store API tokens and app secrets in AWS Secrets Manager at the client platform secret path. Validate read access before enabling Meta Ads in the client manifest.

New Meta Business Portfolios may temporarily prevent partner assignment. Do not bypass that restriction. Keep the client owner as direct administrator, continue tracking and draft planning manually, and return to this section when Meta lifts the restriction.

## Organic Posting Access (Facebook Page and Instagram)

Use this when a client wants scheduled posts on their Facebook Page or Instagram. It needs no ad account.

**How the project logs in to Meta.** One agency System User token on the agency developer app. It does not expire. There is no Facebook login to re-run and no per-client app. A client is connected by assigning the client's Page and Instagram account to that System User. The token itself does not change. (Checked 2026-12-28: token type `SYSTEM_USER`, scopes include `pages_show_list`, `pages_manage_posts`, `instagram_content_publish`, not limited to named assets.)

**Steps (the account owner does these in Meta; menu names can move):**

1. In Business Settings of the portfolio that owns the agency app and System User, add the client's Page: Accounts, Pages, Add. A Page admin approves it if the person adding it is not one.
2. Add the client's Instagram account: Accounts, Instagram accounts, Add, and log in as that account.
3. Make the Instagram account a professional account (Business or Creator) and link it to the Page (Page settings, Linked accounts, Instagram).
4. Assign both to the System User: Users, System users, pick the System User, Assign assets. Give the Page and the Instagram account content permissions (create and manage content).

If the client owns the Page in their own portfolio, they add the agency portfolio as a partner for the Page and Instagram account instead of step 1 and 2. Then do step 4.

**Verify before anything is stored or queued (read-only):**

- The Page id answers with its name and an `instagram_business_account` when read with the System User token.
- A Page access token can be fetched for that Page id.

Only after both pass:

1. Store the client's Meta config as its own secret at the client platform secret path (`page_id`, `instagram_user_id`, and the shared app and token values). Never put a token in chat, the repo or a shared `.env`.
2. Set `meta-ads` to enabled in `clients/<key>.json`.
3. Add `facebook` and `instagram` to `platforms` in `social/profiles/<key>.json` with `scripts/social-enable-platform.py`. Run it once per platform, with `--dry-run` first.
   - Add `--backfill` if jobs already posted elsewhere (for example on Google) should also go to Facebook and Instagram. Without it, jobs already in the posting log are never offered there.
   - Decide before the real run. The script refuses to run again for a platform it has already added, so the choice cannot be changed with it.
4. Deploy, then queue one test post per platform and wait until the owner sees it.

Each of these four is a write. Show a dry-run plan and get approval first.

**If the token still cannot see the Page after step 4:** generate a new token for the same System User with the same scopes and replace it in Secrets Manager. If Meta refuses an assignment (new portfolios can be blocked from sharing assets for a while), record what it says and do not work around it.

Known client accounts:

| Client | Facebook Page id | Instagram | Status |
| --- | --- | --- | --- |
| El Cuis | in the `el-cuis` Meta secret | @mariachielcuis | Connected |
| RnR Electrician | 61563439975837 | @rnr_sparky | Not yet assigned to the System User (2026-12-28) |

## Campaign Dry Run

Before a campaign is created, produce a written preview containing:

- Campaign name, paused-on-creation status, total budget, daily cap, and flight dates.
- Objective, conversion event, dataset, URL, language, CTA, geography, age, placements, and exclusions.
- One broad local audience before testing narrow interests.
- Separate ads for separate languages, each pointing to the matching-language destination.
- Approved copy, creative, and a list of claims intentionally excluded.

Use `Lead` when a verified inquiry confirmation exists. Use `Contact` temporarily only if lead volume is too low. Use `Purchase` for optimization only after reliable paid-booking volume exists.

Never publish or activate a campaign from the draft review alone. Obtain explicit approval immediately before each external write.

## Completion Checklist

- [ ] Client manifest and required non-Meta platforms are ready.
- [ ] Client-owned ad account and dataset are connected.
- [ ] Tracking events are live and correctly scoped.
- [ ] GTM container is published.
- [ ] Agency partner/System User/API access is ready, or the access restriction is documented.
- [ ] Campaign dry run has been reviewed.
- [ ] Explicit approval exists for campaign creation and, separately, activation/spend.