import html
import json
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path

BASE_URL = "https://api.eprm.ypen.gr/v1/license-decisions"
TERMS = ["ΜΕΤΡΟ ΑΕΒΕ", "Ten Brinke", "ΑΚΙΝΗΤΑ ΘΡΙΑΣ"]
EXCLUDED_CARRIERS = {
    "ΕΛΛΗΝΙΚΟ ΜΕΤΡΟ Α.Ε.",
    "ΑΤΤΙΚΟ ΜΕΤΡΟ Α.Ε.",
    "ΘΡΙΑΣΙΟ ΕΜΠΟΡΕΥΜΑΤΙΚΟ ΚΕΝΤΡΟ Α.Ε.",
    "ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΕΛΕΥΣΙΝΑΣ ΘΡΙΑΣΙΟ",
}
PAGE_SIZE = 50
FEED_TITLE = "ΕΠΡΜ ΥΠΕΝ - Custom License Feed (ΜΕΤΡΟ ΑΕΒΕ, Ten Brinke, ΑΚΙΝΗΤΑ ΘΡΙΑΣ)"
FEED_LINK = "https://eprm.ypen.gr"
# Keep in sync with the workflow cron: '17 */3 * * *' -> every 180 minutes
TTL_MINUTES = 180

# Human readable decision types (values validated against /v1/license-decision-types)
DECISION_TYPES = {
    "aepo_creation": "Έκδοση ΑΕΠΟ",
    "aepo_essential_modification": "Ουσιώδης τροποποίηση ΑΕΠΟ",
    "aepo_nonessential_modification": "Μη ουσιώδης τροποποίηση ΑΕΠΟ",
    "aepo_renewal": "Ανανέωση ΑΕΠΟ",
    "aepo_essential_modification_and_renewal": "Ουσιώδης τροποποίηση & ανανέωση ΑΕΠΟ",
    "aepo_nonessential_modification_and_renewal": "Μη ουσιώδης τροποποίηση & ανανέωση ΑΕΠΟ",
    "aepo_terms_review_and_revision": "Αναθεώρηση & επανεξέταση όρων ΑΕΠΟ",
    "pppa_creation": "Έκδοση ΠΠΠΑ",
}

OUTCOMES = {
    "positive": "Θετική",
    "negative": "Αρνητική",
}

SOURCES = {
    "hpm": "Ηλεκτρονικό Περιβαλλοντικό Μητρώο (hpm)",
    "wp": "Εισαγωγή από παλαιότερο σύστημα (wp)",
}

RANKING_FACTORS = {
    "low": "Χαμηλός",
    "medium": "Μεσαίος",
    "high": "Υψηλός",
}

# Boolean / scalar project attributes worth showing in every item
BOOL_FLAGS = [
    ("Natura 2000", "project_natura2000"),
    ("EMAS", "project_emas"),
    ("EPRTR", "project_eprtr_compliance"),
    ("IED", "project_ied_compliance"),
    ("Seveso", "project_seveso_compliance"),
    ("ISO 14001", "project_iso_14001"),
    ("ΚΥΑ 36060/1155/Ε103/2013 κεφ.2", "project_kya_36060_1155_e103_2013_ch2"),
    ("ΚΥΑ 36060/1155/Ε103/2013 κεφ.3", "project_kya_36060_1155_e103_2013_ch3"),
    ("ΚΥΑ 36060/1155/Ε103/2013 κεφ.4", "project_kya_36060_1155_e103_2013_ch4"),
    ("ΚΥΑ 36060/1155/Ε103/2013 κεφ.5", "project_kya_36060_1155_e103_2013_ch5"),
    ("ΚΥΑ 6164/2018", "project_kya_6164_2018"),
    ("Παραγωγή ηλεκτρικής ενέργειας", "project_ew_production"),
    ("EWF", "project_ewf"),
    ("Ιστορικό συμμόρφωσης", "project_env_compliance_history"),
]

TEXT_FLAGS = [
    ("Seveso Tier", "project_seveso_tier"),
    ("Ποσότητα ηλεκτρικής ενέργειας", "project_ew_quantity"),
    ("Κωδικός ηλεκτρικής ενέργειας", "project_ew_code"),
    ("Κατηγορία ηλεκτρικής ενέργειας", "project_ew_category"),
    ("EWF αριθμός", "project_ewf_number"),
    ("EWF κατηγορία", "project_ewf_category"),
    ("EWF επιθεωρήσεις", "project_ewf_inspections"),
    ("Παράγοντας κατάταξης", "project_ranking_factor"),
    ("Κατηγορία περιβαλλοντικού κινδύνου", "project_env_risk_category"),
    ("Έτη μεταξύ ελέγχων", "project_years_between_checks"),
    ("Αρ. μητρώου επιθεώρησης", "project_inspection_registry_number"),
]


def fetch_json(url, attempts=3, backoff=5):
    last_error = None
    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < attempts:
                time.sleep(backoff * attempt)
    raise last_error


