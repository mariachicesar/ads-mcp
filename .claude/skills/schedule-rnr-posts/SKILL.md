---
name: schedule-rnr-posts
description: Use when the user asks to schedule RnR Electrician (business_key rnr-electrician) photo posts, says "schedule RnR posts", or asks to queue job photos to Google Business Profile, Facebook or Instagram. Finds new photo jobs in the Ready folder, writes data-driven captions from what the photos show, assigns posting slots, and queues posts after one batch approval.
---

# Schedule RnR Electrician photo posts

Business key: `rnr-electrician`. One job is one post: the cover photo, the text, a link line and a Call button. Only Google Business Profile (GBP) is connected. Facebook and Instagram are not connected for RnR yet, so do not queue them, even if asked. Say so instead. Organic posting only.

## Hard rules

- Nothing is queued before the user approves the batch (CLAUDE.md rules 7-8). Dry runs only until then.
- Before executing any post, ask the user to confirm that the updated runner (`scripts/run-scheduled-social.py`) is deployed to EC2, unless this conversation or `docs/CREDENTIALS_AND_TROUBLESHOOTING.md` records that it has been confirmed. When unsure, ask. Without it, an RnR post goes out with the El Cuis link line. Dry runs are always fine.
- Never state a fact about a job that you cannot see in the photo and the user did not give you: city, customer, price, brand, amperage or permit.
- Captions name only `serviceCities` from the profile. Never use a `blockedCities` name, and do not link to a page about one.
- The RnR phone is 818-430-4020. Never use the 626 number (it belongs to another business).
- GBP post text has no phone number. The Call button dials it.
- Ads tools are read-only here. Never change a Google Ads or Meta Ads setting.
- Never touch the Pasadena-San Marino campaign, the NoHo EV Charge ad group, the RnR keywords or geo targeting (CLAUDE.md).
- If a data tool fails, report it in the batch preview and skip it. Never block on it.
- Never edit a scheduled post without a new dry run and approval.

## Checklist

### 1. Load context
Read `servers/content-agent/brands/rnr-electrician.md` and `social/profiles/rnr-electrician.json` (`serviceCities`, `blockedCities`, `phone`, `hookMaxChars`, slots).

### 2. Find jobs
First call `gbp_list_social_posts(business_key="rnr-electrician", states=["failed"])` (server `gbp`). Report any failed entries with their `lastError` before planning the batch. If an error says to check the Business Profile, or shows an unexpected exception, do NOT re-schedule that entry until the user has checked the profile by hand.

Then call `social_find_new_jobs(business_key="rnr-electrician")` (server `social`).
- No jobs: say there is nothing new and STOP. Do not pull any data.
- List `skipped` files and why (videos are not part of this flow yet).
- A `jobKey` is only an id. Do not read the date or time of a job from it.

### 3. Look at the photos
Read every photo of every job. For each job propose:
- A title.
- The service it shows.
- The cover photo. It is the only photo that gets posted.
- Photos to drop: blurry, a near-duplicate, or showing a face, licence plate, house number or document.

Two words, two meanings:
- **Drop** (a photo): it should never be posted. It goes in `dropped` in step 9 and no later scan offers it. Drop a photo only when the user agrees to it.
- **Hold** (a job or a photo): it is left out of this batch only. It goes in neither `jobs` nor `dropped`, so it comes back next run.

If the user wants something left out and it is not clear which they mean, hold it.

A job with `confirmed: false` is a guess from the photo times. Say which jobs are guesses.

### 4. Demand data
Pull each one. Each is skippable.
- `search_console_get_search_performance(business_key="rnr-electrician", date_range="LAST_28_DAYS", dimension="query", limit=50)` and again with `dimension="page"`.
- `analytics_get_top_pages(business_key="rnr-electrician", date_range="LAST_28_DAYS", limit=20)`.
- `analytics_get_page_city_performance(business_key="rnr-electrician", date_range="LAST_28_DAYS")`.
- `google_ads_get_search_terms_report(business_key="rnr-electrician", date_range="LAST_30_DAYS")`.

Rank the jobs. A service with search demand and a page ranking just off page one goes first.

Pick a link for each job: a real `https://www.rnrelectrician.com/...` page that appears in the data. If there is none, use the homepage `https://www.rnrelectrician.com/` and flag it in the preview. Strip any existing query string and fragment from the page URL, then add `?utm_source=gbp&utm_medium=social&utm_campaign=job-posts` to the link.

A city or search term in the data is not a fact about the job. Do not put it in the text unless the hard rules allow it.

