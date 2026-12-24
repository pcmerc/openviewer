# OpenViewer

Web-based EEG review for studies written to shared storage. Clinicians sign in
with SSO, pick a study, play or scrub through the waveforms with montages,
filters and quantitative trends, and leave timestamped comments. Comments on
LAY/DAT studies are written back into the `.lay` `[Comments]` section.
Many clinicians can review and comment on the same study at the same time.

> **Regulatory note.** EEG review software and quantitative EEG trends are
> regulated as medical device software in most jurisdictions (e.g. FDA
> 21 CFR 882.1400). Establish the intended use and regulatory pathway before
> clinical deployment.

## Features

| Area | What it does |
| --- | --- |
| Study discovery | Polls configured SMB / NFS / EFS mounts for new and changed studies; detects recordings that are still growing ("Live"). |
| Study list | Search, filter by location, stage (from `inprogress` / `complete` folders) and review state, sort by update, recording date, name or length. Shared review state per study (not reviewed → in review → reviewed, with who and when), set from the list or while reviewing; changes are audited. Assign studies to a reader (only readers who can see the study's location are offered) and work from **My queue**; assignments are audited. Mark a study **Urgent** or **STAT** and give it a due time from its row: unread STAT studies go to the top of the list, the assigned reader is notified, a badge shows the time left or how long it is overdue, and **STAT and urgent** and **Overdue** filters, an overview count and a **Priority and due time** sort find them. Priority changes are audited. |
| Overview and patient view | An overview above the list counts your queue, unassigned studies, your draft reports, reports to sign, trainee reports waiting for co-signature and reports signed in the last 7 days; click a tile to filter the list. It also shows the median time from a study's arrival to its signed report (last 30 days), the longest-waiting study and each reader's open and signed work. Counts cover only locations you can access. **N EEGs** on a study opens every EEG for that patient (by MRN) that you can see. Save a set of filters under a name (search text is never saved). Tick several studies to assign them to a reader or unassign them at once; each change is audited. |
| Notifications | The bell in the top bar counts unread notices: a study assigned to you, a study of yours marked STAT, an **@mention** in a comment (type `@` in the comment box to pick a reader who can see the study), a report sent to you to co-sign or returned to you, and a signed report on a study you're assigned to or helped write. Click a notice to open the study (at the comment, for a mention). Notices hold only ids and who acted, are shown only while you can still access the study's location, and are removed after 30 days once read (90 days if unread). In-app only; nothing is emailed. |
| Formats | LAY/DAT (`.lay` header + raw int16 `.dat`), EDF / EDF+ (incl. annotations), BDF / BDF+ (24-bit EDF). Pluggable reader interface for more. |
| Other signals | EDF and BDF signals recorded at another rate than the EEG (SpO2 once a second, respiration, a pulse wave) are shown in strips of their own under the EEG, on the same time axis, each in the unit the file gives and with its range printed under the label. A percentage is shown on 90 to 100 unless it goes lower. Calipers measure them in their own unit, a comment can be about one of them, and **Channels** shows or hides each. They are not part of montages, filters, trends, detection or EDF+ export. |
| Review | Canvas waveform display, playback (smooth scrolling 0.5–8×, or auto-paging: a new page every 1–10 s, waiting for data), timeline scrubber, page indicator and go-to-time, montages (referential, average, double banana, transverse), LFF / HFF / notch, sensitivity, timebase, calibration mark, clock or elapsed time, keyboard shortcuts (press **?** for the full list). Caliper measurement (drag on a channel for Δt, frequency and ΔV). Per-montage channel layout saved in the browser: hide, reorder and per-channel sensitivity. Previous / next comment, of all comments or one category (e.g. only seizures). Saved views (montage, timebase, sensitivity and filters; keys 1–9). Copy a link to the current time for a colleague (it opens only for people with access). Split view (**S**) pins a page beside the current one to compare two times of a recording: page or scrub the pinned side on its own (**[** / **]**), swap the two (**Shift + S**), link them so both move together and keep their gap (also while playing), pin a comment's page from the comments list, and see the pinned page marked on the timeline. A copied link keeps the split. Optional channel colours by hemisphere (left, right, midline, non-EEG). Snapshot of the EEG on screen with scale bars and settings, as PNG or print, anonymous unless the patient details are ticked; snapshots are audited. |
| Trends | Left/right FFT spectrograms, aEEG (semi-log), alpha/delta ratio, a left-right asymmetry index, suppression ratio, an optional rhythmicity spectrogram (how far each frequency stands above the background, which makes seizures and periodic patterns stand out), and a seizure-burden row once seizures are marked: the share of each stretch marked as seizure, with the total and the worst hour. Seizure burden counts what readers marked (the report's seizure log, comments in a seizure category that have a length, and confirmed candidates), with overlaps counted once; it detects nothing. Choose which rows to show (kept in the browser), hover for the value at a time, click to jump. |
| Activation and sleep | **Activation** in the toolbar (**M**) opens a panel that marks hyperventilation start and end (**H**), photic stimulation with its flash rate, eyes open and closed (**O**, **Shift + O**) and sleep stages (Awake, N1, N2, N3, REM: **W**, **1**, **2**, **3**, **R**). The keys work only while the panel is open, so a stray key never writes a comment. The marks are ordinary comments in reserved categories, so they are written to the `.lay`, searched and exported like any other comment. The timeline shows the procedures as bands and the stages as a hypnogram, and the usual technologist wording in file comments ("HV start", "Photic 10 Hz", "Eyes closed", "Stage N2") is recognised too. **Activation and sleep** in the Report panel writes what was done and for how long into Findings; what it showed is left to the reader. |
| Event review | The grid button in the review header (**E**) shows every comment and every open spike or seizure candidate as a small clip of EEG, in the montage, filters and scale you are reading with, with the event marked. Filter by comments or candidates and by category, and choose 5, 10 or 20 second clips. Arrow keys move between clips and **Enter** opens one in the recording. From a clip you can confirm (**Y**) or dismiss (**X**) a candidate, and change the category of a comment you may edit or delete it; the usual rules apply, so other readers' comments stay read-only. Clips load a few at a time as they scroll into view. |
| Review coverage | OpenViewer keeps track of which stretches of a recording have been on each reader's screen (a page counts once it has been shown for a moment, or played through). The timeline shows what you have read, the eye button in the header shows the share and what other readers have covered, and **U** goes to the next stretch you have not seen. **Start over** clears your own record. It can be turned off in Settings; it records what was displayed, not what was looked at. |
| Earlier EEGs | The Report panel lists the patient's earlier EEGs: studies with the same MRN, recorded before this one, in locations you can access. In another location the patient's name has to match as well, because two sites can use one number for different people. Pick one to read its signed report (unsigned reports are not shown), see what changed in the standardized findings since then, open it in a new tab, or put the two recordings **side by side** with the same montage, filters and scale. Reading an earlier report is audited against that study. |
| Tablets and touch | On a touch screen, swipe to turn the page, pinch sideways for seconds per page and up-down for sensitivity, tap to place the comment time and tap-and-hold to write a comment there. Controls grow to finger size, the side panel becomes a drawer on a narrow screen, and the toolbars take fewer rows. **Focus view** (**F**) hides the header and toolbars on any device. **Measure** in the header (shown on touch screens) turns a one-finger drag into calipers on the channel under the finger: time, frequency and amplitude, with guide lines through the corner being dragged. Drag a corner to adjust it; tap to clear. |
| Analysis | Power spectrum of the page or a measured stretch (left and right hemisphere means, any single channel, band power table). Scalp maps of band power or voltage at a moment, on the average reference. Spike and seizure **candidates**: an on-demand search of the whole study marks possible events on the trace for a reader to confirm (which adds a comment) or dismiss; reviewed candidates survive a new search. This is an automated screening aid, not validated for diagnosis. Searches and reviews are audited. |
| Artifact reduction | **AR** in the toolbar (**A**) takes eye movement, muscle and heartbeat out of what is drawn, in every montage. The EEG is separated into components in overlapping 20-second blocks, and a component is removed only if it fits a narrow description: slow and largest by far at Fp1/Fp2 or F7/F8 (eye), most of its power above 25 Hz and spread over a wide band (muscle), or following the ECG channel (heartbeat, when there is one). It needs at least 8 EEG channels. It is an aid for reading through artifact, **not a validated tool: it can leave artifact in and it can remove real activity**, so it is off whenever a study is opened, the EEG and every snapshot say when it is on and what was removed on the page, and the recording is never changed. Anything on a single electrode is left in on purpose, because a pop and a one-electrode spike look the same to it. Spectra, scalp maps, trends, detection, event clips and EDF+ export always use the EEG as recorded. |
| Montages | Built-in referential, average, double banana, transverse and reduced montages, plus a montage editor: build derivations (channel minus channel, the average, or as recorded) from any starting montage. Saved montages are private; admins can share them with everyone. They apply to any recording that has their channels. |
| Comments | Categories (a standard list managed by admins), durations, one-key event marking (**Shift + 1–9** adds a comment with the first nine categories at the clicked time or the middle of the page), author and timestamps; `.lay` write-back; read-only display of comments already in the file. A comment can be **about particular channels**: click a channel and add it in the comment box, or tick channels in **Choose…**. The mark is then drawn on those rows (a heavy line at the start and a band over the duration) with only a thin line through the rest. In another montage it follows the electrodes, so a mark made on F7-T3 shows on F7 and T3 in a referential montage. The channel names are listed with the comment in the panel, event review, report, search and EDF+ export, and go at the end of the text in the study file in brackets (`Spike: phase reversal [F7-T3, T3-T5]`), since the file has no field for them. |
| Interpretation reports | Write the report beside the EEG: clinical history, technique, findings, impression and clinical correlation, started from templates that admins manage. Insert the study's comments into the findings. The draft is shared by everyone who reviews the study, saves as you type and detects concurrent edits. Signing locks the report, marks the study reviewed and records a SHA-256 of the signed text (checked whenever the report is shown); later changes are addenda. The study list shows draft and signed reports. Every step is audited; report text never goes into the audit log. |
| Report phrases | Text you write often, kept as phrases with a short code. In a report section, type `.code` and **Space** or **Tab**, or pick from the quote button's list (searchable; phrases can be limited to one section). `[ ]` marks a blank to fill in: the first is selected when the phrase goes in and **F2** moves to the next. Everyone keeps their own phrases (Settings, or **Manage phrases** in the list) and admins keep a shared set for the site; your own phrase wins when the codes match. |
| Daily reports | A recording that runs past a day (long-term monitoring, ICU) gets a **Daily reports** section in the Report panel: one note per day, cut at midnight on the recording's clock (or at `OV_DAILY_REPORT_HOUR`). Each day shows its date, length and the seizures marked in it, jumps to its start, takes report phrases and can add the day's seizure count. The note is a shared draft, saved as you type, with a warning if a colleague changed it first. An attending signs each day, which locks it (trainees write but do not sign); the signer or an admin can reopen it. **Daily notes** in Findings pulls the days into the final report, and signing the final report freezes them. The days that have a note are also listed, each with its own signature line, in the report PDF and on the printable report, and the search across studies finds them. |
| Attached documents | Upload reports from other systems (or referral letters, scans) to a study: PDF, Word (.docx), PNG, JPEG or plain text, up to `OV_MAX_DOCUMENT_MB` (default 25). They sit at the top of the study's Report panel; drag files onto it or choose Upload. Anyone who can open the study can download them; clinicians and admins can upload. Only the uploader or an admin can delete one. The type is checked from the file's content and downloads are always attachments. Files are stored in the database (encrypted at rest with it), never in the watched folders, and follow the study if it moves to another folder. Uploads, downloads and deletions are audited without file names. |
| Video | Video recorded with a study plays in a window over the EEG, in step with it: click the EEG to see that moment, press Space to play both (at 0.5–8×, or sweeping across each page when auto-paging), **V** to show or hide it. A line on the EEG marks the moment on screen, and the timeline shows which stretches have video. MP4 and WebM files found beside the study are streamed as they are; AVI, ASF, WMV, MPEG, MOV and MKV files are converted to MP4 on the server when a reader asks, where that is set up. A reader can correct the alignment, for one file or the whole study, and the correction is shared. See [Video](#video). |
| Structured findings and seizure log | In the Report panel, **Standardized findings (ACNS)** records the background (symmetry, posterior dominant rhythm, predominant frequency, continuity, voltage, reactivity, variability, anterior-posterior gradient, sleep transients, sporadic epileptiform discharges) and rhythmic and periodic patterns (e.g. LPD+F, GRDA, SI-BIPD with location, frequency, prevalence, duration, evolution and sharpness) from pick-lists in standardized critical care EEG terminology. The **seizure log** lists each seizure (ESz, ECSz, ESE, ECSE, BIRDs or ictal-interictal continuum) with start, end, onset and clinical signs; **From comments** fills it from the study's seizure comments. **Write into Findings** turns it all into sentences. The structured findings are part of the signed content and its SHA-256. |
| Report PDF | **PDF** in the Report panel (or on the printable page) downloads the interpretation as a PDF: patient and recording details, the report sections, the standardized findings, the seizure log, daily notes with their signatures, the signature with its SHA-256, and addenda. A draft is marked as not signed on every page. The file name holds no patient details; each download is audited (`report.pdf`). |
| Trainee co-signature | People in a trainee group (`OV_TRAINEE_GROUPS`: residents, fellows) read and write reports like any reader but cannot sign. They **Send for co-signature**, optionally to a named attending, and can recall the report until it is signed. An attending (any reader who is not a trainee) sees it under **To co-sign** on the overview and in the study list, is notified, and then co-signs it (with a statement that becomes part of the signed report), changes the text first, or returns it with a note. The signed report, its PDF and the printable page name both people. The trainee, the time it was sent and the statement are covered by the signature's SHA-256. See [Trainees and co-signature](#trainees-and-co-signature). |
| Search | **Search** in the top bar finds comments, report text, standardized findings, the seizure log, addenda and daily notes across every study you can access. Every word (or "quoted phrase") has to appear in the same comment or the same report; results are grouped by study, newest recording first, with the matching passage highlighted. A comment opens the recording at that moment, a report opens the study with its report. The words you search for are sent in the request body, never in a URL, and are never logged, audited or stored in the browser. |
| Reports and export | Printable study report (patient and recording details, review state, the interpretation with signature and addenda, and optionally all comments) from the study list or the review screen; print to paper or PDF. EDF+ export of the current page, a time range or the whole study (up to `OV_MAX_EXPORT_SECONDS`, default 2 hours), anonymized by default, with comments as EDF+ annotations. Both are audited. |
| Collaboration | Live comment sync (~4 s), “also viewing” presence, conflict detection on edits, write-back safe under concurrent writers. |
| Security | Cognito OIDC (code + PKCE) or custom JWT, multi-factor authentication (off, optional, required for admins, or required for everyone), server-side sessions, 15-min idle logoff, CSRF protection, location-based access control, append-only audit log, strict CSP. |
| Roles | `admin` (audit log, system status, rescan, comment categories, report templates, shared report phrases), `user` (review, comment, write and sign reports), `trainee` (a `user` whose reports need an attending's co-signature), `dev` (API access to system status only, no Admin page). |

## Architecture

```
Browser (React SPA)  ──HTTPS──>  ALB (TLS, WAF)  ──>  OpenViewer containers (FastAPI, N replicas)
                                                         │        │
                                     Cognito Hosted UI <─┘        ├──> PostgreSQL (RDS): studies, comments,
                                     (Entra ID, Okta, …)          │     sessions, presence, audit log
                                                                  └──> Study mounts: EFS / NFS / SMB
```

* **Stateless app tier.** Sessions, login state, comments and presence are in
  PostgreSQL, so any replica can serve any request and replicas can be added
  behind the load balancer.
* **One scanner at a time.** Every replica runs the scanner thread, but a
  PostgreSQL advisory lock means only one indexes at any moment; another takes
  over automatically if that replica dies.
* **Bounded reads.** The browser requests fixed-size, decimated windows
  (≤ 120 s, ≤ 20 k points per channel); files are never streamed whole.
* **One page of the study list at a time.** PostgreSQL does the list's
  filtering, counting and sorting, and only the rows shown are read. An open
  list and overview refresh every 15 seconds while the browser tab is visible.
  In a test with 5,000 studies, one replica answered about 50 of these requests
  a second (about 29 with 50,000 studies), with PostgreSQL and the test client
  sharing its four cores. Each visible list makes two every 15 seconds; add
  replicas from there, and measure with your own load (see [Load test](#load-test)).
* **A limit on requests at once.** A replica works on as many requests as its
  database connections can serve (`OV_DB_CONNECTIONS`, 20 with the default of
  30), and the others wait their turn. A request that waited 30 seconds is
  answered with 503. `/healthz` never waits, so a busy replica is not taken for
  a dead one.
* **Many readers in one study.** Its trends are computed once per replica and
  shared. Comments saved at the same moment go into the study file together.
  While someone drags along the timeline, the browser loads at most four pages
  at a time and drops those already passed.
* **Comment write-back** takes a per-study lock (in-process and a PostgreSQL
  advisory lock across replicas). It then reads the current comment set,
  rewrites only the comment lines this app owns, writes a temp file, re-checks
  the original is unchanged and atomically renames it. Lines written by other
  software are preserved byte-for-byte.

### Code map

```
backend/app/
  formats/        format readers (base interface, LAY/DAT, EDF/BDF)
  layfile.py      .lay parsing and comment-section editing
  eeg.py          montages, filters, decimation, trends
  artifact.py     artifact reduction for display (eye, muscle, heartbeat)
  burden.py       seizure burden from what readers marked
  coverage.py     review coverage: merging the stretches a reader has seen
  daily.py        daily reports: cutting a long recording into days
  protocol.py     activation procedures and sleep stages from comments
  compare.py      what changed between two reports' standardized findings
  analysis.py     spectra and scalp maps
  detect.py       spike and seizure candidate search
  reporting.py    interpretation report sections, signing hash, search text
  acns.py         standardized terminology (structured findings, seizure log)
  pdf.py          dependency-free PDF writer; report_pdf.py lays out the report
  documents.py    accepted types and safe names for attached documents
  video.py        video files beside a study: discovery, header parsing, timing
  video_convert.py  converting video browsers cannot play to MP4 (ffmpeg), and the cache of copies
  scanner.py      polling indexer
  catalog.py      the study list as database queries: filters, counts, sorting
  entries.py      missing studies: what they hold, removing them, joining two entries
  writeback.py    locked, atomic .lay comment write-back
  auth.py         Cognito token verification, sessions, CSRF, roles
  audit.py        audit log
  api/            HTTP routes (auth, studies/comments, detections, reports, phrases, daily, coverage,
                  documents, videos, search, compare, admin)
frontend/src/
  pages/          Studies, Review, Search, Settings, Admin, Login
  components/     EegCanvas, TrendsPanel, Timeline, CommentsPanel,
                  AnalysisDialog, DetectionsPanel, ReportPanel, Documents,
                  StructuredFindings, Notifications, VideoPanel,
                  ProtocolPanel, PriorStudies, EventReview, Phrases,
                  Coverage, DailyReports
```

## Authentication

Two sign-in methods are supported. Each is enabled by configuring it, so you
can run Cognito only, a custom JWT issuer only, or both (the login page then
offers both buttons). Development sign-in is disabled whenever either is
configured.

### AWS Cognito

1. Create (or reuse) a user pool and add **Entra ID** and **Okta** as
   federated identity providers (SAML or OIDC).
2. Make group membership reach the token. Either map the IdP's group attribute
   or use a **pre-token-generation Lambda** that writes the groups into
   `cognito:groups`. If you put them in another claim, set `OV_GROUPS_CLAIM`.
3. Create an app client: *authorization code grant*, scopes
   `openid email profile`, callback URL `https://<host>/auth/callback`,
   sign-out URL `https://<host>/`. A client secret is optional (PKCE is always
   used); if set, provide it from Secrets Manager.
4. Set the `OV_COGNITO_*` variables (see `deploy/env.example`) and map groups
   to roles with `OV_ADMIN_GROUPS`, `OV_USER_GROUPS`, `OV_TRAINEE_GROUPS` and
   `OV_DEV_GROUPS`. The dev role sees the system status only: on its own it
   opens no studies, whatever locations its groups are listed for.

The browser never sees tokens: the server exchanges the code, verifies the ID
token (signature via the pool's JWKS, issuer, audience, expiry, `token_use`,
nonce) and issues an opaque `HttpOnly; Secure; SameSite=Lax` session cookie.
Optional `Authorization: Bearer` access tokens for service clients can be
enabled with `OV_ALLOW_BEARER_TOKENS=true`.

### Custom JWT (e.g. a token-exchange Lambda)

For tokens minted by your own issuer rather than Cognito. Set `OV_JWT_ISSUER`
(the exact `iss`), `OV_JWT_AUDIENCE` (the `aud` the issuer puts in tokens for
OpenViewer) and the public key source: `OV_JWT_JWKS_URL` or a PEM in
`OV_JWT_PUBLIC_KEY`. Claim names are configurable: `OV_JWT_GROUPS_CLAIM`
(default `groups`; a list, or a comma/space-separated string),
`OV_JWT_USERNAME_CLAIM` and `OV_JWT_EMAIL_CLAIM`.

Tokens are checked for signature, issuer, audience, expiry and `sub`, and are
rejected if valid for longer than `OV_JWT_MAX_LIFETIME_MINUTES` (default 60).
Only asymmetric algorithms are accepted (`OV_JWT_ALGORITHMS`, default
`["RS256","ES256"]`). Shared-secret HS256 is refused on purpose: the app would
then hold a key able to mint tokens for any user.

**Browser sign-in contract.** Set `OV_JWT_LOGIN_URL`. The button sends the
browser there with `redirect_uri`, `state` and `nonce` query parameters. After
authenticating the user, the issuer redirects to:

```
{redirect_uri}#token=<jwt>&state=<state, unchanged>
```

The token travels in the URL fragment, which browsers never send to servers or
in `Referer` headers. The page removes it from the address bar and history at
once, then posts it to `/auth/jwt/exchange`, which:

* checks the request's `Origin`;
* matches `state` to a single-use sign-in started in that same browser
  (this blocks login CSRF);
* verifies the token, accepts it only once, and sets the usual session cookie.

If the token carries `nonce`, it must match; set `OV_JWT_REQUIRE_NONCE=true` to
make the nonce mandatory, which binds each token to a single sign-in attempt.
`OV_JWT_LOGOUT_URL` is where users go after signing out, and
`OV_JWT_DISPLAY_NAME` labels the button.

With `OV_ALLOW_BEARER_TOKENS=true`, API clients may also send the custom JWT as
`Authorization: Bearer`. The token's `iss` selects which verifier applies.

### Multi-factor authentication

Admins choose who needs a second factor under **Admin → Users**:

| Policy | Who is asked for a second factor |
|---|---|
| Off | Nobody. People can't set up an authenticator; existing ones are kept but not asked for. |
| Optional (default) | People who turned on an authenticator in Settings → Account. |
| Required for admins | As Optional, and every administrator. |
| Required for everyone | Everyone. |

Until an admin chooses, `OV_MFA_POLICY` applies (`off`, `optional`, `admins` or
`required`; default `optional`). A change applies to open sessions on their
next request: someone newly required is asked for a code, or to set up an
authenticator, before they can continue. People can turn their own
authenticator on in Settings → Account, and off again (with a current code or
a recovery code) unless the policy requires it of them. Policy changes are
audited.

Where a second factor is needed:

* **From the identity provider.** If the ID token (Cognito) or JWT (custom
  issuer) shows a multi-factor sign-in, nothing more is asked. That means an
  `amr` value in `OV_MFA_AMR_VALUES` (default `["mfa","hwk","otp"]`, RFC 8176)
  or an `acr` value in `OV_MFA_ACR_VALUES` (empty by default). Entra ID, Okta
  and Auth0 send `amr: ["mfa", …]` after MFA. Cognito's own ID tokens carry no
  `amr`, even when the user pool requires MFA, so add one with a
  pre-token-generation Lambda if you want Cognito MFA to count.
* **Otherwise, OpenViewer's authenticator.** Until the second factor is done,
  the session can only reach the two-factor step, `/api/me` and sign-out. A
  sign-in that stops there expires after `OV_MFA_PENDING_MINUTES` (default
  10). When setting it up, the person scans a QR code into an authenticator app (TOTP, RFC 6238) and gets
  ten single-use recovery codes. After that, each sign-in asks for a code.
  Codes cannot be reused. Five wrong codes in a row lock the authenticator for
  15 minutes. Passing the step issues a new session id. People can get new
  recovery codes under Settings → Account. An admin can reset someone's
  authenticator (lost phone) under Admin → Users; that signs the person out
  everywhere. Admins cannot reset their own.
* **Bearer tokens** (`OV_ALLOW_BEARER_TOKENS`) can't carry an OpenViewer code.
  Where a second factor is needed, a token that doesn't show MFA keeps only the
  `dev` role (system status, no patient data).
* Development sign-in never counts as multi-factor; it follows the policy like
  any other sign-in.

Authenticator secrets are encrypted in the database with AES-GCM under
`OV_MFA_SECRET_KEY`. Recovery codes are kept only as keyed hashes.
`OV_MFA_SECRET_KEY` is 32 random bytes in base64 and is **required in
production**, whatever the policy (so it can be changed at any time); keep it in Secrets Manager like the database password:

```bash
openssl rand -base64 32
```

If the key is lost or changed, existing authenticators can't be read: an admin
then resets them and people set them up again.

## Access control

Study visibility comes from **location permissions**: each watched location in
`locations.yaml` lists the groups allowed to see it (see
`deploy/locations.example.yaml`). Locations are defined by the deployment, not
the UI, so no user can point the service at arbitrary paths. A study outside
your locations returns 404, and the attempt is audited.

### Watched folders

Each location is one folder, scanned recursively (up to 8 levels and a
million entries; hidden files and symlinks are skipped, and no part of a
study's path may be a link when it is opened) every `OV_SCAN_INTERVAL_SECONDS`. Paths are
exact (no wildcards), and `locations.yaml` is read at startup, so adding a
location means a restart. For a share laid out per client, with recordings
in an in-progress folder that are moved to a completed folder after
processing, use one location per client. Don't put one location inside
another: its studies would be listed in both, for the readers of either (a
warning is logged at startup):

```yaml
locations:
  - id: client1
    name: Client 1
    path: /mnt/data_store/client1      # covers inprogress/ and complete/
    groups: [eeg-client1]
    allow_comment_writeback: true
```

Study files are treated as untrusted. One whose header claims impossible or
extreme values (a sampling rate over 100 kHz, more than 1,024 channels, a
`.lay` over 4 MB) is listed under **Studies needing attention**; only the
first 20,000 comments of a file are read, and a step that would need too much
memory for one recording is refused. A study can have 5,000 comments made
here and a report 100 addenda.

#### Moved and missing studies

A study is identified by its path, so a move or rename would normally show
up as a new study. When a study disappears and another appears **in the same
location** with the same patient ID, test date and test time (or, failing
that, containing a comment line OpenViewer wrote into the original), the
original entry follows the files, but never to a study with a different
patient ID; an administrator can relink that one. Comments keep their
authors and stay editable, and comments that processing removed from the
`.lay` are written back into it. If more than one study could match, nothing
is moved and the original stays listed as missing in Admin. Moves between
two different locations are not followed. Matching covers any study that
holds work: comments, a report, daily notes, attached documents, or a review
status, assignment or priority.

Administrators clear up what is left under **Admin → Locations & scanner →
Studies needing attention**, for locations their own groups can open:

* **Relink** connects a missing study to the study its files became, in the
  same location. If the MRN, recording date and start time don't all match,
  the administrator has to confirm that it is the same recording. Two entries
  that both have a report, daily notes or reviewed events are never joined.
  Relinking can't be undone.
* **Remove** takes a missing study off the list and out of the counts. An
  entry with no saved work is deleted. One that holds any is kept under
  **Removed**, where its report can be downloaded and it can be restored.

Study files are never touched, and a removed study is listed again if its
files are found again (a share that was only disconnected, for example).
Each removal, restore and relink is in the audit log.

### Video

Video is read from the study's own folder. OpenViewer offers **MP4**
(`.mp4`, `.m4v`; H.264 plays everywhere) and **WebM** files as they are:
browsers play them, and nothing is copied. Other video files (AVI, ASF, WMV,
MPEG, MOV, MKV) are placed on the timeline the same way but have to be
converted before a browser can play them; see
[Converting video](#converting-video).

Which files belong to a study:

* files in the study's folder whose name starts with the study's file name
  (`ST001.lay` → `ST001_cam1_….mp4`), or every video in the folder when it
  holds a single study;
* files in a sub-folder named after the study (`ST001/`, `ST001_video/`) or,
  for a single-study folder, `video/` or `videos/`;
* files listed in an index file `ST001.video.json` next to the study.

When each file starts, first match wins:

1. the index file: `start` (local date and time) or `offset` (seconds from
   the start of the recording), and optionally a `camera` name;
2. a date and time in the file name, year first: `…_2026-12-15_14-30-00.mp4`
   or `…_20261215_143000.mp4`;
3. the recording time stored inside the file. It is in UTC, so set
   `OV_TIMEZONE` (or `timezone:` on the location) to the recorders' zone;
4. a study's only video with no time of its own is taken to start with the
   recording.

```json
{"videos": [
  {"file": "ST001_cam1_0001.mp4", "start": "2026-12-15T14:30:00", "camera": "Bedside"},
  {"file": "video/overview.webm", "offset": 0, "camera": "Room"}
]}
```

Times are matched to the recording's clock sync points, so a recording that
was paused or runs past midnight stays in step. Files that overlap in time
are offered as cameras. A file with no time is listed as not placed until a
reader places it. To correct the timing, a reader chooses **Align** in the
video window, clicks a moment on the EEG, stops the video on the same moment
and saves; the correction is stored in the database (the files are not
changed), applies to everyone, survives rescans and can be undone.

Video is streamed with HTTP range requests under the same access rules as
the study, by an id: file names never appear in URLs, responses or logs.
Viewing, conversion and alignment are audited (`video.view`,
`video.convert`, `video.align`). Set `OV_VIDEO_ENABLED=false` to turn the
feature off. Behind a reverse proxy, allow long-lived responses and do not
buffer them to disk.

#### Converting video

Off by default. To turn it on, give the server a folder for the converted
copies:

```
OV_VIDEO_CONVERT_DIR=/var/cache/openviewer/video
```

The release image includes ffmpeg; elsewhere install it (`apt-get install
ffmpeg`) or point `OV_VIDEO_FFMPEG` at it. When a study has video a browser
can't play, the review screen says so and a reader chooses **Convert**. The
files are converted in the background, one at a time, those nearest the
moment on screen first, and each one appears in the video window when it is
ready; the reader can keep reading meanwhile. A file that can't be converted
is reported, and Convert tries it again. The copies are MP4 (H.264, at most
720 lines, mono AAC sound) with nothing carried over from the original but
the pictures and the sound. The original files are never changed. Where a
file has no time in its name or in an index file, the recording time found
inside it during conversion places it.

| Setting | Default | |
|---|---|---|
| `OV_VIDEO_CONVERT_DIR` | *(empty: off)* | Folder for the converted copies. Absolute path, writable by the service. |
| `OV_VIDEO_CONVERT_CACHE_GB` | `50` | Size of that folder. The least recently watched copies are removed first; a removed copy is converted again when asked for. |
| `OV_VIDEO_CONVERT_KEEP_DAYS` | `30` | Copies nobody has watched for this long are removed. |
| `OV_VIDEO_CONVERT_THREADS` | `2` | CPU threads one conversion may use. |
| `OV_VIDEO_CONVERT_TIMEOUT_SECONDS` | `3600` | Longest one file may take. |
| `OV_VIDEO_CONVERT_MAX_HOURS` / `_MAX_FILE_GB` | `12` / `4` | Longest and largest copy; the rest of a longer file is left out. |
| `OV_VIDEO_FFMPEG` | `ffmpeg` | The program to run (name or full path). |

What to know before turning it on:

* **The copies are patient video.** Put the folder on encrypted storage that
  only the service account can read (the service creates files there
  readable by itself alone), keep it out of backups that are less protected
  than the study folders, and count it in your retention policy: a copy
  stays until nobody has watched it for `OV_VIDEO_CONVERT_KEEP_DAYS`, even
  if the study or its video file is removed sooner (empty the folder to
  remove copies at once; they are made again when asked for). File names
  there are hashes: they do not name a patient, a study or a source file.
* The container runs with a read-only root filesystem, so the folder must be
  a mounted volume (see `deploy/docker-compose.prod.yml`). Several servers
  can share one folder (for example on EFS): each file is converted once,
  and all of them see when it is ready.
* Conversion uses CPU. As a guide, with the default two threads on a
  current server core an hour of 640×480 video took about two minutes and an
  hour of 1080p about eight (measured on test patterns; camera video is
  slower). One file is converted at a time per server process, at low
  priority, so reading stays responsive; size the hosts with that in mind.
* Source files are untrusted input. ffmpeg runs without a shell, as the
  service's unprivileged user, reading only the one file handed to it (it is
  not told the file's name, and network, playlist and script inputs are
  refused), with a time limit and a size limit. Keep ffmpeg patched: rebuild
  or pull the image regularly.
* ffmpeg is separate software under its own licence (GPL as Debian builds
  it); OpenViewer runs it as a program and does not link to it. Build the
  image with `--build-arg WITH_FFMPEG=false` to leave it out.

### Trainees and co-signature

Put residents and fellows in a group listed in `OV_TRAINEE_GROUPS` (default
`openviewer-trainee`). A trainee is a reader: the group gives the `user` role
too, and location access works as for everyone else. The difference is in
signing:

* A trainee cannot sign. **Send for co-signature** locks the draft for them
  and marks the study **To co-sign**. They may name an attending, who is
  notified; with nobody named, the study's assigned reader is notified if
  that person can sign. Any attending who can see the study can co-sign it.
* The attending can change the text, then **Co-sign**, or **Return** the
  report with a note. A returned report is a draft again and the trainee is
  notified. The trainee (or an admin) can **Recall** a report that has not
  been signed yet.
* By default a trainee can add an addendum to a signed report and mark a
  study reviewed, like any reader. To leave both to attendings, turn on
  **Admin → Users → Trainees → Require an attending**. It also keeps
  trainees from reopening a reviewed study; they can still start a review.
  It applies at once, and each change is in the audit log.
* Nobody co-signs their own report, including someone who was a trainee when
  they sent it.
* The statement offered at co-signature comes from `OV_COSIGN_ATTESTATION`;
  the attending can edit it. It is stored with the report and covered by the
  signature hash, together with the trainee and the time the report was sent.
* An attending who signs an ordinary draft (one that is not waiting for
  co-signature) signs it as their own report, as before.

Whether someone is a trainee is read from their groups at sign-in, so moving
a person out of the trainee group takes effect the next time they sign in.

## HIPAA-relevant controls

* Audit log of sign-ins, study opens, data/trend access, comment views,
  lists of a patient's earlier studies and of notifications (repeated reads are
  coalesced to one row per user, address and study every 5 min), report views, EDF exports (range and
  whether they were anonymized), snapshots, assignments, priority and due
  time changes, spectrum and map
  views, candidate searches and reviews, interpretation report views
  (including an earlier report read for comparison, recorded against that
  study), edits,
  submissions for co-signature, recalls, returns (never the note),
  signatures, addenda and PDF downloads (which sections changed, never the text),
  daily note views, edits, signatures and reopening (which day and how long
  the note is, never the text),
  report phrase changes (how many, and the codes of shared ones, never the
  text), a reader clearing their review coverage,
  searches across studies (how many words and how many studies matched, never
  the words),
  video viewing and alignment (never the file name),
  document uploads, downloads and deletions (id, type, size and SHA-256,
  never the file name), two-factor events, comment changes and admin
  actions. A
  database trigger makes the table append-only. Stream it to CloudWatch / S3
  Object Lock for long-term retention.
* Multi-factor authentication, by an admin-chosen policy (choose "Required
  for everyone" where your risk assessment calls for MFA): the identity
  provider's, when its token shows it, otherwise OpenViewer's authenticator
  app. Set-up, turning it off, codes (accepted and refused), lockouts,
  recovery-code use, policy changes and admin resets are audited.
* Automatic logoff after 15 minutes of inactivity, enforced on the server,
  with a 60-second warning in the UI. Background polling does not keep a
  session alive.
* EDF exports are anonymized unless the user unticks it: patient name, MRN,
  birth date and recording date are replaced as EDF+ prescribes. Comment
  text is exported as written. Download file names carry only a study id.
* No PHI in application logs: query strings and file paths are never logged,
  and errors are logged with their type and place in the code, not their
  message. The study list sends what was searched for in the request body, so
  that it doesn't reach a load balancer's access log either. A request that fails validation is
  answered with what was wrong, never with what was sent.
* `Cache-Control: no-store` on all API responses, a strict CSP
  (`script-src 'self'`, no inline scripts), `frame-ancestors 'none'` and HSTS.
* Optional patient-name masking (initials) in the UI.
* Infrastructure you must provide: TLS on the ALB, encryption at rest (RDS,
  EFS, EBS), private subnets, an AWS BAA, and backups.

## Images and releases

Images are published to **`ghcr.io/pcmerc/openviewer`** for `linux/amd64` and
`linux/arm64` (Graviton) by `.github/workflows/ci.yml`:

| Event | What runs | Image tags |
| --- | --- | --- |
| Pull request | Tests, image build and vulnerability scan | none (nothing is published) |
| Push to `main` | The same, then publish | `edge`, `sha-<commit>` |
| Tag `vX.Y.Z` (made on merge when `VERSION` changes, or pushed by hand) | The same, then publish and a GitHub Release | `X.Y.Z`, `X.Y`, `X` (from 1.0), `latest`, `sha-<commit>` |

Tags with a suffix (e.g. `v1.2.0-rc.1`) become pre-releases and do not move
`latest`. Deploy a full version (`0.1.0`) or, better, a digest; avoid `latest`
and `edge` in production.

**Cutting a release:** bump `VERSION` (`0.2.0`, or `0.2.0-rc.1` for a
pre-release) in its own pull request and merge it. On that merge,
`.github/workflows/tag-release.yml` tags the merge commit `v0.2.0` and starts
CI on the tag, which publishes the image and the GitHub Release. CI checks on
every pull request that `VERSION` is valid and doesn't go backwards; merging
a `VERSION` that is already tagged does nothing.

A tag pushed by hand still releases, as long as it points at a commit on
`main`:

```bash
git tag -a v0.2.0 -m "OpenViewer 0.2.0"
```

```bash
git push origin v0.2.0
```

If a tag ruleset protects `v*` tags, allow GitHub Actions to create them, or
the automatic tag is refused.

The release notes list the image digest and tags, the commits since the last
release, and the upgrade steps. The release also attaches
`docker-compose.prod.yml`, `env.example` and `locations.example.yaml`.

**Supply chain:**

* Python dependencies are installed from `backend/requirements.txt`, which is
  hash-locked; npm dependencies come from `package-lock.json`.
* The image runs as UID 10001, has no `pip`, and works with a read-only root
  filesystem and all Linux capabilities dropped.
* Each build is scanned with Trivy and fails on fixable CRITICAL
  vulnerabilities. The scan runs in a job without publishing credentials.
* Published images carry an SBOM and a signed build-provenance attestation.
  To verify an image before deploying it:

```bash
gh attestation verify oci://ghcr.io/pcmerc/openviewer:0.1.0 -R pcmerc/openviewer
```

* Dependabot opens weekly updates for Python, npm, the base images and the
  Actions used by the workflow.

**Pulling from ECS/EKS:**

* A new GHCR package is private. Either make it public (Package settings → Change
  visibility; the image holds no secrets or data), or give ECS a GitHub token
  with `read:packages` through Secrets Manager (`repositoryCredentials`).
* If you need private images inside AWS, mirror them with an ECR pull-through
  cache.

**Single host:** `deploy/docker-compose.prod.yml` runs a released image with
migrations as a one-shot service before the app, plus the same hardening:

```bash
OPENVIEWER_VERSION=0.1.0 docker compose -f deploy/docker-compose.prod.yml up -d
```

**Version shown in the app:** the admin status page shows the image's version
and commit, from `OV_VERSION` and `OV_REVISION`, which are set at build time.

## Deployment on AWS

* **Compute:** ECS or EKS, two or more replicas behind an ALB. EFS mounts work
  on Fargate. **NFS and SMB shares need EC2-backed ECS or EKS** (host mounts
  or the NFS / SMB CSI drivers), because Fargate mounts only EFS.
* **Database:** RDS PostgreSQL 16 with TLS (`sslmode=verify-full`).
* **Database connections:** each replica opens up to `OV_DB_CONNECTIONS`
  (default 30, at least 12). Keep the sum over all replicas, with room for the
  extra ones during a rolling update, below the database's `max_connections`.
* **Health check:** `/healthz`.
* **Mounts:** read access for review; write access where
  `allow_comment_writeback` is on. After a write-back, the `.lay` is owned by
  the container's UID (10001), so ensure the recording system can still
  rewrite it.
* Set `FORWARDED_ALLOW_IPS` to the ALB subnets so audit IPs are correct.
* **Task hardening:** `readonlyRootFilesystem: true`, drop all capabilities,
  run as user `10001`, and leave privileged mode off.

### Database migrations

The schema is managed with Alembic (`backend/app/migrations`, shipped in the
image). The app never changes the schema in production: at startup it checks
that the database is at the latest revision and refuses to start if it is not.
Apply migrations as a deploy step before rolling out new tasks, for example as
a one-off ECS task using the same image and secrets:

```bash
alembic upgrade head
```

The container's working directory already holds `alembic.ini`, and the
database URL comes from `OV_DATABASE_URL`. To review the SQL before running it
(e.g. for change control), render it without connecting:

```bash
alembic upgrade head --sql
```

Downgrading the initial revision is refused, because it would drop the audit
log. Development and docker compose set `OV_AUTO_MIGRATE=true`, which applies
migrations at startup under a PostgreSQL advisory lock so concurrent replicas
cannot race. After changing `models.py`, generate a revision with
`alembic revision --autogenerate -m "..."` from `backend/`, review it, and run
the tests: `test_migrations_match_models` fails if models and migrations
disagree.

## Load test

`backend/tools/load_test.py` imitates readers and reports how long they wait.
Each sends what the browser sends: lists refresh, pages turn and load ahead,
comments reach everyone in the study, video plays and is scrubbed. More readers
join in each step until a limit is exceeded.

Run it against a **separate test server with an empty database**, never the real
one: it signs in as made-up readers, writes comments and fills the audit log. It
needs development sign-in, which production refuses, and stops if the server
holds any study it did not make.

1. Make the studies on the storage you want to measure (3.1 GB; see `--help` for
   other sizes). This step needs numpy, the test itself only Python 3.11.

   ```bash
   python backend/tools/load_test.py studies /mnt/loadtest
   ```

2. Start the test server as you would in production (same size, replicas, load
   balancer and kind of database), reachable only from your own network, with
   `/mnt/loadtest` as its only location (`allow_comment_writeback: true` to
   include writing comments to the files) and these settings instead of the
   sign-in ones:

   ```
   OV_ENVIRONMENT=staging
   OV_DEV_AUTH_ENABLED=true
   OV_MFA_POLICY=off
   ```

3. Run it from another machine, first with everyday use, then with everyone in
   the same study, playing its video and commenting:

   ```bash
   python backend/tools/load_test.py run https://openviewer-test.example.internal --readers 50,100,200,400
   ```

   ```bash
   python backend/tools/load_test.py run https://openviewer-test.example.internal --readers 10,25,50,100 --reading 100 --studies-open 1 --video 100 --comment-every 20
   ```

Remove the test server and its database afterwards.

For orientation, **one replica** on a four-core machine it shared with PostgreSQL
and the test itself, with the studies on a local disk:

| Readers doing this at once | Passed with | Over the limits with |
| --- | --- | --- |
| Half have the list open, half read different studies | 150 | 200 |
| All read the same study, a comment from each every 2 minutes | 75 | 100 |
| All in the same study, playing and scrubbing its video, a comment from each every 20 seconds | 25 | 50 |

A replica uses about one CPU core for this, and then needs company: two replicas
carried 50 of the last kind. Network storage is slower than a local disk, so
measure with your own. The studies fit in memory here; for the storage itself,
make more of them than the server's memory holds.

## Local development

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r backend/requirements-dev.txt
```

```bash
python backend/tools/make_sample_study.py sample-data/icu --name demo --minutes 10
```

```bash
cd backend && pytest
```

```bash
cd frontend && npm ci && npm run dev
```

Python dependencies are declared with version ranges in
`backend/requirements.in` and `requirements-dev.in`, and locked with hashes in
the matching `.txt` files. After changing an `.in` file, re-lock from
`backend/` with pip-tools:

```bash
pip-compile --generate-hashes --allow-unsafe --strip-extras requirements.in
```

```bash
pip-compile --generate-hashes --allow-unsafe --strip-extras requirements-dev.in
```

Or run everything with `docker compose up --build`: dev sign-in, synthetic
data from `sample-data/`, http://127.0.0.1:8000. Dev sign-in refuses to start
when `OV_ENVIRONMENT=production`. Tests run on SQLite by default; set
`OV_TEST_DATABASE_URL` to run them against PostgreSQL.

## Format roadmap

Clinical EEG systems write about 70 recording formats. Formats whose readers
require a Windows-only vendor SDK are out of scope. The rest, in suggested
order, depend on getting sample files to validate against:

1. **Done:** LAY/DAT, EDF / EDF+ (which also covers the EDF exports most
   acquisition systems offer), BDF / BDF+.
2. **Next:** formats with public specifications or mature open-source
   readers, by file type: `.trc`, `.eeg` + `.pnt`, `.erd`, `.e`, `.mff`,
   `.ns*`, `.cnt` and MEF (Multiscale Electrophysiology Format).
3. **Later:** legacy and less common formats, as demand and sample data allow.

## Known gaps / next steps

* The spike and seizure candidate
  search is a simple screening aid, not a validated detector, and the
  rhythmicity spectrogram and seizure burden are aids for the reader, not
  detectors.
* Sleep stages are marked by a reader; there is no automatic staging.
* Earlier EEGs are matched by MRN (and by name across locations). Studies
  recorded without an MRN are not matched.
* Daily notes are listed after the report in the PDF and the printable
  report with their own signatures; the final report's signature covers them
  only if they are pulled into Findings with **Daily notes**. A recording
  file has no time zone, so days are cut on its own clock, and a recording
  with no start time is cut into 24-hour blocks.
* Review coverage shows what was on screen, not that it was read. It is kept
  per reader on the server and is not part of the signed report.
* Artifact reduction has been checked only on synthetic recordings with
  artifacts of known shape (`tests/test_artifact.py`); it has not been
  validated on clinical EEG. Heartbeat removal needs an ECG channel, and
  electrode pops, sweat and movement artifact are not reduced. It costs about
  0.1 s of one CPU core per 10 seconds of EEG the first time a stretch is
  shown; results are kept in memory (up to 64 MB per server process).
* Signals at another rate than the EEG are shown as recorded: no filters, no
  trends, and they are left out of EDF+ exports. The EEG is taken to be the
  rate most signals share, so in a file where a few EEG channels were sampled
  differently those channels appear as other signals, outside the montages.
* Video conversion is on request, per study: files are not converted ahead
  of time, so the first reader of a study with AVI, ASF, WMV or MPEG video
  waits for it. It has been tested with files made by ffmpeg, not with files
  from EEG recorders; vendor formats that are not standard AVI / ASF / MPEG
  will fail to convert and are reported as such. A conversion in progress is
  lost if the server restarts (asking again restarts it).
* Search matches text as typed (no stemming or synonyms) by scanning comments
  and report text. That is fast for tens of thousands of studies; a very
  large archive would want a PostgreSQL trigram or full-text index.
* Rate limiting is expected at the ALB / WAF.
* Attached documents are not virus-scanned. Downloads are always attachments
  with a type checked from the content, but scan them at the endpoint or add
  a scanner (e.g. GuardDuty Malware Protection) if your policy requires it.

## Licence

Copyright (C) 2026 pcmerc

OpenViewer is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License, version 3, as published by the
Free Software Foundation (`GPL-3.0-only`).

OpenViewer is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR
A PARTICULAR PURPOSE. See the [GNU General Public License](LICENSE) for more
details.

Releases up to and including 0.1.19 were published under the MIT License, and
copies obtained under it keep that licence.