def parse_dt(value):
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def esc(value):
    return html.escape(str(value), quote=False)


def build_description(item):
    lines = []

    def add(label, value):
        if value is None or value == "" or value == []:
            return
        lines.append(f"<b>{esc(label)}:</b> {esc(value)}")

    type_raw = item.get("type")
    add("Τύπος απόφασης", DECISION_TYPES.get(type_raw, type_raw))
    add("Έκβαση", OUTCOMES.get(item.get("outcome"), item.get("outcome")))
    add("Διάρκεια (έτη)", item.get("duration"))

    add("Φορέας έργου", item.get("project_carrier_name"))
    add("ΑΦΜ φορέα", item.get("project_carrier_afm"))

    add("Έργο", item.get("project_name"))
    add("Κατηγορία έργου", item.get("project_category"))
    add("Κωδικός ΠΕΤ", item.get("project_pet"))
    add("Θέση / Διεύθυνση", item.get("project_address"))
    add("Περιγραφή αίτησης", item.get("application_name"))
    add("Πρωτόκολλο αίτησης", item.get("application_protocol"))

    # Project types (grouped)
    ptypes = []
    for pt in item.get("project_project_types") or []:
        group = (pt.get("project_group") or {}).get("name")
        name = pt.get("name")
        if group and name:
            ptypes.append(f"{group} / {name}")
        elif name or group:
            ptypes.append(name or group)
    if ptypes:
        add("Είδη έργου", "; ".join(dict.fromkeys(ptypes)))

    # Coordinates + map link
    locs = [loc for loc in (item.get("project_location") or []) if loc]
    if locs:
        coords = ", ".join(f"{loc.get('lat')}, {loc.get('lon')}" for loc in locs)
        add("Συντεταγμένες", coords)
        first = locs[0]
        if first.get("lat") is not None and first.get("lon") is not None:
            maps_url = (
                "https://www.google.com/maps?q="
                f"{first.get('lat')},{first.get('lon')}"
            )
            lines.append(
                f'<a href="{html.escape(maps_url, quote=True)}">Προβολή στον χάρτη</a>'
            )
    add("KML", item.get("project_location_kml"))

    # Administrative location chain
    mun_names = []
    for mu in item.get("project_municipal_units") or []:
        municipality = mu.get("municipality") or {}
        unit_name = mu.get("lowercase_name") or mu.get("uppercase_name")
        mun_name = municipality.get("lowercase_name") or municipality.get("uppercase_name")
        regional_unit = municipality.get("regional_unit") or {}
        ru = regional_unit.get("lowercase_name") or regional_unit.get("uppercase_name")
        region = (regional_unit.get("region") or {})
        reg = region.get("lowercase_name") or region.get("uppercase_name")
        parts = [p for p in (unit_name, mun_name, ru, reg) if p]
        if parts:
            mun_names.append(" / ".join(parts))
    if mun_names:
        add("Διοικητική τοποθεσία", "; ".join(dict.fromkeys(mun_names)))

    # Licensing authority
    authority = item.get("license_authority") or {}
    if authority:
        auth_parts = []
        if authority.get("name"):
            auth_parts.append(authority["name"])
        directorate = authority.get("directorate") or {}
        if directorate.get("name"):
            auth_parts.append(directorate["name"])
        service = directorate.get("service") or {}
        if service.get("name"):
            auth_parts.append(service["name"])
        if auth_parts:
            add("Αδειοδοτούσα Αρχή", " | ".join(auth_parts))
    add("Εναλλακτική Υπηρεσία", item.get("alt_license_service"))
    add("Υπηρεσία email", item.get("staff_email"))

    # Boolean flags: show every boolean the API returned
    true_flags = []
    false_flags = []
    for label, key in BOOL_FLAGS:
        value = item.get(key)
        if not isinstance(value, bool):
            continue
        (true_flags if value else false_flags).append(label)
    if true_flags:
        add("Περιβαλλοντικά χαρακτηριστικά (Ναι)", "; ".join(true_flags))
    if false_flags:
        add("Λοιπά χαρακτηριστικά (Όχι)", "; ".join(false_flags))

    # Scalar flags
    for label, key in TEXT_FLAGS:
        value = item.get(key)
        if key == "project_ranking_factor" and isinstance(value, str):
            value = RANKING_FACTORS.get(value, value)
        add(label, value)

    # Decision document identifiers
    add("Πρωτόκολλο απόφασης", item.get("doc_protocol"))
    add("ΑΔΑ", item.get("doc_ada"))
    add("Ημερομηνία έκδοσης", item.get("issued_at"))
    add("Ημερομηνία δημοσίευσης", item.get("published_at"))
    source = item.get("source")
    add("Πηγή", SOURCES.get(source, source))

    doc_url = item.get("diavgeia_doc_url")
    if doc_url:
        lines.append(
            f'<a href="{html.escape(doc_url, quote=True)}">Έγγραφο στη Διαύγεια (PDF)</a>'
        )
    ada = item.get("doc_ada")
    if ada:
        view_url = f"https://diavgeia.gov.gr/decision/view/{urllib.parse.quote(ada)}"
        lines.append(
            f'<a href="{html.escape(view_url, quote=True)}">Σελίδα απόφασης στη Διαύγεια</a>'
        )

    return "<br>".join(lines) if lines else ""


