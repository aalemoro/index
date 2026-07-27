# Publishing Index to the Mac App Store

Everything that has to be true before the app can ship, in the order it comes up.

Index is unusual for an App Store submission in one respect: it sends document
text to a third-party inference endpoint using a key the user supplies. That is
the thing review will ask about, and §4 is written to answer it before it is
asked.

---

## 1. Before you open Xcode

- **Apple Developer Program membership**, active. Individual is fine.
- **macOS 14+** and **Xcode 16+**.
- The repository as it stands builds without changes except for the signing
  identity in §2.

```bash
git clone https://github.com/alessandrogaudio03-wq/index.git
cd index
open Index.xcodeproj
```

Run the tests first (⌘U). They include the parity suite that asserts the Swift
engine matches the Python reference; if that fails, fix it before shipping,
because the two are supposed to be one instrument.

---

## 2. Signing and identifiers

| Setting | Value |
|---|---|
| Bundle identifier | `com.alessandrogaudio.index` |
| Team | your Developer Program team |
| Signing | Automatic |
| Hardened Runtime | on (already set) |
| App Sandbox | on (already set) |

In App Store Connect, register the bundle identifier before the first upload.

The entitlements file requests exactly three things, and you should be able to
explain each one:

```xml
com.apple.security.app-sandbox                       <!-- required -->
com.apple.security.files.user-selected.read-write    <!-- open PDFs, save exports -->
com.apple.security.network.client                    <!-- reach the inference endpoint -->
```

No camera, no microphone, no address book, no incoming connections, no
arbitrary filesystem access. If you add a capability later, add a sentence here
explaining why.

---

## 3. App Store Connect listing

**Name.** "Index" alone is almost certainly taken. Use a subtitle-bearing name
such as **Index — Document Data Extraction** and keep `Index` as the display
name in the bundle. Check availability before you write the rest of the listing.

**Subtitle** (30 characters): `Cited data from PDFs`

**Category:** Productivity. Secondary: Developer Tools or Business.

**Age rating:** 4+. There is no user-generated content, no web view, and no
social feature.

**Price:** free, or paid up front. Do not use a subscription for v1 — there is
no server-side cost to recover, since the user brings their own API key, and a
subscription against no recurring cost invites rejection under 3.1.2.

### Description

Lead with what the app refuses to do. That is the differentiator, and it is also
the honest framing:

> Index extracts structured data from financial filings and regulatory
> documents — and it will not give you a number it cannot show you the source
> of.
>
> Every value carries the passage it was read from, verified to exist in your
> document at a specific page and character range. Click a value and Index jumps
> to the page and highlights the exact words. Where a value cannot be traced
> back to the document, Index withholds it and tells you why, rather than
> quietly adding it to your data.
>
> Bring your own API key from any OpenAI-compatible provider. Your documents are
> never uploaded to us — Index has no servers.

### Keywords

`pdf,extraction,research,finance,data,csv,filings,regulatory,provenance,citation`

---

## 4. The review questions you will get, and the answers

**"Does the app collect data?"**
No. Answer "Data Not Collected" on the privacy questionnaire. Index has no
analytics, no crash reporting and no back end. Be ready to say so plainly:
*the developer operates no server and receives nothing.*

**"The app sends user content to a third party."**
It does, and the listing says so. What matters for review:

- The endpoint is chosen by the user and defaults to a service the user must
  register with themselves.
- Nothing is sent until the user presses Extract.
- The API key is stored in the keychain, not in preferences.
- No content is sent to the developer, ever.

Put this in the App Review notes verbatim.

**"How do we test it without an account?"**
This is the one that gets apps rejected. Provide, in the review notes:

- A test API key with a small credit limit, **or**
- Instructions to obtain a free key at build.nvidia.com, **and**
- A sample PDF and a sample schema so the reviewer can reproduce a run in under
  two minutes.

Attach `schemas/bank_disclosures.yaml` and a short PDF as review attachments.
A reviewer who cannot make the app do anything will reject it.

**"What is the offline behaviour?"**
Without a key the app opens, parses PDFs, shows page text and lets the user edit
a schema. It shows a clear message rather than failing silently. Say this — it
pre-empts a 2.1 rejection for "features that do not work".

### Privacy policy

Required because the app makes network requests. It can be short and should be
specific:

- Index does not collect, store or transmit personal data to the developer.
- Document text is sent only to the inference endpoint the user configures, only
  when the user starts an extraction.
- The API key is stored in the macOS keychain on the user's device.
- The developer operates no servers and receives no data.

Host it as a page in the repository (GitHub Pages is sufficient) and link it
from App Store Connect and from the app's About tab.

---

## 5. Screenshots

macOS screenshots must be 2880×1800, 2560×1600, or 1440×900. Take real ones
from a running build — the images in the README are marked as rendered mockups
and must **not** be used on the store listing.

Five, in this order:

1. **The main window mid-review**, with a value selected and the source pane
   highlighting the passage. This is the app in one image.
2. **A withheld cell**, with the explanation visible. Shows the honesty.
3. **The schema editor**, with a field's description and guidance filled in.
4. **A finished run** with the status counts along the bottom.
5. **Settings**, showing the key stored in the keychain and temperature fixed
   at 0.

Caption each one. Reviewers read them, and so do users.

---

## 6. Build and upload

```bash
# Archive
xcodebuild archive \
  -project Index.xcodeproj \
  -scheme Index \
  -configuration Release \
  -archivePath build/Index.xcarchive

# Then: Xcode → Window → Organizer → Distribute App → App Store Connect
```

Notarisation is handled by App Store distribution. If you also want a direct
download outside the store, that build needs separate notarisation with
`notarytool` and Developer ID signing rather than App Store signing.

---

## 7. Version bumps

`MARKETING_VERSION` and `CURRENT_PROJECT_VERSION` live in the target's build
settings. `Index/Info.plist` reads them through `$(...)`, so change them in one
place.

Keep `index.__version__` in the Python package and `MARKETING_VERSION` in step.
The manifest records the Python version and the app records its own; two runs
that disagree on which produced them are a debugging problem you do not want.

---

## 8. Before you tap Submit

- [ ] `python -m unittest discover -s tests -t .` passes
- [ ] `python scripts/generate_fixtures.py --check` passes
- [ ] ⌘U in Xcode passes, including the parity suite
- [ ] The app runs with no API key and says something useful
- [ ] The app runs with a key end to end on a real filing
- [ ] Export produces a CSV that opens correctly in Excel and in pandas
- [ ] Screenshots are from a real build, not the README mockups
- [ ] Review notes contain a test key or a two-minute path to one
- [ ] Privacy policy is live and linked
- [ ] No key, token or credential is in the repository (`CI` checks this)
