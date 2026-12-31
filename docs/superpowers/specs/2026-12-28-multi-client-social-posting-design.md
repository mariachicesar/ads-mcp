# Multi-client social posting: Facebook, Instagram and videos for RnR, reusable for any client

Status: approved by the user 2026-12-28.
Builds on `2026-12-28-rnr-photo-job-posting-design.md` (photo jobs to Google Business Profile, live).

## Intent

The user wants RnR Electrician to post to Facebook and Instagram as well as Google, and to post its videos. They also said the same workflow must work for other clients, and that clients differ in which platforms they have (not everyone has TikTok, YouTube or Facebook).

So this is one piece of work with two outcomes:

1. RnR posts photo jobs and videos to Facebook and Instagram.
2. Adding the next client is a matter of files and credentials, not new code or a new skill.

## Goals

- A client's profile (`social/profiles/<key>.json`) is the only place that says which platforms and which media a client uses.
- A platform the client does not list is skipped. It is never an error and never queued.
- RnR photo jobs go to Facebook (multi-photo post) and Instagram (carousel), next to the existing Google post.
- RnR videos go to Instagram Reels and Facebook Reels only.
- One generic skill, `schedule-posts`, runs the workflow for any business key.
- A written onboarding checklist for a new client.

## Non-goals

- TikTok and YouTube for RnR (RnR has neither).
- Videos on Google Business Profile for RnR. Google stays on photos.
- Paid ads. Organic posting only.
- Moving El Cuis to the generic skill in this work (see Approaches).

## Anti-goals

- Any change to what El Cuis posts today.
- A post that goes out with another client's text, link, phone or language.
- A post queued to an account the client did not list.
- The same job or video posted twice on one platform.
- A client-specific `if business_key == ...` in new code.

## Found in the code (2026-12-28)

- The Meta login in use can see one Page only, Mariachi El Cuis. The RnR Page (id 61563439975837) and Instagram @rnr_sparky are not reachable with it. RnR has `meta-ads` disabled in `clients/rnr-electrician.json` and no Meta secret.
- The token already has the permissions needed (`pages_manage_posts`, `instagram_content_publish`, `pages_show_list`). It only lacks access to the RnR Page.
- The local Meta server defaults to El Cuis through `.env` (`META_BUSINESS_KEY`, `META_INSTAGRAM_USER_ID`). EC2 resolves config per business from Secrets Manager.
- The runner still holds El Cuis text as fallbacks (`WEBSITE_LINE`, language `es`, name "El Cuis") and one `businessKey != "el-cuis"` check. These were kept on purpose so El Cuis did not change.
- The video tools (`meta_ads_schedule_instagram_reel`, `meta_ads_schedule_page_reel`, `social_find_new_videos`) take a business key already, but captions, rules and the skill around them are written for El Cuis.

## Approaches

**A. Profile-driven core, one generic skill, El Cuis left on its own skill for now (chosen).**
New code reads everything client-specific from the profile. A new `schedule-posts` skill runs any client. RnR moves to it. El Cuis keeps `schedule-social` until the generic skill has run a few real batches, then moves in a separate, small change. Trade-off: two skills exist for a while.

**B. Add Facebook and Instagram to the RnR skill only.**
Fastest for RnR. But the third client would need a third skill and a third round of copy and paste. This is what the user asked to avoid.

**C. One generic flow now, El Cuis included.**
Cleanest end state. But El Cuis has posts queued through January 10 on five platforms, and a change to its path now risks the live schedule for no gain this week.

Why A: it meets the reuse requirement for every new client and puts no live El Cuis post at risk.

## Design

### 1. The profile is the switch

New and existing profile keys used by all tools:

| Key | Meaning | RnR value |
|---|---|---|
| `platforms` | Platforms this client posts to | `["gbp", "facebook", "instagram"]` |
| `media` | `"videos"`, `"photo-jobs"`, or `["photo-jobs", "videos"]` | both |
| `videoPlatforms` | Platforms that take this client's videos (default: all listed that support video) | `["facebook", "instagram"]` |
| `language` | Caption language(s) | `"en"` |
| `displayName`, `phone`, `websiteDomain`, `alwaysHashtags`, `serviceCities`, `blockedCities`, `slots` | As today | as today |

Rules:
- Every schedule tool refuses a platform that is not in the client's `platforms` with a clear message. The skill never calls it in the first place.
- `platformStarts` (used by El Cuis to stop old videos flooding a newly added platform) is set when a platform is added to an existing client, with the existing `scripts/social-enable-platform.py`.
- No new code branches on a business key. The existing El Cuis fallbacks in the runner stay as they are and are not extended.