### 5. Slots
Call `social_next_open_slots(business_key="rnr-electrician")`. Assign jobs to slots in ranked order. Extra jobs wait for the next run (say so). Fewer jobs than slots is fine.

### 6. Write the GBP text
Per job, in English:
- A hook as the first line, under 150 characters, in the words people search.
- 2-3 lines on what the photo shows and why it matters to a homeowner.
- Optional service-area line, using only `serviceCities`.

No phone number and no link. The tool adds the link line (`Learn more: <link>`). Voice: professional, reliable, direct.

### 7. Dry-run every post
No `approval_id`:

`gbp_schedule_photo_post(business_key="rnr-electrician", file_path=<cover>, job_key=<jobKey>, scheduled_time=<slot pacific>, summary=<text>, link=<link>, job_files=<all kept photos>, job_city=<city>)` (server `gbp`)

- Pass `job_city` only if the user gave the city of the job. It must be a service city.
- If `job-city` blocks a city the user gave, do not omit `job_city` to get past the rule. Show the user the message and ask. The text must not name that city either.
- Read the image at the returned `photoPath` and show it to the user. It is the photo that will be posted.
- The prepared photo drops the colour profile without converting it, so a Pixel photo can look a little duller than the original. If a preview looks off, say so.
- Blocking rules: `schedule-window`, `gbp-photo`, `caption-hook`, `gbp-no-phone`, `gbp-length` (text, blank line and link line at most 1,500 characters), `site-link` (an https link on rnrelectrician.com), `job-city`, `blocked-city`.
- Fix and re-run anything blocked. If you cannot fix it, show the problem and ask.

### 8. Batch preview
One block per job:
- Slot (Pacific).
- Job title.
- The cover photo.
- Photo count (only the cover is posted; the others are logged so they are not offered again).
- The full text plus the link line.
- Rule checks.

Add notes: guessed groupings, photos proposed to drop (approving the batch agrees to drop them), held jobs, skipped videos, data tools that failed, and that Facebook and Instagram are not connected yet for RnR. Ask "Approve this batch?" and WAIT for one explicit batch approval.

The user may merge, split, retitle or hold jobs, and hold or drop photos. Apply the change, re-run the dry run for every changed post, and show the batch again for approval.
- Merged jobs keep one of their `jobKey`s.
- Split jobs: one part keeps the `jobKey`. Give each other part a new unused id in the form `job-YYYYMMDD-HHMM`, taken from the UTC `capturedAt` of its earliest photo (add a minute if another job has it).

### 9. Save the grouping
After approval and before executing, call `social_save_job_groups(business_key="rnr-electrician", jobs=[{title, files, jobKey}, ...], dropped=[...])` (server `social`) with every approved job, and only the photos the user agreed to drop. Held jobs and held photos go in neither list. Use the same `jobKey` as in the dry run.

It refuses:
- A photo that is not directly inside the Ready folder (no subfolders).
- A `jobKey` that is not shaped like `job-YYYYMMDD-HHMM`.
- A `jobKey` of an existing job that shares no photo with the group.
- A photo in two groups.
- A photo already scheduled under another job ("already scheduled as <key>").

If it refuses, show the message and ask the user how to regroup. Never work around it (no editing `_jobs.json`, no copying or renaming photos, no skipping the save).

### 10. Execute, post by post
First check the runner rule in Hard rules. Approvals expire after 15 minutes, so do not use the old `approvalId`s. For each post, in slot order:
1. Fresh dry run with arguments identical to those shown in the preview.
2. If the arguments or rule checks differ from what the user saw, or anything is blocked: STOP and ask.
3. Otherwise execute immediately: the same call with the same arguments, plus `approval_id` from that fresh dry run.

### 11. Handle results
- A platform error: report it. The log marks the job `failed`, and the next run offers it again.
- Unknown outcome (runner `lastError` "stale processing..." or "server error; check the RnR Electrician Business Profile posts", or an unexpected exception): the post may already be live. Check the RnR Business Profile by hand before re-scheduling. Re-schedule only if the post is not there.
- A result with `ledgerWarning`: the post is queued but the log was not written. Do not approve it twice.

### 12. Finish
Report:
- What was queued (job, slot).
- Failures and warnings.
- Held jobs and jobs left for the next run.
- GBP posts go out within 30 minutes of the slot.

### Cancelling a post
Use `gbp_list_social_posts(business_key="rnr-electrician")` to find the entry. Then call `gbp_cancel_social_post(business_key="rnr-electrician", entry_id=<id>)` without `approval_id`, show the preview, and call again with the `approval_id` only after the user approves.
