# Mobile apps, store publishing and customer systems

This guide covers what the platform does when a requirement includes a mobile app, and how customers connect their
own databases, Microsoft 365 / Google workbooks, document extraction and app store accounts.

## What gets built

When a requirement mentions a mobile app (Android, iPhone, Flutter, APK, Play Store, App Store and similar), the plan
always contains three deliverables, as is standard practice:

| Deliverable | Task | Where |
|---|---|---|
| Flutter mobile app for Android and iPhone | T-MOB | `mobile/` (`pubspec.yaml`, `lib/`, `test/`) |
| Admin web app to manage everything the mobile app creates (roles, lists, review queues, sync status, re-sync, export, audit) | T-WEB | `web/`, at `/admin` |
| Public website about the product, with Google Play and App Store badges | T-WEB | `web/`, at `/` |

The store badges read `STORE_ANDROID_URL` and `STORE_IOS_URL`. A badge is hidden until its URL is set, so the site can go
live before the app is in the stores.

The agents do not write the `android/` and `ios/` folders. The build adds them with `flutter create`, sets the
application ID / bundle ID, and adds camera permissions when the app uses `image_picker` or `camera`.

## How builds work

Builds run on GitHub-hosted runners in the customer's own repository:

1. When the project is published, the platform adds `.github/workflows/asf-mobile.yml` to the `asf/*` branch. The
   default branch is never written.
2. **Delivery → Mobile app → Build** pushes a tag on that branch: `asf-build-android-…`, `asf-build-ios-…`,
   `asf-store-android-…` or `asf-store-ios-…`. The tag starts the workflow.
3. The platform follows the run and keeps the result as a project file. Its status is visible in the Delivery tab, with
   a link to the GitHub run.

| Button | Runner | Result | Needs |
|---|---|---|---|
| Build test APK | Ubuntu | `…-android-apk-….apk`, installable on any Android phone | Nothing beyond GitHub |
| Publish to Google Play | Ubuntu | AAB signed with the upload key, uploaded to the chosen track | Google Play details, upload key, approval |
| Build simulator app | macOS | `…-ios-simulator-….zip` (Runner.app) for the iPhone simulator in Xcode | Nothing beyond GitHub |
| Send to TestFlight | macOS | Signed IPA uploaded to TestFlight, from where it can be submitted to the App Store | App Store Connect details and signing assets, approval |

Notes:
- macOS runner minutes cost more than Linux minutes on private repositories.
- **iPhone:** Apple only allows apps to be installed on real iPhones through its own channels. Testing on a real device
  needs the customer's paid Apple Developer account, through TestFlight. Without an account, the simulator build is the
  closest option.
- **Google Play:** Google requires the very first App Bundle of a new app to be uploaded by hand in Play Console.
  After that the platform uploads every release. Use release status `draft` until the app has passed its first review.

### GitHub token permissions

A fine-grained token with these permissions on the repository:
- Contents, Pull requests: read & write
- Workflows, Actions, Secrets, Variables: read & write
- Metadata, Checks: read

If the token cannot write workflow files, the code is still published, and the user is told to grant the missing
permissions.

## Sharing test builds

For each finished build:
- **Download.** Signed-in users download the file.
- **Copy link.** A download link that works for 7 days without signing in, to send to testers.
- **Email to testers.** Sends the same link to up to 20 addresses, with install instructions. On Android, testers allow
  installs from their browser. iPhone simulator builds explain how to open them in Xcode.

## Store releases are approved

A store release creates an approval of type `store_release` with high risk. Only users with deployment permission can
request or approve one. The approval says whether the latest release passed all its gates. Nothing is sent to GitHub or
the store until it is approved.

Store credentials are copied into the repository's Actions secrets for that run only. They are encrypted on the platform
with the repository's public key (libsodium sealed box). Test builds never receive store credentials. These Actions
variables are set:

`ASF_APP_ID`, `ASF_APP_NAME`, `ASF_API_BASE_URL`, `ASF_IOS_BUNDLE_ID`, `ASF_IOS_TEAM_ID`, `ASF_ASC_ISSUER_ID`,
`ASF_ASC_KEY_ID`, `ASF_PLAY_TRACK`, `ASF_PLAY_STATUS`

### Android upload key

Customers who already have an upload key upload it (PKCS12 or JKS). Customers new to Google Play click **Generate Android
upload key**. The platform creates an RSA 4096 PKCS12 key that is valid for 30 years. **Back up key** downloads it with its
password, and the download is audited. Keep the backup safe; with Play App Signing, a lost upload key can be reset
through Google support.

### Permissions and platform settings

The publication also adds `.github/asf/platform_setup.py`, which the workflow runs after `flutter create`:

- **Android:** it adds `INTERNET`, which Flutter's template only puts in debug builds, so release APKs can reach the
  backend. It also adds the permissions the app's packages need: camera (`image_picker`, `camera`), camera,
  microphone and Bluetooth audio (`livekit_client`, `flutter_webrtc`), notifications and reboot (`flutter_local_notifications`),
  and location (`geolocator`). Anything else goes in `mobile/platform/android_manifest_additions.xml`, a `<manifest>`
  with `<uses-permission>`, `<application>` children (services, receivers) and `<main-activity>` intent filters.
