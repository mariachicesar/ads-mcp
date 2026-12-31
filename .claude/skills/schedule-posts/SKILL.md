---
name: schedule-posts
description: Use when the user asks to schedule social posts for a client other than El Cuis, names a business key (for example `schedule-posts rnr-electrician`), or asks to queue job photos or videos to Google Business Profile, Facebook or Instagram. Reads the client's profile, finds new photo jobs and videos in the Ready folder, writes captions from what the media shows, assigns slots, and queues posts after one batch approval.
---

# Schedule social posts for a client

Argument: the business key (`<key>` below). If none is given, ask.

This skill is for clients whose profile lists `photo-jobs` in `media`. The `schedule-social` skill serves one client only, `el-cuis`. If `<key>` is that client, use it. For any other profile without `photo-jobs` in `media`, stop and say that no skill covers videos-only clients yet. Organic posting only.

One job is one visit's photos. It becomes one post per platform. One video is one post per video platform.

## Hard rules

- Nothing is queued before the user approves the batch (CLAUDE.md rules 7-8). Dry runs only until then.
- Use only the platforms in the profile's `platforms`. Videos go only to `videoPlatforms`. Never call a schedule tool for a platform the profile does not list, even if asked. Say it is not set up for this client.
- One post first. On a newly connected platform, queue exactly ONE post on that platform, then stop. Queue more only after the user says they see it there. Do the same for the first video on a platform. If you do not know whether that has happened, ask.
- Before the first execute on a platform, ask the user to confirm the deploy checklist in `docs/SOCIAL_CLIENT_ONBOARDING.md`. Skip the question only if this conversation or a project doc records that it has been confirmed for this client and platform. When unsure, ask. A matching runner hash alone is not enough. Dry runs are always fine.
- Never state a fact that is not visible in the media and that the user did not give: city, customer, price, brand, rating or size, permit or licence. State a licence claim ("licensed", a licence number) only if the user confirms it.
- Captions name only `serviceCities`. Never use a `blockedCities` name, and do not link to a page about one.
- Use only the phone in the profile. Never use another number.
- Write in the profile's `language`. If `language`, `displayName` or `phone` is missing, stop and say which.
- Google post text has no phone number. The Call button dials it.
- Ads tools are read-only here. Never change a Google Ads or Meta Ads setting. Follow the client's protected rules in CLAUDE.md and in the brand file.
- If a data tool fails, report it in the batch preview and skip it. Never block on it.
- Never edit a scheduled post without a new dry run and approval.

## Checklist

### 1. Load context
Read `social/profiles/<key>.json` and `servers/content-agent/brands/<key>.md`. If either is missing, stop and point to `docs/SOCIAL_CLIENT_ONBOARDING.md`.

Note `platforms`, `media`, `videoPlatforms`, `language`, `serviceCities`, `blockedCities`, `phone`, `websiteDomain`, `alwaysHashtags`, `hookMaxChars`, `slots`. This skill can post photos to `gbp`, `facebook` and `instagram`, and videos to `facebook` and `instagram`.

If a tool or parameter named here is missing, the local server is running old code. Ask the user to reconnect it (`/mcp`).

### 2. Failed posts, then scan
First call `meta_ads_list_scheduled_social(business_key="<key>", states=["failed"])` (server `meta-ads`). It lists failed queue entries only. Facebook Reels and Page videos never make a queue entry, so they are not in this list. The check after the scan covers them. Then call `social_get_posting_log(business_key="<key>")` (server `social`). For each failed entry, find its log record: by `jobKey` for a photo post, or by the record whose `files` holds the entry's `videoSha256` for a video.

Check each entry against the record for its own platform:
- If that record is `queued` and its `ref` is not this entry's `id`, there is a newer post. Do not report the entry again.
- Report every other failed entry with its `lastError` before planning the batch.
- If that record is `queued` and its `ref` is this entry's `id`, the outcome is unknown. Follow "Unknown outcome" in step 11.