### 2. Facebook and Instagram photo posts

One new write tool on the `meta-ads` server, same contract as every other write tool (dry run, approval id, rule checks, 15-minute approval):

`meta_ads_schedule_photo_post(business_key, platform, job_key, files, scheduled_time, caption, link=None, job_city=None, approval_id=None)`

- `platform` is `facebook` or `instagram`.
- `files` are the photos to show, in order, cover first. At most 10.
- Photos are prepared with the existing `shared/photo_prepare.py` (upright, resized, no metadata). Instagram photos are padded to fit its allowed shapes (4:5 to 1.91:1), all photos of one carousel to the same shape.
- Prepared photos are uploaded to the media bucket at execute time. The queue entry lists them. The runner publishes:
  - Instagram: one photo as a single image post, two or more as a carousel.
  - Facebook: one Page post with all photos attached.
- Rule checks: schedule window, platform is in the profile, account reachable (the Page, and the Instagram account linked to it), photo count and shape, caption hook, caption length, blocked cities, job city, site link (Facebook), job not already queued or posted on this platform, photo not logged under another job.
- Captions: Facebook may carry the link and the phone number. Instagram carries no link (links are not clickable there), ends with the profile hashtags, and may carry the phone number.
- The posting log already keys by job and platform, so Google, Facebook and Instagram are tracked separately for one job. A job posted to Google earlier is offered again for the platforms it still misses.

### 3. Videos for photo-job clients

- The scan returns videos as their own items (today it lists them as skipped). A video is one post.
- Videos go to `videoPlatforms` only. For RnR that is Instagram Reels and Facebook Reels, using the existing reel tools.
- The existing video tools get the same profile checks as above (platform listed, video allowed on it) and take their link text, language and business name from the profile or the call, never from El Cuis defaults. A client without the needed profile values is refused, not defaulted.
- The Google video tool keeps refusing clients whose `videoPlatforms` leaves out `gbp`.
- Slots: a video takes a slot like a job does. The skill does not put a video and a photo job from the same visit on the same day.

### 4. One generic skill

`schedule-posts` (argument: business key). It reads the profile and the brand file and then runs the same steps as today: failed-post check, scan, look at media, demand data, slots, captions per platform, dry runs, one batch approval, save groupings, execute, report. Per step it uses only the platforms and media the profile lists.

- `schedule-rnr-posts` becomes a short pointer to `schedule-posts rnr-electrician`.
- `schedule-social` (El Cuis) is not touched.
- Hard rules stay: nothing queued before approval, one post first on a newly connected platform, no unconfirmed facts, blocked cities, no changes to ads.

### 5. Onboarding a new client

A checklist in `docs/`, and nothing else to build:

1. `clients/<key>.json` with the platforms enabled and their ids.
2. Secrets in Secrets Manager per platform.
3. `social/profiles/<key>.json` (platforms, media, slots, cities, phone, hashtags, Ready folder).
4. `servers/content-agent/brands/<key>.md` (voice, key messages, rules).
5. Deploy, then one test post per platform.

### 6. Connecting RnR to Meta (needs the user)

1. The user gives the project's Meta app access to the RnR Page and @rnr_sparky (re-run the Facebook login for the app and tick the RnR Page and its Instagram account, or have the login that manages the Page do it).
2. @rnr_sparky must be a business or creator account linked to that Page.
3. Then: store the RnR Meta config as its own secret (Page id, Instagram account id, token), enable `meta-ads` in the client file, and prove it with a read call before anything is queued.

## Calls I made

- Phone number allowed in Facebook and Instagram captions (the no-phone rule is specific to Google, where the Call button dials it).
- All platforms for one job share one slot.
- Carousel and multi-photo posts show up to 10 photos, cover first. Photos beyond 10 are logged with the job and not shown.
- RnR keeps the Mon/Wed/Fri 6 PM and Saturday 10 AM slots for all three platforms.
- El Cuis moves to the generic skill later, as its own change.

## Order of work

1. Profile checks and the Facebook and Instagram photo tool, with tests. No account needed.
2. Videos for photo-job clients.
3. The generic skill and the onboarding checklist.
4. RnR Meta onboarding and one test post per platform, once the user has granted access.

## Left to the builder

Exact padding colour for Instagram, the queue entry field names, and how the scan labels videos, as long as an older runner fails closed on a new entry type (as the Google photo entries do).
