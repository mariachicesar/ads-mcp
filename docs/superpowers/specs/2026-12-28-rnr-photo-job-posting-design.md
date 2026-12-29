# RnR Electrician: Photo Job Posts to Instagram, Facebook and Google Business Profile — Design

Date: 2026-12-28
Business: RnR Electrician (`rnr-electrician`)
Status: approved by user 2026-12-28 (cities, already-posted photos and Meta
accounts still on working assumptions; see "Open items")
Builds on: `docs/superpowers/specs/2026-11-10-social-posting-workflow-design.md`,
`docs/superpowers/specs/2026-11-11-youtube-gbp-social-posting-design.md`

## Intent

El Cuis has a working flow: drop videos in a Ready folder, run
`/schedule-social`, approve one batch, and the posts go out on a schedule.
The user wants the same for RnR Electrician, from
`C:\Users\cesar\Desktop\RnR\Ready`, to Instagram, Facebook and Google Business
Profile (GBP).

Why (user's words): post "based on google search console and google analytics
data to get more conversions". For RnR a conversion is a phone call or a
contact form (GA4 key events `phone_click` and `contact_us`, plus GBP calls).
Baseline, 30 days to 2026-12-23: 6 phone clicks, 0 form submits, 1 GBP call,
7 US organic clicks from 7,362 impressions
(`Claude outputs/rnr-electrician-repull/README.md`).

The RnR folder is different from El Cuis: 98 photos and 3 videos, and most
photos have camera names (`PXL_20260831_011137442.jpg`). So this is a photo
workflow, not a video one.

## Goals

- One post per **job**, not per photo (user decision). Photos taken close
  together are one job: an Instagram carousel, a Facebook multi-photo post, and
  a GBP post with the best single photo. A one-photo job is a plain photo post.
- Same safety model as El Cuis: dry run for every post on every platform, one
  batch approval, then execute; nothing is queued before approval
  (CLAUDE.md standing rules 7-8).
- Same infrastructure: profile file, posting log, S3 media queue, the EC2
  runner (`scripts/run-scheduled-social.py`), slot picker, caption rule checks.
- Captions and post order are driven by demand data: Search Console queries
  and pages, GA4 top pages and page-by-city, Google Ads search terms (all
  read-only).
- Every post pushes a call: the RnR phone number in the Facebook and Instagram
  caption, a Call button on GBP, and a link to the matching RnR service page.
- Never post the same photo or job twice to a platform.

## Non-goals

- The 3 videos in the folder. The scan lists them as skipped with the reason
  "videos are not part of the RnR photo flow yet". (My call. The El Cuis Reel
  tools could take them later with little work.)
- TikTok and YouTube for RnR.
- Uploading job photos to the GBP photo gallery (`gbp_upload_photo`). Only the
  post photo.
- Any Google Ads or Meta Ads change. Ads tools are read-only here.
- Paid boosting of posts.
- Spanish captions. (My call: English only, like the existing RnR GBP posts.)
- Changing how El Cuis works.

## Anti-goals (failure even if it "works")

- Any change in El Cuis behaviour: its skill, profile, tests and scheduled
  queue must keep working exactly as today.
- A caption that states a fact nobody confirmed: the job's city, the
  customer, a price, a brand, an amperage, a permit. Claude only sees the
  photo. It may describe what is visibly in the photo and the service it
  relates to; anything else must come from the user.
- A photo that exposes a customer: GPS data left in the file, a readable house
  number, licence plate, face, or document.
- A caption naming a city RnR does not serve today, or treating the USC
  Village move as done (CLAUDE.md standing rule 3 is about ad geo targeting,
  but captions must not get ahead of it either).
- The same job posted twice, or two jobs that are really one.
- A post going out that the user did not see in the batch preview.
- The wrong phone number in a caption (see "Phone number" below).

## Constraints and existing pieces

- Photos live only on the user's PC. Anything published later runs on EC2 from
  the S3 media queue, so photos are uploaded to S3 at approval time
  (`shared/media_queue.put_image` already stores a JPEG by content hash).
- Scan today: `shared/social_scan.find_new_videos` only sees `.mp4`/`.mov`,
  and keys records by a "song key" taken from the file name. Camera file names
  give no usable key.
- Posting log: `shared/social_ledger.py`. Records live under `songs[<key>]`
  with `files` (content hashes) and per-platform state. `run_and_mark` derives
  the key from the file name; a job needs its own key passed in.
- Runner: `scripts/run-scheduled-social.py`. Its GBP publisher has El Cuis
  text hard-coded: the Spanish website line (`WEBSITE_LINE`), `language_code=
  "es"`, and "check the El Cuis Business Profile" in the unknown-outcome
  message. These must come from the profile.
- Instagram publishing today: `shared/instagram_publish.publish_reel` (video
  only). Facebook today: Reels and page videos only. GBP today:
  `gbp_schedule_social_post` takes a video and extracts a frame.
- Caption rules: `shared/caption_rules.check_caption` (hook, https link to
  the profile's `websiteDomain`, hashtags, a `serviceCities` city, phone).
- Config state for RnR (`clients/rnr-electrician.json`): GBP enabled with
  account and location ids, Search Console `sc-domain:rnrelectrician.com`,
  GA4 enabled. **Meta is disabled**: there is no RnR Page id, Instagram id or
  token. The GBP and Search Console edits to this file are uncommitted.
- GBP's API has no native scheduling and rejects phone numbers in post text;
  the Call button dials the listing phone.
- Platform limits the builder must check against current docs before coding:
  - Instagram: JPEG only; carousel item count limit (10 historically);
    allowed aspect ratios (4:5 to 1.91:1 historically; Pixel photos are 4:3
    and 3:4); images must be at a public URL (a presigned S3 URL works for
    Reels today).
  - Facebook: whether a multi-photo Page post can be natively scheduled, or
    has to be published by the runner at the slot.
  - GBP: photo size and format limits for local posts.

## Approaches considered

1. **Add photo job posts to the existing scheduler (chosen).** New scan,
   new photo publishers, same profile/log/queue/runner/approval flow. More
   code, but real carousels and every safety property El Cuis already has.
2. **Make a slideshow video per job and reuse the video scheduler.** Much
   less code and Reels get more reach, but jobsite slideshows look generic,
   there are no carousels, and GBP gets one extracted frame.
3. **Schedule by hand in Meta Business Suite; automate only captions.** Loses
   the single approval, the posting log and the duplicate protection.

The user chose 1 on 2026-12-28.

## How it works (decided parts)

### 1. Profile

New `social/profiles/rnr-electrician.json`, same shape as El Cuis plus what
photos need:

- `websiteDomain`: `rnrelectrician.com`
- `readyFolder`: `C:\Users\cesar\Desktop\RnR\Ready`
- `platforms`: `["gbp", "facebook", "instagram"]`
- `phone`: see "Phone number" below
- `serviceCities`: see "Cities" below
- `alwaysHashtags`: `#electrician`, `#losangeleselectrician`,
  `#rnrelectrician` (my call)
- `baselineCutoff`: a date before the oldest file, so everything in the
  folder today is a candidate. (My call: the user put these photos there to
  be posted.)
- Slots (my call, the user can change the numbers): Mon/Wed/Fri evening,
  default 18:00, window 17:00-20:00, plus Saturday 10:00. Four posts a week;
  the roughly 40 jobs in the folder last about ten weeks.
- A marker that this profile posts photo jobs, not videos (name left to the
  builder), plus the grouping gap in minutes (default 120).
- The per-business strings the runner needs for GBP: language (`en`) and the
  business name for messages.

### 2. Finding jobs

A new scan (next to `find_new_videos`, which stays untouched) returns jobs
instead of videos:

- Takes `.jpg`, `.jpeg` and `.png` files in the Ready folder (top level).
- Capture time per photo: the `PXL_YYYYMMDD_HHMMSS` file name, else the
  photo's EXIF capture time, else the file's modified time.
- Photos whose capture times are within the gap of each other form one job.
  With a 120-minute gap, today's folder gives 31 jobs from the 92 Pixel photos;
  the 9 named photos (solar, ADU, vents) group the same way.
- **The user's grouping wins.** In the batch preview the user can merge,
  split or drop jobs. Once a job is confirmed, its photo list and job key are
  written down (a small file; place and shape left to the builder) and later
  scans use that instead of re-guessing. This is what makes a job key stable.
- A job is matched to the posting log by the content hash of any of its
  photos, so a renamed or re-copied photo is still recognised.
- Each job reports `missingPlatforms`, like a video candidate does, so a
  failed platform is offered again on the next run.
- A job with more photos than the carousel limit: Claude proposes which to
  keep, shown in the preview.

### 3. Preparing photos

At approval time, on the PC, each chosen photo is turned into a clean JPEG
before upload:

- Rotated upright from its EXIF orientation.
- **All metadata removed**, GPS included.
- Resized to a sensible maximum (left to the builder), and fitted to the
  Instagram aspect range if the photo is outside it. Prefer padding to
  cropping away part of the work, and show the result in the preview.
- Stored in S3 under its content hash. Pixel "motion photos" (`.MP.jpg`) lose
  their embedded video here, which is what we want.

### 4. Looking at the photos

Claude reads each job's photos and proposes: a short job title (for example
"Panel upgrade", "EV charger install", "Recessed lighting"), the service it
belongs to, which photo is the cover, the photo order, and any photo to leave
out (blurry, near-duplicate, or showing a face, plate, house number or
document). All of it is a proposal in the preview. The user states the job's
city if they want it named.

### 5. Demand data and post order

Per run, each pull independently skippable, as in the El Cuis skill:

- Search Console, last 28 days, by query and by page.
- GA4 top pages and page-by-city, last 28 days.
- Google Ads search terms, last 30 days (read-only).

Used for three things:

- **Order.** Jobs whose service has search demand and a page sitting just
  off page one go first (from the baseline: fuse box, rewiring/panel,
  switch and outlet, EV charger, emergency service).
- **Link.** Each post links the matching real page on `rnrelectrician.com`
  that appears in the data (a service page, else the homepage, flagged). The
  link carries UTM tags (`utm_source=<platform>&utm_medium=social&
  utm_campaign=job-posts`, my call) so GA4 can show which posts lead to
  `phone_click` and `contact_us`.
- **Wording.** The hook uses the words people actually search.

### 6. Captions

Facebook and Instagram share one caption:

```
<Hook: what the job is, in search words>
<2-3 lines: what is visible in the photos and why it matters to a homeowner>

📍 <service area from the profile; the job's city only if the user gave it>
📞 <RnR phone>
🔗 https://www.rnrelectrician.com/<page>?utm_...

#hashtag #hashtag ...
```

The existing blocking rules apply unchanged: hook, https link to the
domain, hashtags, a service city, phone.

GBP gets its own text: hook first, 2-3 lines, no phone number, Call button.
The Call button is the only button, so the job's page link (same UTM-tagged
URL as the caption, with `utm_source=gbp`) goes in the text as a last line.
(My call.) That URL travels in the queue entry per post; the runner does not
use a fixed website line for RnR. El Cuis keeps its current link line.