Then call `social_find_new_jobs(business_key="<key>", previews=true)` (server `social`). It returns `jobs` and `videos`.
- Nothing in either: say there is nothing new and STOP. Do not pull any data.
- List `skipped` files and why.
- A `jobKey` or `videoKey` is only an id. Do not read the date or time of the work from it.

Then check every video in `videos` for a failed Facebook post. Look in the posting log you just read, at `data.songs[<videoKey>].platforms.facebook`. This covers Facebook Reels and Page videos. If its `state` is `failed`, Meta refused the post or nothing was uploaded. It is a definite failure: report it, and plan the video for Facebook again. A video whose outcome is unknown stays `queued`, so the scan does not offer it for Facebook.

### 3. Look at the media
Read the `preview` of every photo of every job, not the original. The preview is a small copy. Read the original (`file`) only when a detail matters: a possible face, licence plate, house number or document. If a photo has a `previewError`, tell the user and do not pick it as the cover.

For each job propose:
- A title.
- The service it shows.
- The cover photo. Google posts only the cover.
- The photo order for Facebook and Instagram: cover first, at most 10. Photos past 10 are logged with the job and not shown.
- Photos to drop: blurry, a near-duplicate, or showing a face, licence plate, house number or document. Never post such a photo.

For each video, ask the user what it shows unless the file name or the user already says. `nearJobKey` is the job photographed closest in time. It is a hint for the caption, not a fact. If `instagramTooLarge` is true, leave Instagram out for that video and say so.

Two words, two meanings:
- **Drop** (a photo or video): it should never be posted. It goes in `dropped` in step 9 and no later scan offers it. Drop only when the user agrees.
- **Hold** (a job, photo or video): it is left out of this batch only. It goes in neither `jobs` nor `dropped`, so it comes back next run.

If the user wants something left out and it is not clear which they mean, hold it.

A job with `confirmed: false` is a guess from the photo times. Say which jobs are guesses. A photo whose `captureSource` is `mtime` has only a file date, which can be the date it was copied. Groupings with these photos are the weakest guesses. Call them out one by one and ask the user to check them.

### 4. Demand data
Pull each one. Each is skippable.
- `search_console_get_search_performance(business_key="<key>", date_range="LAST_28_DAYS", dimension="query", limit=50)` and again with `dimension="page"`.
- `analytics_get_top_pages(business_key="<key>", date_range="LAST_28_DAYS", limit=20)`.
- `analytics_get_page_city_performance(business_key="<key>", date_range="LAST_28_DAYS")`.
- `google_ads_get_search_terms_report(business_key="<key>", date_range="LAST_30_DAYS")`.

Rank the jobs. A service with search demand and a page ranking just off page one goes first.

Pick a link for each post: a real https page on the client's `websiteDomain` that appears in the data. If there is none, use the homepage and flag it in the preview. Strip any existing query string and fragment, then add `?utm_source=<platform>&utm_medium=social&utm_campaign=job-posts`, where `<platform>` is `gbp`, `facebook` or `instagram`. Instagram photo posts carry no link.

A city or search term in the data is not a fact about the job. Do not put it in the text unless the hard rules allow it.

### 5. Slots
Call `social_next_open_slots(business_key="<key>")` (server `social`). Assign in ranked order.
- One job takes one slot for all its platforms.
- A job that is already queued on one platform and is offered for the others takes a new open slot.
- A video takes its own slot. Do not put a video on the same day as the job in its `nearJobKey`.

Extra items wait for the next run (say so). Fewer items than slots is fine. If the one-post-first rule applies, plan only the top item for that platform.

### 6. Write the text, per platform
Use the profile's `language` and the voice in the brand file. The hook is the first line, in the words people search, at most `hookMaxChars` characters.