def short(text, limit=90):
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def collect_items():
    items = []
    seen_ids = set()
    errors = []
    for term in TERMS:
        page = 1
        while True:
            params = {
                "page[number]": page,
                "page[size]": PAGE_SIZE,
                "filter[project_carrier_name]": term,
            }
            url = f"{BASE_URL}?{urllib.parse.urlencode(params)}"
            try:
                data = fetch_json(url)
            except Exception as exc:  # noqa: BLE001
                msg = f"Error fetching '{term}' page {page}: {exc}"
                print(msg, file=sys.stderr)
                errors.append(msg)
                break
            rows = data.get("data", [])
            if not rows:
                break
            for item in rows:
                carrier = item.get("project_carrier_name") or ""
                if any(ex.lower() in carrier.lower() for ex in EXCLUDED_CARRIERS):
                    continue
                key = item.get("id")
                if key in seen_ids:
                    continue
                seen_ids.add(key)
                items.append(item)
            meta = data.get("meta") or {}
            last_page = meta.get("last_page") or page
            if page >= last_page or len(rows) < PAGE_SIZE:
                break
            page += 1
    return items, errors


def build_feed(items, last_build):
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = FEED_TITLE
    ET.SubElement(channel, "link").text = FEED_LINK
    ET.SubElement(
        channel, "description"
    ).text = "Automated RSS feed for filtered EPRM (YPEN) license decisions"
    ET.SubElement(channel, "language").text = "el"
    ET.SubElement(channel, "lastBuildDate").text = last_build
    ET.SubElement(channel, "ttl").text = str(TTL_MINUTES)

    for item in items:
        carrier = item.get("project_carrier_name") or "N/A"
        protocol = item.get("doc_protocol") or "N/A"
        ada = item.get("doc_ada") or "N/A"
        type_label = DECISION_TYPES.get(item.get("type"), item.get("type") or "N/A")
        project = item.get("project_name") or item.get("application_name") or ""
        url = item.get("diavgeia_doc_url") or FEED_LINK

        rss_item = ET.SubElement(channel, "item")
        title = f"[{carrier}] {type_label} - Protocol: {protocol} (ADA: {ada})"
        if project:
            title = f"{title} - {short(project)}"
        ET.SubElement(rss_item, "title").text = title
        ET.SubElement(rss_item, "link").text = url
        ET.SubElement(rss_item, "guid", isPermaLink="false").text = str(
            item.get("id")
        )
        ET.SubElement(rss_item, "description").text = build_description(item)

        category = item.get("project_category")
        if category:
            ET.SubElement(rss_item, "category").text = str(category)

        issued = parse_dt(item.get("issued_at")) or parse_dt(
            item.get("published_at")
        )
        if issued:
            ET.SubElement(rss_item, "pubDate").text = format_datetime(issued)

    return rss


def serialize(rss):
    ET.indent(rss, space="  ")
    body = ET.tostring(rss, encoding="unicode")
    return (
        "<?xml version='1.0' encoding='utf-8'?>\n" + body + "\n"
    ).encode("utf-8")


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
    output_path = Path(__file__).resolve().parent / "feed.xml"
    previous_count = existing_item_count(output_path)

    items, errors = collect_items()
    if not items:
        print(
            "No items collected; refusing to overwrite existing feed.",
            file=sys.stderr,
        )
        return 1
    if errors and len(items) < previous_count:
        print(
            f"Fetch errors and item count dropped ({previous_count} -> {len(items)}); "
            "refusing to overwrite existing feed.",
            file=sys.stderr,
        )
        return 1

    items.sort(
        key=lambda it: (it.get("issued_at") or it.get("published_at") or ""),
        reverse=True,
    )

    rss = build_feed(items, format_datetime(datetime.now(timezone.utc)))
    payload = serialize(rss)

    if output_path.exists():
        previous_text = output_path.read_text(encoding="utf-8")
        if strip_build_date(previous_text) == strip_build_date(
            payload.decode("utf-8")
        ):
            previous_build = read_build_date(previous_text)
            if previous_build:
                payload = serialize(build_feed(items, previous_build))
            print(
                f"RSS feed unchanged at {output_path} ({len(items)} items)"
            )
            if errors:
                print(
                    f"Completed with {len(errors)} fetch error(s).", file=sys.stderr
                )
            return 0

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(payload)
    print(f"RSS feed generated at {output_path} ({len(items)} items)")
    if errors:
        print(f"Completed with {len(errors)} fetch error(s).", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