**Cities in captions (my call).** A caption may name only cities in the
profile's `serviceCities`. If the user gives a job city that is not on the
list, the skill does not use it and says so; the user adds the city to the
profile first if they want it. The schedule tools take the job city as an
optional argument and block when it is not on the list.

**Batch size (my call).** One run fills the open slots in the next 28 days
(`horizonDays`), about 16 posts. The remaining jobs wait for the next run,
ordered by demand again at that time. Only the photos of approved posts are
uploaded. Voice follows
`servers/content-agent/brands/rnr-electrician.md`: professional, reliable,
direct. Licence claims use only what the user confirms (the 2026-12-26 GBP
post says "licensed C-10 contractor (Lic #1149012)").

### 7. Publishing

| Platform | What is posted | When it is sent |
|---|---|---|
| Instagram | Carousel of the job's photos, or a single photo | Runner at the slot, from S3 |
| Facebook | One Page post with the job's photos | Native scheduling if the Graph API allows it for multi-photo posts, else the runner at the slot |
| GBP | STANDARD post, cover photo, Call button | Runner at the slot, from S3 |

New write tools, each with the repo's dry run then `approval_id` contract and
the blocking rule checks (names are suggestions):

- `meta_ads_schedule_page_photo_post`
- `meta_ads_schedule_instagram_photo_post`
- `gbp_schedule_photo_post`
- `social_find_new_jobs` (read-only, on the `social` server)

