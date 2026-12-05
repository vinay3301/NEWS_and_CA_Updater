# NEWS & Current Affairs PDF Updater

An automated news and current-affairs digest generator. It collects selected news and exam-relevant current-affairs articles, builds desktop and mobile-friendly PDFs, and publishes both PDFs to Google Drive.

The production workflow runs on GitHub Actions and is dispatched automatically by a Termux cron job every 3 hours, or manually from GitHub Actions. The phone also collects the Adda247 listings and full article text and passes them to the workflow through a private Drive data file. Google Apps Script is used for the Google Drive upload bridge and a separate notification webhook that sends completion emails. The production workflow posts its own completion notification directly to that webhook; there is no polling monitor or GitHub `workflow_run` notification workflow.

## Contents

- [What the system does](#what-the-system-does)
- [Architecture](#architecture)
- [Sources and collection windows](#sources-and-collection-windows)
- [Article extraction and failure handling](#article-extraction-and-failure-handling)
- [PDF outputs and Google Drive](#pdf-outputs-and-google-drive)
- [Automation schedule](#automation-schedule)
- [Manual runs](#manual-runs)
- [Email notifications](#email-notifications)
- [Repository layout](#repository-layout)
- [Configuration and secrets](#configuration-and-secrets)
- [Termux setup and GitHub dispatch helper](#termux-setup-and-github-dispatch-helper)
- [Android download workflow](#android-download-workflow)
- [Troubleshooting](#troubleshooting)
- [Known limits](#known-limits)
- [Security notes](#security-notes)

## What the system does

The production script:

1. Reads recent headlines from selected news RSS feeds.
2. Collects current-affairs articles from AffairsCloud, and takes Adda247 current affairs from the data collected by the phone.
3. Takes Adda247 Banking and RBI current affairs from the same phone data.
4. Filters out unrelated exam notices, recruitment posts, quizzes, promotional material, and other configured clutter.
5. Extracts AffairsCloud article text, headings, lists, tables, links, and available images; Adda247 articles carry the full text with the same formatting, a link and, where available, an image.
6. Generates a desktop PDF and a mobile-friendly PDF.
7. Uploads both PDFs to Google Drive, replacing the existing files when they are already present.

The production entry point is `News_CA_Updater.py`. GitHub Actions runs this file; it does not run `temp.py`.

## Architecture

```text
 Android phone (Termux cron, every 3 hours)
   github-dispatch.sh -> adda_collect.py
     reads Adda247 homepage, latest posts, Banking page 1
     fetches full text and description for new articles
                 |
                 |  1. data file to Drive (through the bridge, PHONE_SECRET)
                 |  2. workflow_dispatch: adda_data=drive, batch_id
                 v
 GitHub Actions -> News_CA_Updater.py
     Drive data file  +  News RSS and AffairsCloud (fetched directly)
     +  saved Adda247 articles (Actions cache)
                 |
                 v
     desktop PDF and mobile PDF
                 |
                 v
     Apps Script Drive upload bridge -> Google Drive root and Mobile folder
                 |
                 v
     Apps Script notification webhook -> completion email
```

### 1. Termux — scheduler and Adda247 collector

Adda247 answered most cloud and proxy requests with HTTP 403, while the same pages load from the phone. The phone therefore collects the Adda247 data and starts the workflow with it. See [Termux setup](#termux-setup-and-github-dispatch-helper).

### 2. GitHub Actions — production runner

`.github/workflows/manual_production_update.yml` runs Python 3.11, installs `requirements.txt`, restores the saved Adda247 articles, runs `News_CA_Updater.py` and sends the completion notification. It requests no Adda247 pages (article images may still be downloaded for the PDF).

### 3. Apps Script — Google Drive upload bridge

`GoogleAppsScript/Code.gs` is the Drive upload bridge. GitHub Actions sends each completed PDF to this web app using the `GOOGLE_APPS_SCRIPT_URL` and `GOOGLE_APPS_SCRIPT_SECRET` secrets.

The bridge accepts only these two file names:

- `Daily_Articles.pdf`
- `Daily_Articles_Mobile.pdf`

For PDFs it checks the shared secret and updates an existing file in its destination folder. Updating the existing file preserves its Google Drive file ID. If the file does not exist yet, the bridge creates it.

The mobile PDF is stored in a child folder named `Mobile` under the configured Drive destination folder. The desktop PDF is stored directly in the configured destination folder.

The bridge uses the Advanced Google Drive service (Drive API v3) in Apps Script.

The bridge also holds one Adda247 data file, `Data/adda_data.json.gz`, replaced on each collection. The phone writes it (`action=put_data`, `PHONE_SECRET`) and GitHub Actions reads it (`action=get_data`, `UPLOAD_SECRET`). The phone secret cannot upload or replace the PDFs. Do not share the `Data` folder.

### Retired: Adda247 fetch proxy

`GoogleAppsScript/Adda247Proxy.gs` and the proxy code in `News_CA_Updater.py` are kept in the repository but are no longer used by GitHub Actions.

## Sources and collection windows

The current generator uses the following sources and collection windows.

| Source | Collection |
|---|---|
| The Hindu | RSS; up to 5 accepted entries |
| Times of India | RSS; up to 5 accepted entries |
| Livemint | RSS; up to 5 accepted entries |
| Economic Times | RSS; up to 5 accepted entries |
| NDTV | RSS; up to 5 accepted entries |
| AffairsCloud | Current-affairs pages for today and yesterday |
| Adda247 (collected on the phone) | Current affairs from the homepage and latest posts, previous 3 days |
| Adda247 (collected on the phone) | Banking and RBI current affairs from Banking page 1, plus articles the phone has listed earlier, up to 90 days |

Only Banking page 1 is read: every `?lcp_page0=N` address returned page 1 again (a cached copy), including in the phone browser. The phone remembers listed articles so they stay in the digest after they drop off that page.

The script filters titles using its configured exclusion keywords. These include recruitment and vacancy notices, exam notices, results, admit cards, quizzes, mock tests, and similar non-current-affairs material. Adda247 category/navigation items such as monthly PDFs and capsules are also excluded from article discovery.

The source websites can change their pages, dates, feeds, or markup. Collection windows and filters are implemented in `News_CA_Updater.py`.

## Article extraction and failure handling

### Adda247

On the phone, `termux/adda_collect.py`:

- reads the three listing pages (up to three attempts each);
- downloads each article that has no saved body yet, 2 seconds apart, and stops after 5 refusals in a row;
- keeps the article body (`div.entry-content`), description (at most 500 characters) and image link;
- uploads everything for the listed articles to Drive as one compressed file, then starts the workflow with `adda_data=drive` and a `batch_id`.

GitHub Actions reads the file, checks that its `batch_id` matches, and formats each body with the same parser used for AffairsCloud (headings, bold text, bullets, tables). An article whose layout cannot be rendered falls back to its description, so one page cannot stop the PDF.

If the Drive upload fails or is not configured, titles and short descriptions travel inside the request instead (60,000 character limit; the oldest wait for later runs, and each is resent until a run succeeds). Saved full text is still used and the run is marked degraded.

### Saved articles and degraded runs

GitHub Actions saves received Adda247 articles in the Actions cache (`.cache/adda247.json`) for up to 90 days. GitHub removes caches not accessed for 7 days; the next Drive data file restores every listed article.

Saved articles are used when a listing failed on the phone, a section is empty, the data is more than 6 hours old, the Drive file cannot be read or does not match, or the run was started without phone data (for example from the GitHub website). A damaged payload stops the run and leaves the Drive PDFs unchanged.

A run is **degraded** when AffairsCloud returns nothing, phone data is missing or old, an Adda247 section is partial or filled from saved articles, full text could not be sent, or Adda247 entries have only a description or only a headline. The PDF shows a notice, the run log shows a warning, and the notification's workflow name includes `DEGRADED`. The success/failure conclusion is unchanged, so the email subject can still say SUCCESS.

If the phone is off or offline at the scheduled time, no run starts and the existing Drive PDFs stay as they are.

### AffairsCloud

AffairsCloud article pages are fetched directly by the Python runner. Its extractor is designed to preserve article structure such as headings, bold text, links, bullet lists, and tables while removing known promotional and static page content.

### RSS news

RSS entries are used for headline-led news items. The PDF includes the headline, available feed summary, source link, and an available image. RSS items are not treated as full-page article extraction.

A successful PDF build or upload does not, by itself, prove that every source returned every article. For content verification, inspect the GitHub Actions log—especially the `[Phone Data]` and `[SOURCE SUMMARY]` lines and any degraded warnings—and spot-check the resulting PDFs.

## PDF outputs and Google Drive

Each production run generates two versions from the same collected article data.

| PDF | Purpose | Google Drive destination |
|---|---|---|
| `Daily_Articles.pdf` | Desktop / full-size layout | Configured Drive destination folder |
| `Daily_Articles_Mobile.pdf` | Mobile-friendly layout | `Mobile` subfolder |

The Python generator creates the mobile-friendly PDF at `Daily_Articles.pdf` in its output directory and creates the desktop version temporarily as `Daily_Articles_Desktop.pdf`. The upload bridge assigns the final Drive names shown above.

The upload bridge updates the existing named files in place. This avoids creating a new duplicate PDF on every run and keeps the Drive file IDs stable for clients that already reference those files.

Both uploads are required for a successful production run. If either upload fails, the workflow exits with an error rather than treating the run as fully successful.

## Automation schedule

The production workflow is **not scheduled by GitHub Actions cron**. The GitHub schedule trigger was removed. Termux is the only automatic production scheduler.

A cron entry on the Android device dispatches the production workflow every 3 hours:

```cron
0 */3 * * * /data/data/com.termux/files/home/scripts/github-dispatch.sh >> /data/data/com.termux/files/home/logs/github-dispatch-cron.log 2>&1
```

This runs at minute 0 every third hour in the device's local time (India Standard Time when the phone is configured for IST). The helper collects the Adda247 data and starts `.github/workflows/manual_production_update.yml` on branch `main` with `confirm_drive_upload=yes`, `adda_data=drive` and `batch_id`.

The workflow has a 90-minute job timeout. Its concurrency group prevents overlapping production runs; a new run does not cancel an already-running production run.

Keep the GitHub Actions workflow available for manual dispatch. Do not re-add a GitHub cron schedule while the Termux cron is active, or duplicate production runs may occur.

## Termux setup and GitHub dispatch helper

Termux is required: it is the only automatic scheduler and the Adda247 collector. **Autosync, not Termux, downloads the mobile PDF to the phone.**

### Packages and cron service

```bash
pkg update && pkg upgrade -y
pkg install python cronie termux-services curl nano
pip install requests beautifulsoup4
sv-enable crond
sv up crond
```

Restart Termux once after installing `termux-services` if `sv` is not available. `termux-notification` alerts need the Termux:API app and the `termux-api` package.

### GitHub dispatch credentials

A fine-grained GitHub personal access token was created with access limited to this repository and Actions read/write permissions. The token is stored locally in:

```text
~/.config/news-ca/github.env
```

The file contains a shell variable assignment (do not commit or share the file):

```bash
GITHUB_TOKEN='YOUR_FINE_GRAINED_TOKEN'
ADDA_BRIDGE_URL='DRIVE_BRIDGE_WEB_APP_URL_ENDING_IN_/exec'
ADDA_PHONE_SECRET='SAME_VALUE_AS_THE_PHONE_SECRET_SCRIPT_PROPERTY'
```

The configuration directory and token file are protected with:

```bash
mkdir -p ~/.config/news-ca
chmod 700 ~/.config/news-ca
chmod 600 ~/.config/news-ca/github.env
```

### Install or update the scripts

Copy both files from `termux/` to `~/scripts/`. Repeat this after any change to them; merging a pull request does not update the phone.

```bash
mkdir -p ~/scripts ~/logs
base=https://raw.githubusercontent.com/vinay3301/NEWS_and_CA_Updater/main/termux
curl -fsSL $base/adda_collect.py -o ~/scripts/adda_collect.py
curl -fsSL $base/github-dispatch.sh -o ~/scripts/github-dispatch.sh
chmod 700 ~/scripts/github-dispatch.sh
```

### Commands

```bash
~/scripts/github-dispatch.sh --dry-run   # collect and report; start nothing
~/scripts/github-dispatch.sh             # collect and start the workflow
~/scripts/github-dispatch.sh --resend    # fallback path: resend every saved description
tail -n 40 ~/logs/github-dispatch-cron.log
```

`SUCCESS: workflow dispatch accepted` means GitHub accepted the request, **not** that the workflow has finished.

### Files kept on the phone

| Path | Purpose |
|---|---|
| `~/.config/news-ca/github.env` | GitHub token |
| `~/.cache/news-ca/adda247_state.json` | Article bodies, descriptions, delivery status and Banking history. Deleting it loses Banking articles no longer on page 1 |
| `~/.cache/news-ca/adda_data.json.gz` | Local copy of the last data file |
| `~/.cache/news-ca/collector.lock` | Prevents two collections at once |

### Scheduling status and separation of responsibilities

The recurring Termux cron job is active and is the **only automatic production scheduler**. It dispatches the GitHub Actions workflow every 3 hours. GitHub Actions itself has no cron schedule for this workflow.

Check the GitHub Actions run and the completion email for the final result.

Existing Termux cron entries for other local tasks are separate and must be preserved. In particular, do not replace or remove unrelated SMS automation cron entries when maintaining this scheduler. Android must allow Termux and its cron service to run; disable battery optimisation for Termux, and after an Android restart open Termux as required by the device setup. Autosync operates independently and periodically downloads the mobile PDF from Drive.

## Manual runs

To start a production run manually:

1. Open the repository on GitHub.
2. Select **Actions**.
3. Open **Scheduled and Manual Production News CA PDF Update**.
4. Select **Run workflow**.
5. Set `confirm_drive_upload` to **yes**.
6. Start the workflow and monitor its run page.

The input defaults to **no**. A manual run with **no** is intentionally skipped; it does not run the production scraper or upload PDFs. Choose **yes** only when you want the full production run and Drive files to be updated.

A run started this way has no phone data: Adda247 sections come from saved articles, the run is marked degraded, and the Drive PDFs are still overwritten. For fresh Adda247 data, run `~/scripts/github-dispatch.sh` on the phone instead.

## Email notifications

Completion emails are sent directly by the **production workflow** for both successful and failed runs, including runs dispatched by Termux and runs started manually in GitHub Actions. The notification step allows up to **120 seconds** for the Apps Script webhook to return its response, accommodating slower webhook execution.

### Direct completion webhook

At the end of .github/workflows/manual_production_update.yml, the step **Send completion email notification** runs with if: always(). It posts the production run ID, run URL, event, timing, and final conclusion to the notification Apps Script web app.

The notification step uses `continue-on-error: true`. Therefore, a webhook or email-notification failure is reported in that step's log but does not change the production job's success/failure result or undo a completed PDF upload. The Python webhook client uses a **120-second response timeout**; this controls how long GitHub Actions waits for the webhook response, not how long Apps Script is allowed to run.

The conclusion is reported as success only when both the production job and the scraper/upload step succeeded. Otherwise, the notification reports failure.

### Notification Apps Script

The notification receiver is a separate Apps Script project with a single live Code.gs file. Its deployed doPost(e) handler:

- Authenticates the request using the Script Property WEBHOOK_SECRET.
- Validates the workflow-run information and its conclusion.
- Uses a script lock and LAST_NOTIFIED_RUN_ID to reject duplicate or already-processed run IDs.
- Sends the completion email to ALERT_EMAIL.

The live notification project has no time-driven scheduler or polling trigger. It does not dispatch production runs and does not poll GitHub Actions. The old monitorProductionRun() polling monitor and Apps Script production dispatcher have been removed from the live project.

### Notification configuration

In the separate notification Apps Script project, configure these Script Properties:

- ALERT_EMAIL — destination email address.
- WEBHOOK_SECRET — shared secret used to authenticate incoming completion webhook requests.
- LAST_NOTIFIED_RUN_ID — notification cursor maintained by the webhook handler; it is updated automatically when a run is successfully processed. Do not reset it during routine operation.

Set the Apps Script project time zone to Asia/Kolkata.

Deploy the notification Apps Script as a web app that executes as the script owner and is accessible to the webhook caller. When changing the deployed code, update the existing web-app deployment to a new version and preserve its existing /exec URL.

Configure these GitHub Actions repository secrets:

- NOTIFICATION_WEBHOOK_URL — deployed notification Apps Script web-app URL.
- NOTIFICATION_WEBHOOK_SECRET — must match the Apps Script WEBHOOK_SECRET property.

Do not put secret values in this README or source control. No GitHub token or Apps Script polling trigger is required for the notification-only project.

## Repository layout

```text
.
├── .github/
│   └── workflows/
│       └── manual_production_update.yml
├── GoogleAppsScript/
│   ├── Code.gs
│   ├── Scheduler.gs
│   └── Adda247Proxy.gs
├── termux/
│   ├── adda_collect.py
│   └── github-dispatch.sh
├── News_CA_Updater.py
├── temp.py
├── requirements.txt
├── Thing_to_Look_Out.txt
└── README.md
```

| File | Purpose |
|---|---|
| `News_CA_Updater.py` | Main production scraper, extractor, PDF generator, and upload client |
| `requirements.txt` | Python dependencies |
| `.github/workflows/manual_production_update.yml` | Production workflow, manual dispatch, and direct completion webhook notification |
| `GoogleAppsScript/Code.gs` | Google Drive PDF upload bridge |
| `GoogleAppsScript/Scheduler.gs` | Notification email helper/source reference; it is not a live scheduler or polling monitor |
| `termux/adda_collect.py` | Collects Adda247 data on the phone and starts the workflow |
| `termux/github-dispatch.sh` | Cron entry point: loads the token and runs the collector |
| `GoogleAppsScript/Adda247Proxy.gs` | Retired Adda247 proxy source; not used by GitHub Actions |
| `Thing_to_Look_Out.txt` | Change-control rules, protected behaviour and fix history |
| `temp.py` | Auxiliary/working script; not invoked by the production workflow |

## Configuration and secrets

Configure these as **GitHub Actions repository secrets**. Do not put their values in source files or this README.

| GitHub Actions secret | Used for |
|---|---|
| `GOOGLE_APPS_SCRIPT_URL` | Deployed Apps Script Drive upload bridge URL |
| `GOOGLE_APPS_SCRIPT_SECRET` | Shared secret checked by the Drive upload bridge |
| `NOTIFICATION_WEBHOOK_URL` | Deployed notification web-app URL |
| `NOTIFICATION_WEBHOOK_SECRET` | Shared secret checked by the notification webhook |

`ADDA247_PROXY_URL` and `ADDA247_PROXY_SECRET` are no longer read by the workflow.

### Drive upload bridge Script Properties

In the Apps Script project containing `GoogleAppsScript/Code.gs`, configure:

- `UPLOAD_SECRET` — must match the GitHub Actions secret `GOOGLE_APPS_SCRIPT_SECRET`.
- `PHONE_SECRET` — a different long random secret, also stored on the phone as `ADDA_PHONE_SECRET`.
- `DRIVE_FOLDER_ID` — ID of the existing parent Google Drive folder where the desktop PDF is stored and the `Mobile` subfolder is created.

Enable the Advanced Google service **Drive API v3** in that Apps Script project. Deploy the script as a web app that executes as the script owner. The bridge authenticates incoming POST requests with the shared secret.

### Notification Apps Script Script Properties

In the separate live notification Apps Script project (single Code.gs file), configure ALERT_EMAIL and WEBHOOK_SECRET as described in [Email notifications](#email-notifications). LAST_NOTIFIED_RUN_ID is maintained by the webhook handler. The repository's GoogleAppsScript/Scheduler.gs is a helper/source-reference file, not the live deployed notification project.

## Android download workflow

Android delivery is handled by **Autosync for Google Drive** (MetaCtrl), not by GitHub Actions, Apps Script, or Termux. The production workflow uploads `Daily_Articles_Mobile.pdf` to the Google Drive `Mobile` subfolder. Autosync downloads that file to the configured local phone folder.

Recommended folder-pair configuration:

- **Remote folder:** the Google Drive `Mobile` folder.
- **Local folder:** a dedicated folder such as `Download/News_CA`.
- **Sync direction:** download only / cloud to local.
- **File selection:** synchronize `Daily_Articles_Mobile.pdf`.
- **Overwrite:** enabled, so the local copy is replaced when Drive has a newer version.
- **Delete synchronization:** disabled, to avoid deleting unrelated local or cloud files.
- **Background operation:** allow Autosync to run in the background and configure Android battery restrictions as needed.

Autosync's interval and background timing are controlled by the app and Android. The phone does not run the PDF generator, but Termux must stay active to collect Adda247 data and start the scheduled runs. Apps Script cannot directly write files into Android local storage; it uploads the PDF to Drive, and Autosync handles the phone download.

The previous FolderSync instructions are obsolete; Autosync for Google Drive is the selected synchronization app.

## Troubleshooting

### A workflow run is skipped after a manual trigger

Check the `confirm_drive_upload` input. It must be set to **yes** for a manual production run. The default is **no** by design.

### Adda247 articles show only a description or headline

In `~/logs/github-dispatch-cron.log`, check for `Full text NOT sent` (bridge URL, phone secret or Apps Script deployment), `No article body found` and `without full text`. In the workflow log, check `[Phone Data]`, `Drive data` and `Article layout cannot be rendered`.

### Adda247 sections are old or the run is degraded

In the run log, check the `[Phone Data]` lines and the warnings. On the phone, check the log for `failed listings` or `HTTP 403`, and confirm the run was started by the phone (its title ends with `adda-...`).

### No run at the scheduled time

Check that the phone is on and online, `sv status crond` shows it running, `crontab -l` shows the `github-dispatch.sh` line, and the log for errors such as `GitHub dispatch failed` (often an expired token).

### Google Drive upload fails

Confirm that `GOOGLE_APPS_SCRIPT_URL` and `GOOGLE_APPS_SCRIPT_SECRET` are configured, and that the Drive bridge has matching `UPLOAD_SECRET` and a valid `DRIVE_FOLDER_ID`. Also verify that the Advanced Drive API service is enabled and the web app deployment is current.

### No email arrives

Inspect the **Send completion email notification** step in the production workflow run and the notification Apps Script execution log. Confirm that ALERT_EMAIL and WEBHOOK_SECRET are set in the notification project, and that the GitHub Actions secrets NOTIFICATION_WEBHOOK_URL and NOTIFICATION_WEBHOOK_SECRET are configured and match. The GitHub Actions client waits up to 120 seconds for the webhook response. If that client-side wait times out, it does not by itself prove whether Apps Script already sent the email; check the Apps Script execution log and the inbox. The notification step uses `continue-on-error: true`, so a notification failure does not fail an otherwise successful production run.

### A PDF exists but an article is incomplete

A successful run means the pipeline completed, not necessarily that every source page supplied full article text. Inspect the `[Phone Data]` and `[SOURCE SUMMARY]` lines and the PDF's source links and notices.

## Known limits

- Full text depends on Adda247 keeping its article body in `div.entry-content`.
- Full text makes the PDFs much longer: six sample articles filled 43 mobile pages without images.
- Banking history starts from what page 1 showed when phone collection began (it reached back to 12 September 2026 on 4–5 December). Roughly 6–11 September is missing from the 90-day window until about 11 December 2026, and the PDF does not say so.
- Scheduled runs depend on the phone being on, online and allowed to run Termux.
- Some article images may be missing.
- Adda247's terms restrict copying and downloading; check that you have permission for this use (Grievance Officer: rohan.pahwa@adda247.com).

## Security notes

- Keep all shared secrets in GitHub Actions Secrets or Apps Script Script Properties.
- Never commit API tokens, proxy secrets, OAuth credentials, service-account JSON files, or private Drive identifiers that should remain confidential.
- The Apps Script web apps require a shared secret because their web-app endpoints are called by GitHub Actions.
- The Drive upload bridge accepts only the two expected PDF file names.
- Keep `ADDA_PHONE_SECRET` only on the phone; it can only replace the Adda247 data file.
- Keep the GitHub token limited to this repository with Actions read/write permission, and only in `~/.config/news-ca/github.env`.
- Review GitHub Actions logs before sharing them publicly, and redact any accidentally exposed credentials.

---

## Current operating model

- **Automatic production scheduling:** Termux cron dispatches the GitHub Actions production workflow every 3 hours.
- **Manual production generation:** GitHub Actions workflow dispatch with confirm_drive_upload=yes.
- **GitHub Actions cron:** Removed; do not add a second schedule while Termux is active.
- **Adda247 collection:** Termux on the phone; full text reaches GitHub Actions through the Drive data file.
- **PDF upload:** separate Apps Script Drive bridge.
- **Completion email:** production workflow's final notification step → direct Apps Script webhook; no GitHub workflow_run notification workflow and no Apps Script polling monitor.
- **Notification Apps Script:** webhook receiver only; no scheduler triggers.
- **Android PDF download:** Autosync for Google Drive downloads the Mobile/Daily_Articles_Mobile.pdf file to the configured local folder.

The GitHub Actions production workflow remains manually dispatchable, while Termux supplies its recurring dispatches and Adda247 data.