- **Google photo post:** hook, 2 or 3 lines on what the photo shows and why it matters to the customer, an optional service-area line using only `serviceCities`. No phone and no link in the text. The tool adds the link line (`Learn more: <link>`).
- **Facebook photo post:** hook, 2 or 3 lines, the phone if wanted. No link in the text. Pass the page as `link`. The tool adds it as the last line.
- **Instagram photo post:** hook, 2 or 3 lines, the phone if wanted, no link. The last line is only hashtags and includes every `alwaysHashtags` entry.
- **Reels (Facebook and Instagram):** one caption with the hook, a service city, the phone, an https link to the client's site and hashtags. The video tools require all of these.

### 7. Dry-run every post on every missing platform
No `approval_id`. Post only to the platforms in that item's `missingPlatforms`.

- **Google photo:** `gbp_schedule_photo_post(business_key, file_path=<cover>, job_key, scheduled_time, summary=<text>, link=<link>, job_files=<all kept photos>, job_city=<only if the user gave it>)` (server `gbp`). Read the image at `photoPath` and show it. It drops the colour profile, so it can look a little duller than the original. If it looks off, say so.
- **Facebook or Instagram photo:** `meta_ads_schedule_photo_post(business_key, platform, job_key, files=<photos to show, cover first>, scheduled_time, caption, link=<Facebook only>, job_city=<only if the user gave it>, job_files=<all kept photos>)` (server `meta-ads`). Read every image in `photoPaths` and show them. For Instagram, say when photos were padded.
- **Instagram Reel:** `meta_ads_schedule_instagram_reel(business_key, file_path=<file>, scheduled_time, caption, post_key=<videoKey>)`.
- **Facebook Reel:** `meta_ads_schedule_page_reel(business_key, scheduled_time, description=<caption>, file_path=<file>, post_key=<videoKey>)`. Always a local `file_path`, never `file_url`.

`post_key` is the scan's `videoKey`, copied exactly. `job_files` is exactly the photos kept for the job: not dropped and not held. It is the same list you save as that job's `files` in step 9.

`job_city` must be a service city. If `job-city` blocks a city the user gave, do not leave `job_city` out to get past the rule. Show the message and ask. The text must not name that city either.

Blocking rules to report:
- Google photo: `schedule-window`, `gbp-photo`, `caption-hook`, `gbp-no-phone`, `gbp-length`, `site-link`, `job-city`, `blocked-city`, `job-not-queued`, `job-key`.
- Facebook and Instagram photo: `schedule-window`, `photos`, `facebook-page` or `instagram-linked`, `caption-hook`, `caption-length`, `caption-no-link`, `phone-own`, `blocked-city`, `job-city`, `profile-hashtags` (Instagram), `site-link` (Facebook), `job-not-queued`, `job-key`.
- Reels: `page-is-configured` (Facebook) or `instagram-linked`, `schedule-window`, `caption-hook`, `caption-https-link`, `caption-hashtags`, `caption-city`, `phone`, `phone-own`, `blocked-city`, `job-not-queued`, `job-key`.

`job-not-queued` means it is already scheduled or posted. `job-key` means a file is logged under another job. Never change a key, a photo list or a caption only to get past a rule. Show the message and ask. Fix and re-run anything else that is blocked. If you cannot fix it, show the problem and ask.

### 8. Batch preview
One block per job or video:
- Slot (Pacific).
- Title, and the platforms.
- The cover and the other photos in order, or the video file name.
- One text per platform, as it will be published.
- For each Facebook and Instagram post, the account it goes to: the Page name and, for Instagram, the @handle. For photo posts, both are in the `facebook-page` and `instagram-linked` messages. For an Instagram Reel, the @handle is in `instagram-linked`. For a Facebook Reel, `page-is-configured` gives only the Page id: show the id, and the Page name if a photo post in this batch shows the same id. If a name or handle is not this client's, stop and say so.
- Rule checks.

Add notes: guessed groupings, items proposed to drop (approving the batch agrees to drop them), held items, skipped files, data tools that failed, and any platform the user asked for that is not set up. Ask "Approve this batch?" and WAIT for one explicit batch approval.

