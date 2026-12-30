import urllib.parse
import urllib.request
import json
import xml.etree.ElementTree as ET
import os

base_url = "https://api.eprm.ypen.gr/v1/license-decisions"
terms = ["ΜΕΤΡΟ ΑΕΒΕ", "Ten Brinke"]
excluded = {"ΕΛΛΗΝΙΚΟ ΜΕΤΡΟ Α.Ε.", "ΑΤΤΙΚΟ ΜΕΤΡΟ Α.Ε.", "ΘΡΙΑΣΙΟ ΕΜΠΟΡΕΥΜΑΤΙΚΟ ΚΕΝΤΡΟ Α.Ε.", "ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΕΛΕΥΣΙΝΑΣ ΘΡΙΑΣΙΟ"}

items = []
for term in terms:
    params = {"page[number]": 1, "page[size]": 20, "filter[project_carrier_name]": term}
    url = f"{base_url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("data", []):
                carrier = item.get("project_carrier_name")
                if carrier not in excluded and item not in items:
                    items.append(item)
    except Exception as e:
        print(f"Error fetching {term}: {e}")

rss = ET.Element("rss", version="2.0")
channel = ET.SubElement(rss, "channel")

ET.SubElement(channel, "title").text = "ΕΠΡΜ ΥΠΕΝ - Custom License Feed"
ET.SubElement(channel, "link").text = "https://eprm.ypen.gr"
ET.SubElement(channel, "description").text = "Automated RSS feed for filtered Eprm Ypen license decisions"

for item in items:
    doc_id = item.get("id")
    carrier = item.get("project_carrier_name", "N/A")
    protocol = item.get("doc_protocol", "N/A")
    ada = item.get("doc_ada", "N/A")
    proj_name = item.get("project_name", "N/A")
    url = item.get("diavgeia_doc_url", "https://eprm.ypen.gr")

    rss_item = ET.SubElement(channel, "item")
    ET.SubElement(rss_item, "title").text = f"[{carrier}] Protocol: {protocol} (ADA: {ada})"
    ET.SubElement(rss_item, "link").text = url
    ET.SubElement(rss_item, "guid").text = str(doc_id)
    ET.SubElement(rss_item, "description").text = f"Project: {proj_name} | Carrier: {carrier} | Protocol: {protocol} | ADA: {ada}"

os.makedirs("eprm_tools", exist_ok=True)
tree = ET.ElementTree(rss)
tree.write("eprm_tools/feed.xml", encoding="utf-8", xml_declaration=True)
print("RSS feed generated at eprm_tools/feed.xml")