The existing list and cancel tools must show and cancel these new entries.
Runner rules are the same as today: claim before publishing, retry only safe
errors, an unknown outcome leaves the posting log `queued` and tells the user
to check by hand.

A platform that is not connected (Meta, until the user links it) is reported
as "not connected" in the preview and skipped. It stays in `missingPlatforms`,
so those jobs are offered to it on a later run, in new slots.

### 8. The skill

A separate skill for RnR (my call), so the live El Cuis skill is not touched.
Suggested name `schedule-rnr-posts`. Same checklist shape: load context, find
jobs (stop if none), look at photos, slots, demand data, captions, dry runs,
batch preview with the photos shown, one approval, execute post by post with
a fresh dry run, report.

### 9. Setup the user does once

1. Confirm the phone number and the cities (below).
2. Link Meta for RnR: the Facebook Page, its Instagram professional account,
   and a token that can publish to both, stored in Secrets Manager like El
   Cuis (`docs/CREDENTIALS_AND_TROUBLESHOOTING.md`). Until then only GBP
   posts.
3. Deploy the runner change to EC2 (hash check per the troubleshooting doc).

## Open items that are the user's to decide

### Phone number

The GBP listing's primary phone is **(818) 430-4020**. But the five RnR GBP
posts from June 2026 show **(626) 922-0091**, which is the Mariachi El Cuis
number in `social/profiles/el-cuis.json`.