The user may merge, split, retitle or hold jobs, and hold or drop photos or videos. Apply the change, re-run the dry run for every changed post, and show the batch again for approval.
- Merged jobs keep the `jobKey` that has already been scheduled, if any. If none has, keep one of them.
- Split jobs: one part keeps the `jobKey`. Give each other part a new unused id in the form `job-YYYYMMDD-HHMM`, taken from the UTC `capturedAt` of its earliest photo (add a minute if another job has it).

### 9. Save the grouping
After approval and before executing, call `social_save_job_groups(business_key="<key>", jobs=[{title, files, jobKey}, ...], dropped=[...])` (server `social`) with every approved job, and only the photos and videos the user agreed to drop. Dropped videos go in `dropped` too. Videos never go in `jobs`. Held items go in neither list. Use the same `jobKey` as in the dry run.

It refuses:
- A file that is not directly inside the Ready folder (no subfolders).
- A `jobKey` that is not shaped like `job-YYYYMMDD-HHMM`.
- A `jobKey` of an existing job that shares no photo with the group.
- A photo in two groups.
- A photo already scheduled under another job ("already scheduled as <key>").

If it refuses, show the message and ask the user how to regroup. Never work around it (no editing `_jobs.json`, no copying or renaming files, no skipping the save).

### 10. Execute, post by post
First check the deploy checklist and one-post-first rules in Hard rules. Approvals expire after 15 minutes, so do not use the old `approvalId`s. For each post, in slot order:
1. Fresh dry run with arguments identical to those shown in the preview.
2. If the arguments or rule checks differ from what the user saw, or anything is blocked: STOP and ask.
3. Otherwise execute immediately: the same call with the same arguments, plus `approval_id` from that fresh dry run.

### 11. Handle results
- A platform error: report it. The log marks that platform `failed`, and the next run offers it again. The exception is a Facebook Reel or Page video whose error says the outcome is unknown (below).
- Unknown outcome (runner `lastError` says "stale processing", asks to check before re-scheduling, or is an unexpected exception): the post may already be live. It stays logged as queued, so scans do not offer it again and `job-not-queued` blocks it. There is no tool yet to release it. Tell the user this and ask them to check by hand: the Business Profile, the Facebook Page or the Instagram account. If the post is not there, report it as stuck. Do not work around it (no new key, no copied or edited files, no edits to the log).
- Unknown outcome of a Facebook Reel or Page video (the tool's error says "The outcome is unknown"): the video may already be scheduled at Meta. It stays logged as queued, so it is not offered again. Do not run the tool again for it.
  - Ask the user to look in Meta Business Suite, Content, Scheduled. A scheduled video is not on the Page before its slot. If the slot has passed, they check the Page too.
  - For a Page video, also call `meta_ads_list_scheduled_page_videos(business_key="<key>")`. It cannot show a Reel whose outcome is unknown, so a Reel missing from that list proves nothing.
  - If the video is there, nothing more is needed. If it is not, report it as stuck. There is no tool yet to release it. Do not work around it.
  - If the error also says the posting log was not updated, a scan may offer the video again. Hold it until the user has checked.
- A result with `ledgerWarning`: the post is queued but the log was not written. Do not approve it twice.

### 12. Finish
Report:
- What was queued (job or video, platform, slot).
- Failures and warnings.
- Held items and items left for the next run.
- Queued posts (Google, Instagram, Facebook photo posts) go out within 30 minutes of the slot. Facebook Reels are held by Facebook and go out at the slot.

### Cancelling a post
- Google, Instagram and Facebook photo posts are queue entries. Find the entry with `meta_ads_list_scheduled_social(business_key="<key>")`. Then call `meta_ads_cancel_scheduled_social(business_key="<key>", entry_id=<id>)`, or `gbp_cancel_social_post` for a Google post, without `approval_id`. Show the preview, and call again with the `approval_id` only after the user approves.
- A scheduled Facebook Reel is listed by `meta_ads_list_scheduled_page_videos(business_key="<key>")`. There is no cancel tool for it, so the user removes it in Meta Business Suite.
