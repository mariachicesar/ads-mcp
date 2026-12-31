# Social Client Onboarding

Use this to add a client to social posting. Posting is run by the `schedule-posts` skill (`.claude/skills/schedule-posts/SKILL.md`). Everything that differs between clients is in files and secrets, not in code.

`schedule-posts` covers clients that post photo jobs. The `schedule-social` skill serves one client only, `el-cuis`. No skill covers any other videos-only client yet.

Every write below (a secret, a client file, a profile, a deploy, a post) needs a dry-run plan and the user's approval first (CLAUDE.md rules 7 and 8).

## 1. What you need

- `clients/<key>.json` with each platform enabled and its ids. For Google Business Profile: `gbp_account_id` and `gbp_location_id`. A platform that is not enabled there is refused.
- One secret per platform in AWS Secrets Manager at `/ads-mcp/<key>/<platform>/config`. Never put a token in chat, the repo or a shared `.env`.
- For Google Business Profile: `client_id`, `client_secret`, `refresh_token` in `/ads-mcp/<key>/gbp/config`.
- For Facebook and Instagram: follow `docs/META_CLIENT_ONBOARDING_RUNBOOK.md`, Organic Posting Access. The `meta-ads` secret needs `access_token` and `page_id`, plus `app_secret`, `instagram_user_id` and `api_version` when known. No ad account is needed for posting.
- A Ready folder on the local machine for the client's photos and videos.

Verify read access before you store config or queue a post (CLAUDE.md rule 10). The runbook gives the check to run before the secret is stored.

## 2. The profile

`social/profiles/<key>.json`.

| Key | Meaning | Example |
|-----|---------|---------|
| `businessKey` | Same as the file name | `"demo-client"` |
| `displayName` | Business name, used in posts' queue entries and error messages. Required for photo posts | `"Demo Plumbing"` |
| `websiteDomain` | Links in posts must be https on this domain | `"demoplumbing.example"` |
| `phone` | The only phone number allowed in text | `"555-010-0199"` |
| `language` | Language the captions are written in. The skill stops without it | `"en"` |
| `serviceCities` | The only cities captions may name | `["Springfield", "Shelbyville"]` |
| `blockedCities` | Names that block a post. List short forms too | `["Capital City"]` |
| `alwaysHashtags` | Tags every Instagram photo post must end with | `["#plumber"]` |
| `hookMaxChars` | Longest first line. Default 150 | `150` |
| `readyFolder` | Folder that is scanned. Subfolders are not read | `"C:\\Clients\\Demo\\Ready"` |
| `baselineCutoff` | Media captured before this time is ignored | `"2026-01-01T00:00:00Z"` |
| `platforms` | Where the client posts | `["gbp", "facebook", "instagram"]` |
| `media` | `"videos"`, `"photo-jobs"` or both. Default `"videos"` | `["photo-jobs", "videos"]` |
| `videoPlatforms` | Narrows `platforms` for videos. Default: all of `platforms` | `["facebook", "instagram"]` |
| `jobGapMinutes` | Photos further apart than this are separate jobs. Default 120 | `120` |
| `gbpLanguage` | Language code of the Google post. Default `"en"` | `"en"` |
| `slots` | Posting times, Pacific: `weekdayDays`, `weekdayWindow`, `weekdayDefault`, `weekendDays`, `weekend`, `horizonDays`, `minLeadMinutes` | `{"weekdayDays": ["Mon", "Wed", "Fri"], "weekdayWindow": ["17:00", "20:00"], "weekdayDefault": "18:00", "weekendDays": ["Sat"], "weekend": ["10:00"], "horizonDays": 28, "minLeadMinutes": 60}` |
| `platformStarts` | Written by `scripts/social-enable-platform.py`. Do not edit by hand | `{"facebook": {"at": "...", "excludeSongs": []}}` |

Rules:
- A platform not in `platforms` is refused.
- `media` is `"videos"`, `"photo-jobs"` or both.
- A client that posts photo jobs can post videos to Facebook and Instagram only. Set `videoPlatforms` so it lists no other platform.
- Videos to Google Business Profile are supported for `el-cuis` only for now. For any other videos-only client, leave `gbp` out of `platforms`. If it is listed, the tool queues the post, but the runner refuses it because it has no link line, marks it failed, and the next scan offers it again.

After editing, run `python -m pytest tests/shared/test_live_social_profiles.py`.

## 3. The brand file

`servers/content-agent/brands/<key>.md`: voice, key messages, rules.

## 4. Adding a platform to a client that already posts

```bash
python scripts/social-enable-platform.py --business-key <key> --platform <platform> --dry-run
python scripts/social-enable-platform.py --business-key <key> --platform <platform>
```

Without `--backfill`, posts already scheduled are never offered to the new platform. With `--backfill` they are offered again in new slots.

The script changes `platforms` and `platformStarts` only. Edit `media` and `videoPlatforms` by hand if they need to change.

## 5. Deploy checklist before the first post on a platform

- [ ] The repo tree on EC2 matches the commit (hash check, `docs/CREDENTIALS_AND_TROUBLESHOOTING.md` section 5), including `scripts/run-scheduled-social.py`, `shared/` (check `shared/runtime_config.py` and `shared/meta_photo_publish.py`) and the profile.
- [ ] `shared/` went to EC2 before or together with the runner. A runner that loads an old `shared/runtime_config.py` stops at start and posts nothing for any client until `shared/` is deployed.
- [ ] An import check of the runner passed on EC2 before the next timer tick. It posts nothing:
  `cd /opt/ads-mcp && .venv/bin/python -c "import runpy; runpy.run_path('scripts/run-scheduled-social.py', run_name='import_check')"`
- [ ] The client file on EC2 has the platform enabled.
- [ ] EC2 can read the secret.
- [ ] A read call works. For Meta: `meta_ads_get_organic_insights(business_key="<key>")`. It reads the stored secret and the client file, so it runs after both are in place. It can succeed with warnings, so check that none says a lookup or an insights call failed.
- [ ] The local servers were reconnected (`/mcp`), so they have the current code and tools. The `meta-ads` server needs Pillow for photo posts.

Then queue one test post per platform, and wait until the owner sees it.

## 6. What happens if EC2 is behind

| Entry | What an old runner does |
|-------|-------------------------|
| A photo entry | Fails with an error and posts nothing |
| A Facebook entry | Fails with "no publisher for platform 'facebook'" |
| An Instagram photo entry, Meta secret without `ad_account_id` (posting only) | Fails because the Meta config is incomplete. It is marked failed and offered again |
| An Instagram photo entry, full Meta secret | Fails with `KeyError: 'videoKey'` and stays logged as queued |

Nothing is posted in any of these cases. A job that stays logged as queued is not offered again, and there is no tool yet to release it. So deploy first.