**Decided by the user on 2026-12-28: RnR's phone is (818) 430-4020.** The
user said this about the Google posts; my reading is that the same number
goes in the Facebook and Instagram captions, since it is the only RnR number.
The (626) number must never appear in an RnR post.

### Cities

Asked on 2026-12-28, not answered yet. Working assumption (my call): only
"Los Angeles" and "San Fernando Valley", the area named in the 2026-12-26 GBP
post, and none of the post-move cities from CLAUDE.md until the user confirms
the USC Village move.

The listing number is the confirmed one, so the GBP Call button is correct
and GBP posting is not blocked by the phone question.

### Photos already posted

Not known. The last five RnR GBP posts carry no photos, but Instagram and
Facebook may have photos posted by hand. If the user names jobs that were
already posted, the plan adds a one-time step that records those jobs as
done for those platforms before the first batch. If the user says none, no
step is needed.

### Meta accounts

Not known whether the RnR Facebook Page and Instagram professional account
exist and whether they sit under the same Meta app and login as El Cuis.
Working assumption (my call): build GBP first and test it live; build the
Facebook and Instagram publishers with unit tests against mocked Graph
calls; do the first live Meta test when the user has linked the accounts.

## Left to the builder

- Where the confirmed job list lives and its shape.
- Whether jobs reuse the `songs` records in the posting log with a job key,
  or get a parallel structure; either way El Cuis data and tests are
  untouched.
- Resize limits, padding colour, and the image library (Pillow is the
  obvious choice).
- Facebook native scheduling versus runner publishing, after checking the
  Graph API docs.
- How the runner gets the per-business GBP strings without changing what El
  Cuis posts.
- Order of work. Suggested: GBP first (it is connected and testable today),
  then Instagram and Facebook behind the Meta link.
