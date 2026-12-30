# Greek Environmental Permit and Diavgeia Decision RSS Feeds

Automated RSS feeds of Greek environmental permit (EPRM / ΥΠΕΝ) and Diavgeia
decisions for target entities (`ΜΕΤΡΟ ΑΕΒΕ`, `Ten Brinke`, `ΑΚΙΝΗΤΑ ΘΡΙΑΣ`), published via
GitHub Actions and consumed by Outlook.

---

## 1. EPRM (ΥΠΕΝ) License Decision Feed

- **Generator:** `eprm_tools/generate_rss.py`
- **Output:** `eprm_tools/feed.xml`
- **Workflow:** `.github/workflows/rss.yml` (runs every 3 hours)
- **Source API:** `https://api.eprm.ypen.gr/v1/license-decisions`
- **Target entities:** `ΜΕΤΡΟ ΑΕΒΕ`, `Ten Brinke`, `ΑΚΙΝΗΤΑ ΘΡΙΑΣ`
- **Exclusions:** `ΕΛΛΗΝΙΚΟ ΜΕΤΡΟ Α.Ε.`, `ΑΤΤΙΚΟ ΜΕΤΡΟ Α.Ε.`,
  `ΘΡΙΑΣΙΟ ΕΜΠΟΡΕΥΜΑΤΙΚΟ ΚΕΝΤΡΟ Α.Ε.`, `ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΕΛΕΥΣΙΝΑΣ ΘΡΙΑΣΙΟ`

### Description details
Each item's `<description>` includes decision type and outcome, project carrier,
project name, category, PET code, address, project types, coordinates with Google Maps
link, administrative location hierarchy, licensing authority, boolean environmental
flags (Natura, EMAS, EPRTR, Seveso, etc.), protocol/ADA, dates, source, and links to
the decision PDF and Diavgeia page.

---

## 2. Diavgeia Decision Feed

- **Generator:** `eprm_tools/generate_diavgeia_rss.py`
- **Output:** `eprm_tools/diavgeia_feed.xml`
- **Workflow:** `.github/workflows/diavgeia_rss.yml` (runs every 3 hours)
- **Source API:** `https://diavgeia.gov.gr/luminapi/api/search` (Organization `50196` / ΑΠΟΚΕΝΤΡΩΜΕΝΗ ΔΙΟΙΚΗΣΗ ΑΤΤΙΚΗΣ)
- **Target entities:** `ΜΕΤΡΟ ΑΕΒΕ`, `ΑΚΙΝΗΤΑ ΘΡΙΑΣ` (queried via phrase searches for `"ΜΕΤΡΟ ΑΕΒΕ"`, `"ΜΕΤΡΟ Α.Ε.Β.Ε."`, `"ΑΚΙΝΗΤΑ ΘΡΙΑΣ"`)
- **Exclusions:** `ΕΛΛΗΝΙΚΟ ΜΕΤΡΟ`, `ΑΤΤΙΚΟ ΜΕΤΡΟ`, `ΘΡΙΑΣΙΟ ΕΜΠΟΡΕΥΜΑΤΙΚΟ ΚΕΝΤΡΟ`, `ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΕΛΕΥΣΙΝΑΣ ΘΡΙΑΣΙΟ`

### Description details
Each item's `<description>` includes subject, decision type and UID, thematic categories,
protocol number, ADA, issue/publish/submission dates, status, document type, non-revocable flag,
Diavgeia version, Adam, KHMDHS code, organization details, cooperating entities, organizational units,
signers, Gazette (ΦΕΚ) info, see-also references, extra registry meta fields, related decisions,
references/back-references, attachments, text snippet, and links to the decision PDF, Diavgeia decision page,
and JSON metadata API.

---

## Shared Engineering Patterns

- **Idempotency & Deterministic Output:** Both generators output sorted items, preserve `lastBuildDate` when content is unchanged, and include a staged-diff guard to prevent empty commits.
- **Safety Guards:** Refuse to overwrite existing feeds on 0 collected items or when fetch errors cause item count drops.
- **Robust Networking:** 3 retry attempts with linear backoff.
- **TTL Sync:** Both scripts define `TTL_MINUTES = 180`, validated automatically by their workflows against the cron interval (`0 */3 * * *`).
