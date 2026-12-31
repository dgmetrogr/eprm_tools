import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

SEARCH_URL = "https://diavgeia.gov.gr/luminapi/api/search"
VIEW_URL = "https://diavgeia.gov.gr/luminapi/api/decisions/view/{ada}"
DETAIL_URL = "https://diavgeia.gov.gr/luminapi/api/decisions/{ada}"
UNIT_URL = "https://diavgeia.gov.gr/luminapi/api/units/{uid}"
DOC_URL = "https://diavgeia.gov.gr/doc/{ada}"
VIEW_PAGE_URL = "https://diavgeia.gov.gr/decision/view/{ada}"
API_URL = "https://diavgeia.gov.gr/luminapi/api/decisions/{ada}"

ORGANIZATION_UID = "50196"
ORGANIZATION_LABEL = "ΑΠΟΚΕΝΤΡΩΜΕΝΗ ΔΙΟΙΚΗΣΗ ΑΤΤΙΚΗΣ"
# Optional extra narrowing. Leave None to query the whole organization:
# unitUid:"76316" (Δ/ΝΣΗ ΠΕΡΙΒΑΛΛΟΝΤΟΣ & ΧΩΡΟΤΑΞΙΚΟΥ ΣΧΕΔΙΑΣΜΟΥ) returns only
# one hit for these terms, while four Ten Brinke decisions of the same
# organization sit in other units or carry no unit id at all.
UNIT_UID = None

# Phrase queries (quoted) so Diavgeia matches the company name, not loose words.
SEARCH_TERMS = [
    '"ΜΕΤΡΟ ΑΕΒΕ"',
    '"ΜΕΤΡΟ Α.Ε.Β.Ε."',
    '"ΑΚΙΝΗΤΑ ΘΡΙΑΣ"',
]
TERM_LABELS = {
    '"ΜΕΤΡΟ ΑΕΒΕ"': "ΜΕΤΡΟ ΑΕΒΕ",
    '"ΜΕΤΡΟ Α.Ε.Β.Ε."': "ΜΕΤΡΟ ΑΕΒΕ",
    '"ΑΚΙΝΗΤΑ ΘΡΙΑΣ"': "ΑΚΙΝΗΤΑ ΘΡΙΑΣ",
}
EXCLUDED_MARKERS = [
    "ΕΛΛΗΝΙΚΟ ΜΕΤΡΟ",
    "ΑΤΤΙΚΟ ΜΕΤΡΟ",
    "ΘΡΙΑΣΙΟ",
    "ΘΡΙΑΣΙΟ ΕΜΠΟΡΕΥΜΑΤΙΚΟ ΚΕΝΤΡΟ",
    "ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΕΛΕΥΣΙΝΑΣ ΘΡΙΑΣΙΟ",
]
TARGET_MARKERS = [
    "ΜΕΤΡΟ ΑΕΒΕ",
    "ΜΕΤΡΟ Α.Ε.Β.Ε",
]

PAGE_SIZE = 100
FEED_TITLE = "Διαύγεια - Αποφάσεις ΜΕΤΡΟ ΑΕΒΕ / ΑΚΙΝΗΤΑ ΘΡΙΑΣ"
FEED_LINK = "https://diavgeia.gov.gr"
FEED_DESCRIPTION = (
    "Automated RSS feed of Diavgeia decisions that mention ΜΕΤΡΟ ΑΕΒΕ or "
    f"ΑΚΙΝΗΤΑ ΘΡΙΑΣ, organization {ORGANIZATION_UID} ({ORGANIZATION_LABEL})"
)
# Keep in sync with the workflow cron: '47 */3 * * *' -> every 180 minutes
TTL_MINUTES = 180

# Meta fields rendered explicitly; everything else in the meta list is kept
# under "Λοιπά πεδία μητρώου" so unseen decision types still show their fields.
KNOWN_META_KEYS = {
    "Θέμα",
    "Είδος",
    "Αρ. πρωτοκόλλου",
    "Ημερομηνία έκδοσης",
    "Θεματικές κατηγορίες",
    "Φορέας",
    "Οργανωτικές Μονάδες",
    "Υπογράφοντες",
}