- **Google Play policy:** `READ_SMS`, `RECEIVE_SMS`, `READ_CALL_LOG`, `QUERY_ALL_PACKAGES` and similar permissions
  are allowed only for default SMS, phone or assistant apps
  ([Play policy](https://support.google.com/googleplay/android-developer/answer/10208820)). The build removes them
  with a warning unless the repository variable `ASF_ALLOW_RESTRICTED_PERMISSIONS` is `true`. Apps that work with
  messages accept text shared from other apps, or use a notification listener that the user switches on after an
  in-app disclosure.
- **iOS:** it adds the usage descriptions those packages need and any keys in `mobile/platform/ios_info_plist.json`.

## Customer systems (Connections tab)

| Type | What the platform checks | Variables in the generated app |
|---|---|---|
| External database (PostgreSQL, MySQL, MariaDB, SQL Server, Oracle, MongoDB) | PostgreSQL: a real sign-in. Others: the port is reachable. | `EXTERNAL_DB_ENGINE/HOST/PORT/NAME/USER/PASSWORD/SSL` |
| Microsoft 365 OneDrive / SharePoint Excel | Graph sign-in (client credentials), workbook and table found, column names read | `MS_TENANT_ID`, `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_DRIVE_USER`, `MS_EXCEL_FILE_PATH`, `MS_EXCEL_TABLE` |
| Google Sheets | Service account sign-in, spreadsheet and tab found | `GOOGLE_SHEETS_ID`, `GOOGLE_SHEETS_TAB`, `GOOGLE_SERVICE_ACCOUNT_JSON` |
| Google Drive Excel workbook (.xlsx) | Service account sign-in, the file is an .xlsx and the account can edit it | `GDRIVE_XLSX_FILE_ID`, `GDRIVE_XLSX_SHEET`, `GOOGLE_SERVICE_ACCOUNT_JSON` |
| Video and audio meetings (LiveKit Cloud or self-hosted) | A signed room-list call is accepted | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` |
| Photo / document data extraction (Azure Document Intelligence, Google Vision, OpenAI vision, self-hosted Ollama vision) | The endpoint is reachable | `EXTRACTION_PROVIDER`, `EXTRACTION_ENDPOINT`, `EXTRACTION_MODEL`, `EXTRACTION_API_KEY` |
| Google Play Console | A Play edit can be opened for the package, then it is discarded | — (build secrets) |
| App Store Connect | API key accepted and an app exists for the bundle ID; signing assets present | — (build secrets) |
| Android upload key | The keystore opens with its password | — (build secrets) |

Rules:
- Secrets are encrypted at rest (Fernet), never returned by the API, never logged and never sent to an AI model.
- Agents see only each system's type, non-secret settings, the variable names and implementation guidance. For
  example, the Excel guidance gives the Graph endpoint for adding rows and asks for an outbox so that every record is
  eventually synced, with its sync status shown in the admin web app.
- A read-only database connection tells the agents never to write to or migrate that database.
- Trial organisations cannot target private network addresses (SSRF guard).

### Worked example: photo → data → OneDrive Excel → admin web app

Requirement: *"Field staff take a photo of a receipt with the Android camera. The system extracts the data, adds it to an
Excel workbook on OneDrive, and shows it in the admin web app."*

1. Planning picks up mobile, the admin web app and public website, integration (OneDrive / Excel) and AI (extraction).
2. Connect **Microsoft 365 Excel**: an Entra app registration with the `Files.ReadWrite.All` application permission
   (admin consent), the workbook path and a formatted table, for example `Receipts`. **Check connection** lists the
   table's columns.
3. Connect **Photo / document data extraction**, for example Azure `prebuilt-receipt`.
4. The agents build:
   - The Flutter app: camera capture with `image_picker`, compression and upload.
   - The backend: an extractor interface, a typed schema, confidence scores and an outbox that writes Graph table rows.
   - The admin web app: a receipt list, a correction queue for low-confidence fields, sync status and re-sync.
5. Build a test APK, email it to testers, then publish to Google Play after approval.

## API reference

| Method | Path | Permission |
|---|---|---|
| GET | `/api/v1/connections/catalogue` | projects.view |
| GET / PUT | `/api/v1/projects/{id}/connections` | view / integrations.manage |
| POST | `/api/v1/projects/{id}/connections/{cid}/test` | integrations.manage |
| DELETE | `/api/v1/projects/{id}/connections/{cid}` | integrations.manage |
| POST | `/api/v1/projects/{id}/connections/android-upload-key` | integrations.manage |
| GET | `/api/v1/projects/{id}/connections/{cid}/upload-key-backup` | integrations.manage (audited) |
| GET | `/api/v1/projects/{id}/mobile` | projects.view |
| POST | `/api/v1/projects/{id}/mobile/publish` | projects.edit |
| POST | `/api/v1/projects/{id}/mobile/builds` `{platform, purpose, api_base_url}` | workflow.run (+ deploy.execute for store) |
| POST | `/api/v1/projects/{id}/mobile/builds/{bid}/share` | workflow.run |
| POST | `/api/v1/projects/{id}/mobile/builds/{bid}/link?artifact_id=` | workflow.run |
| GET | `/api/v1/public/mobile-downloads/{token}` | signed 7-day token |
