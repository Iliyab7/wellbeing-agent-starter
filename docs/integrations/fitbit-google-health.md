# Connect Wellbeing to Fitbit with the Google Health API

Use this playbook when a participant asks to connect Fitbit as a Wellbeing source. Perform the setup and verification with the tools and authority available on the current host. Explain manual steps in the participant's language.

```text
Fitbit → Google Health mobile app → Google Health API v4
       → hourly Google Apps Script → private Google Sheet → Wellbeing agent / Dot
```

Google Health API is the current Fitbit integration. The legacy Fitbit Web API was turned off on November 2, 2026. An iPhone can run the Google Health app. Apple Health (HealthKit) is a separate source, including when its data is visible in the Google Health account. For Apple Health exports through the existing Wellbeing intake, see [Phone setup](../../PHONE-SETUP.md). [Google Health API overview](https://developers.google.com/health/about)

## 1. Confirm the account, destination and scope

- Verify the exact Google account active inside the mobile app, the connected device and its last sync. Confirm the same account owns the Google Cloud project, runs Apps Script and can write the designated private workbook. An agent workspace login and its connected Google account can have different addresses.
- Reuse the participant's designated private Wellbeing workbook. Confirm recurring Fitbit access and which agent may read it. Ask whether the participant also wants the Google Health account-wide reconciled step total, which can include iPhone steps or other sources.
- Use an owner-only script project, with no public Sheet sharing or web app deployment. The owner approves Google consent and any required account setup. Keep account identifiers and source links in the participant's private records. Keep secrets in the owner's script properties and keep any one-time OAuth response in the setup session.

## 2. Install the Apps Script template

1. From the participant's Google account, create a standalone Apps Script project. In **Project Settings**, show the manifest file and copy the **Script ID**. In the editor, replace the default code with [Code.gs](fitbit-apps-script/Code.gs) and paste the [manifest](fitbit-apps-script/appsscript.json). Set the manifest's `timeZone` to the participant's local IANA zone before saving. The template uses the spreadsheet ID to limit its own writes. The standalone script's Google consent screen requests access to all the account's Sheets.
2. Use [Google Auth Platform Personal mode onboarding](https://console.cloud.google.com/auth/overview/personal) under that same account. Create a **Web application** OAuth client in a Personal mode Cloud project. Enter this exact authorized redirect URI with the Script ID from step 1.

   ```text
   https://script.google.com/macros/d/{SCRIPT_ID}/usercallback
   ```

3. In that Cloud project, [enable Google Health API](https://console.cloud.google.com/apis/library/health.googleapis.com). In the Apps Script project's **Google Cloud Platform (GCP) Project** setting, enter the Cloud project's numeric **project number** to link it. In **Google Auth Platform → Data Access**, register the three [read-only scopes](https://developers.google.com/health/scopes) below. Add the values manually if the scope picker doesn't show them. [Personal mode and token duration](https://support.google.com/cloud/answer/15549945) · [Linking Apps Script to a standard Cloud project](https://developers.google.com/apps-script/guides/cloud-platform-projects) · [Apps Script OAuth callback](https://github.com/googleworkspace/apps-script-oauth2#redirect-uri)

   ```text
   https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly
   https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly
   https://www.googleapis.com/auth/googlehealth.sleep.readonly
   ```

4. In the private Apps Script project, under **Project Settings → Script Properties**, add these settings and save.

   | Property | Value |
   | --- | --- |
   | `fitbitOwnerEmail` | Exact owner Google account used in the mobile app. |
   | `fitbitSpreadsheetId` | ID from the designated private Sheet URL, between `/d/` and `/edit`. |
   | `healthOAuthClient` | One JSON object with `client_id` and `client_secret` from the web OAuth client. |
   | `fitbitIncludeAccountSteps` | `true` if the participant authorizes reconciled steps from all Google Health sources. Omit for wearable-only steps. |

5. In Apps Script run `prepareFitbitAuthorization`. Complete Apps Script's own consent if prompted, then rerun the function. Open the private execution log's **Authorize Fitbit** link with the confirmed Google account and approve the Google Health read scopes. The separate web OAuth flow requests offline access and keeps the refresh token in that owner's Apps Script user properties. The Apps Script manifest holds its own runtime and Sheets permissions. [Google OAuth offline access](https://developers.google.com/identity/protocols/oauth2/web-server#offline)
6. After the completion page confirms the Health grant, run `installFitbitSync`. It performs an initial read and installs the hourly trigger if authorized. It can also install the trigger in the waiting state when the OAuth grant is valid and the Health profile still needs linking. Run `syncFitbit` for an immediate check. The hourly trigger runs on Google's servers, including when the participant's computer is off. This single-user route uses Apps Script quotas and does not require a separate paid server. [Installable triggers](https://developers.google.com/apps-script/guides/triggers/installable#time-driven_triggers) · [Apps Script quotas](https://developers.google.com/apps-script/guides/services/quotas)

## 3. Teach the agent how to read the source

The bridge owns the `Fitbit` tab and manages its daily rows. It rechecks today and the previous six days on ordinary runs to capture late syncs. On first install it reads up to 14 days and uses date-keyed rows to avoid duplicates. The configured script timezone determines the query window. Google groups data by its recorded civil time. [Google Health aggregate data](https://developers.google.com/health/aggregate-data)

Use the host's actual Google Sheets connector with the participant-authorized Google account. In the private source register, save the workbook ID, Fitbit tab ID, authorized purpose, recurrence and last verified read. Discover the current tab name from metadata when the owner renames it. Within the existing Wellbeing monitoring job, read the status block `A1:B4` and then header and recent data `A5:M12`. On direct questions, read the relevant dates. When monitoring is authorized, include the source in the existing job under [the Wellbeing execution guide](../../INSTALL.md).

| Read | Interpretation |
| --- | --- |
| `B1`, `B2`, `B3`, `B4` | Status, last attempt UTC, last full API success UTC, and queried window or unavailable types. Full API success can return an empty result. |
| `A`, `K`, `L` | Observation calendar date, day status, and fetch timestamp in UTC. Today's values can change after the next device sync. |
| `B` | Wearable steps from the Google/Fitbit wearable source family. Instances with multiple wearables need device-level evidence for attribution to a specific one. |
| `C:J` | Daily sleep minutes, deep and REM minutes, resting heart rate, HRV, SpO₂, workout count and workout active minutes when available. |
| `M` | Optional reconciled steps for all sources in the Google Health account. This can include iPhone/HealthKit data. Use one matching step total per day and avoid adding it to wearable steps or Apple Health totals. |

Preserve missing cells as unknown. Report source, date and freshness with each material observation. Treat the tab as read-only from Dot. This template stores daily summaries. Timestamped heart-rate samples, individual workout sessions and individual sleep stages are available for compatible data via the [Google Health record API](https://developers.google.com/health/reference/rest/v4/users.dataTypes.dataPoints), but require a separate detailed import and its own verification.

## 4. Verify setup with actual receipts

| Check | Evidence to read back |
| --- | --- |
| Cloud-to-Sheet | After a mobile sync, open `A1:B4` and the relevant data rows. Match a real dated metric to the appropriate source column. For a wearable claim, verify a wearable metric. |
| Unattended ingestion | Read back one active time-driven trigger for `syncFitbit`. Observe a completed **Time-Driven** execution in Apps Script **Executions**. Match the timestamp to a new Sheet attempt and re-read the relevant data row. |
| Agent read | From the target Dot or agent host, use its connected Google account to open the same Sheet and exact tab. Ask it to read the status and the date, column title and one participant-approved value from the same real row. Compare with an independent Sheet read. |

Record the three outcomes separately. An empty response proves API reachability only. A manual run proves interactive ingestion only. A Sheet link proves neither connector access nor reading the row. The original pilot verified unattended ingestion and Dot readback for account-wide steps from iPhone; device-specific metrics still need their own live acceptance on the participant's wearable.

## 5. Diagnose and recover

| Signal | Action |
| --- | --- |
| `ACCOUNT_NOT_LINKED` / awaiting Google Health profile | Link or migrate the confirmed Google account in the Google Health app, complete its profile privately, and sync the paired device. [Google Health account linking](https://developers.google.com/health/troubleshooting#handle-unlinked-google-accounts) |
| `DISALLOWED_OAUTH_SCOPES` | The pilot reproduced this with the mixed Apps Script token. Use the template's separate Health-only OAuth client and keep Sheets/runtime permissions solely in the script manifest. [Google Health errors](https://developers.google.com/health/reference/rest/v4/errors) |
| `redirect_uri_mismatch` | Compare the registered callback against the full Script ID and the exact callback path. |
| Google redirects to an Apps Script account error after consent | Try a browser profile signed into only the owner Google account. If the returned Apps Script URL contains a `continueUrl`, use the matching `/macros/d/{SCRIPT_ID}/usercallback` only. If that still cannot open, the owner can copy its one-time `code` value directly into the private `healthOAuthCode` script property and run `completeFitbitAuthorization` while the setup is still valid. The script removes the property before exchange. Start a fresh setup if it expired or was used. Keep the URL and code out of chat and support logs. |
| Token expires after a week in External Testing | Check the OAuth audience. Personal mode is for the single creator account and avoids that test-user limit. Use a new Personal project if the existing project is already External. Renew a revoked grant from the owner account. [Audience and expiry](https://support.google.com/cloud/answer/15549945) |
| API returns empty or M has steps while B is empty | Verify the active account and last device sync inside the phone app. The account-wide step total can contain HealthKit phone records before any wearable records exist. Query source families or device metadata before attributing steps to the tracker. [Data sources in Google Health](https://developers.google.com/health/endpoints#filter_and_aggregate_by_data_source_family) |
| Dot can find the Sheet but cannot read the tab | Check the connected Google account, workbook ID and tab metadata from the target host. Resolve the private permission and request the exact range again. |

To pause ingestion, run `stopFitbitSync` and verify the hourly trigger is gone. To revoke access, have the owner revoke the Google Health grant in [Google Account connections](https://myaccount.google.com/connections) and remove the affected source from the agent's monitoring scope. Retain or remove the previously written rows according to the participant's decision.