class Fetcher:
    def __init__(self):
        self.unit_cache = {}

    def json(self, url, attempts=3, backoff=5):
        last_error = None
        for attempt in range(1, attempts + 1):
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                    "Accept": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    return json.loads(response.read().decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < attempts:
                    time.sleep(backoff * attempt)
        raise last_error

    def unit_label(self, uid):
        if uid in self.unit_cache:
            return self.unit_cache[uid]
        label = ""
        try:
            data = self.json(UNIT_URL.format(uid=urllib.parse.quote(str(uid))), attempts=2)
            label = ((data or {}).get("organizationDTO") or {}).get("label") or ""
        except Exception:  # noqa: BLE001
            label = ""
        self.unit_cache[uid] = label
        return label


def esc(value):
    return html.escape(str(value), quote=False)


def last_sunday(year, month):
    if month == 12:
        day = datetime(year + 1, 1, 1) - timedelta(days=1)
    else:
        day = datetime(year, month + 1, 1) - timedelta(days=1)
    while day.weekday() != 6:
        day -= timedelta(days=1)
    return day


def athens_to_utc(naive):
    """Convert a naive Europe/Athens timestamp to an aware UTC datetime."""
    start = last_sunday(naive.year, 3).replace(hour=1, minute=0, second=0)
    end = last_sunday(naive.year, 10).replace(hour=1, minute=0, second=0)
    guess = naive - timedelta(hours=2)
    if start <= guess < end:
        return (naive - timedelta(hours=3)).replace(tzinfo=timezone.utc)
    return guess.replace(tzinfo=timezone.utc)


def parse_local(value):
    if not value:
        return None
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
        try:
            return datetime.strptime(str(value).strip(), fmt)
        except ValueError:
            continue
    return None


def clean_snippet(entry):
    if not isinstance(entry, dict):
        return ""
    parts = entry.get("documentText") or []
    if isinstance(parts, str):
        parts = [parts]
    cleaned = []
    for part in parts:
        text = re.sub(r"<[^>]+>", " ", str(part))
        text = html.unescape(text)
        text = " ".join(text.split())
        if text:
            cleaned.append(text)
    return " … ".join(cleaned)


def format_value(value):
    if value is None or value == "" or value == []:
        return ""
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            rendered = format_value(item)
            if rendered:
                parts.append(f"{key}: {rendered}")
        return "; ".join(parts)
    if isinstance(value, list):
        parts = [format_value(item) for item in value]
        return "; ".join(part for part in parts if part)
    return str(value)


def is_excluded(subject):
    text = (subject or "").upper()
    if any(marker in text for marker in TARGET_MARKERS):
        return False
    return any(marker in text for marker in EXCLUDED_MARKERS)


def scope_filters():
    filters = [f'organizationUid:"{ORGANIZATION_UID}"']
    if UNIT_UID:
        filters.append(f'unitUid:"{UNIT_UID}"')
    return filters


def collect_items(fetcher):
    records = {}
    matched = {}
    errors = []

    for term in SEARCH_TERMS:
        page = 0
        while True:
            params = {
                "q": term,
                "size": PAGE_SIZE,
                "page": page,
                "sort": "recent",
                "advanced": "true",
            }
            if term != '"ΑΚΙΝΗΤΑ ΘΡΙΑΣ"':
                params["fq"] = scope_filters()
            url = f"{SEARCH_URL}?{urllib.parse.urlencode(params, doseq=True)}"
            try:
                data = fetcher.json(url)
            except Exception as exc:  # noqa: BLE001
                msg = f"Error fetching '{term}' page {page}: {exc}"
                print(msg, file=sys.stderr)
                errors.append(msg)
                break

            decisions = data.get("decisions") or []
            highlighting = data.get("highlighting") or {}
            info = data.get("info") or {}
            total = info.get("total") or 0

            for entry in decisions:
                ada = entry.get("ada")
                if not ada:
                    continue
                if is_excluded(entry.get("subject")):
                    continue
                matched.setdefault(ada, set()).add(TERM_LABELS.get(term, term))
                if ada in records:
                    continue
                records[ada] = {
                    "decision": entry,
                    "snippet": clean_snippet(highlighting.get(ada)),
                }

            if not decisions or len(decisions) < PAGE_SIZE:
                break
            page += 1
            if page * PAGE_SIZE >= total:
                break

    return records, matched, errors


def build_item(ada, record, labels, fetcher, errors):
    decision = record["decision"]
    view = {}
    detail = {}

    try:
        view = fetcher.json(VIEW_URL.format(ada=urllib.parse.quote(ada)), attempts=2)
    except Exception as exc:  # noqa: BLE001
        msg = f"Error fetching view for {ada}: {exc}"
        print(msg, file=sys.stderr)
        errors.append(msg)
    try:
        detail = fetcher.json(DETAIL_URL.format(ada=urllib.parse.quote(ada)), attempts=2)
    except Exception as exc:  # noqa: BLE001
        msg = f"Error fetching detail for {ada}: {exc}"
        print(msg, file=sys.stderr)
        errors.append(msg)

    meta = {}
    for entry in view.get("meta") or []:
        if isinstance(entry, dict):
            meta.update(entry)

    snippet = record["snippet"]
    for extra in (detail.get("subject"), meta.get("Θέμα"), decision.get("subject")):
        if not snippet and extra:
            snippet = " ".join(str(extra).split())
            break

    subject = decision.get("subject") or meta.get("Θέμα") or ""

    unit_ids = decision.get("unitIds") or detail.get("unitIds") or []
    unit_labels = list(meta.get("Οργανωτικές Μονάδες") or [])
    for uid in unit_ids:
        if isinstance(uid, str):
            label = fetcher.unit_label(uid)
            if label and label not in unit_labels:
                unit_labels.append(label)

    publish_utc = None
    if isinstance(detail.get("publishTimestamp"), (int, float)):
        publish_utc = datetime.fromtimestamp(
            detail["publishTimestamp"] / 1000, tz=timezone.utc
        )
    if publish_utc is None:
        publish_local = parse_local(
            decision.get("publishTimestamp") or view.get("publishTimestamp")
        )
        if publish_local:
            publish_utc = athens_to_utc(publish_local)
    if publish_utc is None:
        issued_local = parse_local(decision.get("issueDate") or meta.get("Ημερομηνία έκδοσης"))
        if issued_local:
            publish_utc = athens_to_utc(issued_local)

    decision_type = decision.get("decisionType") or {}
    thematic = []
    for category in decision.get("thematicCategories") or []:
        if isinstance(category, dict):
            label = category.get("label") or ""
            uid = category.get("uid") or ""
            if label and uid:
                thematic.append(f"{label} ({uid})")
            elif label:
                thematic.append(label)
    meta_thematic = meta.get("Θεματικές κατηγορίες") or []
    if not thematic:
        thematic = [str(item) for item in meta_thematic if item]

    org = decision.get("organization") or {}
    cooperating = decision.get("cooperatingOrganizations") or meta.get("Συναρμόδιοι Φορείς") or []

    return {
        "ada": ada,
        "subject": subject,
        "snippet": snippet,
        "protocol": decision.get("protocolNumber") or meta.get("Αρ. πρωτοκόλλου") or "",
        "decision_type": decision_type.get("label") or meta.get("Είδος") or "",
        "decision_type_uid": decision_type.get("uid") or detail.get("decisionTypeId") or "",
        "thematic": thematic,
        "issue_date": str(decision.get("issueDate") or meta.get("Ημερομηνία έκδοσης") or "").split(" ")[0],
        "publish_local": str(decision.get("publishTimestamp") or view.get("publishTimestamp") or ""),
        "submit_local": str(
            decision.get("submissionTimestamp") or view.get("submissionTimestamp") or ""
        ),
        "publish_utc": publish_utc,
        "status": decision.get("status") or view.get("status") or detail.get("status") or "",
        "document_type": decision.get("documentType") or view.get("documentType") or "",
        "non_revocable": decision.get("nonRevokable"),
        "diavgeia_version": view.get("diavgeiaVersion") or "",
        "adam": view.get("adam") or "",
        "khmdhs": view.get("isKHMDHS") or "",
        "version_comment": decision.get("versionComment") or "",
        "org_label": org.get("label") or meta.get("Φορέας") or ORGANIZATION_LABEL,
        "org_uid": org.get("uid") or ORGANIZATION_UID,
        "org_latin": org.get("latinName") or "",
        "cooperating": format_value(cooperating),
        "unit_ids": [str(uid) for uid in unit_ids],
        "unit_labels": unit_labels,
        "signers": meta.get("Υπογράφοντες") or [],
        "fek": format_value(meta.get("Στοιχεία ΦΕΚ (Αρ., Τεύχος, Έτος)")),
        "see_also": format_value(meta.get("Δείτε επίσης και ..")),
        "extra_meta": {
            key: value
            for key, value in meta.items()
            if key not in KNOWN_META_KEYS and format_value(value)
        },
        "attachments": view.get("attachments") or detail.get("attachments") or [],
        "references": view.get("references") or [],
        "back_references": view.get("backReferences") or [],
        "related_decisions": (
            (detail.get("extraFieldValues") or {}).get("relatedDecisions") or []
        ),
        "document_checksum": detail.get("documentChecksum") or "",
        "warnings": format_value(detail.get("warnings")),
        "private_data": detail.get("privateData"),
        "corrected_version": detail.get("correctedVersionId") or "",
        "labels": sorted(labels),
        "document_url": decision.get("documentUrl") or DOC_URL.format(ada=urllib.parse.quote(ada)),
    }


def attachment_lines(attachments):
    lines = []
    for attachment in attachments:
        if not isinstance(attachment, dict):
            lines.append(str(attachment))
            continue
        name = (
            attachment.get("attachmentName")
            or attachment.get("title")
            or attachment.get("description")
            or attachment.get("filename")
            or "Συνημμένο"
        )
        url = (
            attachment.get("attachmentUrl")
            or attachment.get("url")
            or attachment.get("documentUrl")
        )
        if url:
            lines.append(f"{name}: {url}")
        else:
            rendered = format_value(attachment)
            if rendered:
                lines.append(rendered)
    return lines


def build_description(item):
    lines = []

    def add(label, value):
        if value is None or value == "" or value == []:
            return
        rendered = format_value(value) if not isinstance(value, str) else value.strip()
        if not rendered:
            return
        lines.append(f"<b>{esc(label)}:</b> {esc(rendered)}")

    add("Θέμα", item["subject"])
    add("Τύπος πράξης", item["decision_type"])
    add("Κωδικός τύπου", item["decision_type_uid"])
    add("Θεματικές κατηγορίες", item["thematic"])

    add("Αρ. πρωτοκόλλου", item["protocol"])
    add("ΑΔΑ", item["ada"])
    add("Ημερομηνία έκδοσης", item["issue_date"])
    add("Ημερομηνία δημοσίευσης", item["publish_local"])
    add("Ημερομηνία υποβολής", item["submit_local"])
    add("Κατάσταση", item["status"])
    add("Είδος εγγράφου", item["document_type"])
    if isinstance(item["non_revocable"], bool):
        add("Μη ανακλητή", "Ναι" if item["non_revocable"] else "Όχι")
    if isinstance(item["private_data"], bool):
        add("Ιδιωτικά δεδομένα", "Ναι" if item["private_data"] else "Όχι")
    add("Έκδοση Διαύγειας", item["diavgeia_version"])
    add("ΑΔΑΜ", item["adam"])
    add("isKHMDHS", item["khmdhs"])
    add("Σχόλιο έκδοσης", item["version_comment"])
    add("Διορθωμένη έκδοση", item["corrected_version"])

    org_text = item["org_label"]
    if item["org_uid"]:
        org_text = f"{org_text} ({item['org_uid']})"
    if item["org_latin"]:
        org_text = f"{org_text} [{item['org_latin']}]"
    add("Φορέας", org_text)
    add("Συναρμόδιοι φορείς", item["cooperating"])
    add("Οργανωτικές μονάδες", item["unit_labels"])
    if item["unit_ids"]:
        add("Κωδικοί μονάδων", item["unit_ids"])
    add("Υπογράφοντες", item["signers"])
    add("Στοιχεία ΦΕΚ", item["fek"])
    add("Δείτε επίσης", item["see_also"])

    for key, value in item["extra_meta"].items():
        add(key, value)

    for label, key in (
        ("Σχετιζόμενες πράξεις", "related_decisions"),
        ("Αναφορές", "references"),
        ("Παραπομπές προς αυτή", "back_references"),
    ):
        entries = item[key]
        if not entries:
            continue
        rendered = []
        for entry in entries:
            if isinstance(entry, str):
                rendered.append(entry)
            elif isinstance(entry, dict):
                rendered.append(format_value(entry))
        rendered = [entry for entry in rendered if entry]
        if rendered:
            add(label, rendered)

    attachments = attachment_lines(item["attachments"])
    if attachments:
        add("Συνημμένα", attachments)

    add("Ψηφιακό αποτύπωμα", item["document_checksum"])
    add("Προειδοποιήσεις", item["warnings"])
    add("Απόσπασμα κειμένου", item["snippet"])

    ada = item["ada"]
    if item["document_url"]:
        lines.append(
            f'<a href="{html.escape(item["document_url"], quote=True)}">'
            "Έγγραφο στη Διαύγεια (PDF)</a>"
        )
    lines.append(
        f'<a href="{html.escape(VIEW_PAGE_URL.format(ada=urllib.parse.quote(ada)), quote=True)}">'
        "Σελίδα απόφασης στη Διαύγεια</a>"
    )
    lines.append(
        f'<a href="{html.escape(API_URL.format(ada=urllib.parse.quote(ada)), quote=True)}">'
        "Μηχαναγνώσιμα δεδομένα (JSON)</a>"
    )

    return "<br>".join(lines)


def short(text, limit=90):
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def build_feed(items, last_build):
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = FEED_TITLE
    ET.SubElement(channel, "link").text = FEED_LINK
    ET.SubElement(channel, "description").text = FEED_DESCRIPTION
    ET.SubElement(channel, "language").text = "el"
    ET.SubElement(channel, "lastBuildDate").text = last_build
    ET.SubElement(channel, "ttl").text = str(TTL_MINUTES)

    for item in items:
        rss_item = ET.SubElement(channel, "item")

        prefix = ""
        if item["labels"]:
            prefix = "[" + ", ".join(item["labels"]) + "] "
        title = (
            f"{prefix}{item['decision_type'] or 'Απόφαση'} - "
            f"Protocol: {item['protocol'] or 'N/A'} (ADA: {item['ada']})"
        )
        if item["subject"]:
            title = f"{title} - {short(item['subject'])}"
        ET.SubElement(rss_item, "title").text = title
        ET.SubElement(rss_item, "link").text = item["document_url"] or FEED_LINK
        ET.SubElement(rss_item, "guid", isPermaLink="false").text = item["ada"]
        ET.SubElement(rss_item, "description").text = build_description(item)

        if item["decision_type"]:
            ET.SubElement(rss_item, "category").text = item["decision_type"]
        for category in item["thematic"]:
            ET.SubElement(rss_item, "category").text = category

        if item["publish_utc"]:
            ET.SubElement(rss_item, "pubDate").text = format_datetime(item["publish_utc"])

    return rss


def serialize(rss):
    ET.indent(rss, space="  ")
    body = ET.tostring(rss, encoding="unicode")
    return ("<?xml version='1.0' encoding='utf-8'?>\n" + body + "\n").encode("utf-8")


def strip_build_date(text):
    start = text.find("<lastBuildDate>")
    end = text.find("</lastBuildDate>")
    if start == -1 or end == -1:
        return text
    return text[:start] + text[end + len("</lastBuildDate>") :]


def read_build_date(text):
    start = text.find("<lastBuildDate>")
    end = text.find("</lastBuildDate>")
    if start == -1 or end == -1:
        return None
    return text[start + len("<lastBuildDate>") : end]


def existing_item_count(path):
    if not path.exists():
        return 0
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return 0
    return len(root.findall("channel/item"))


def main():
    output_path = Path(__file__).resolve().parent / "diavgeia_feed.xml"
    previous_count = existing_item_count(output_path)

    fetcher = Fetcher()
    records, matched, errors = collect_items(fetcher)

    if not records:
        print(
            "No decisions collected; refusing to overwrite existing feed.",
            file=sys.stderr,
        )
        return 1
    if errors and len(records) < previous_count:
        print(
            f"Fetch errors and decision count dropped ({previous_count} -> "
            f"{len(records)}); refusing to overwrite existing feed.",
            file=sys.stderr,
        )
        return 1

    items = []
    for ada, record in records.items():
        items.append(
            build_item(ada, record, matched.get(ada, set()), fetcher, errors)
        )

    items.sort(
        key=lambda item: (
            item["publish_utc"] or datetime.min.replace(tzinfo=timezone.utc),
            item["ada"],
        ),
        reverse=True,
    )

    rss = build_feed(items, format_datetime(datetime.now(timezone.utc)))
    payload = serialize(rss)

    if output_path.exists():
        previous_text = output_path.read_text(encoding="utf-8")
        if strip_build_date(previous_text) == strip_build_date(payload.decode("utf-8")):
            previous_build = read_build_date(previous_text)
            if previous_build:
                payload = serialize(build_feed(items, previous_build))
            print(f"RSS feed unchanged at {output_path} ({len(items)} items)")
            if errors:
                print(f"Completed with {len(errors)} fetch error(s).", file=sys.stderr)
            return 0

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(payload)
    print(f"RSS feed generated at {output_path} ({len(items)} items)")
    if errors:
        print(f"Completed with {len(errors)} fetch error(s).", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
