# send_payload_debug.py
import os, sys, json, base64, time
import requests
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

HOST = os.getenv("EMAG_API_HOST", "https://marketplace-api.emag.ro").rstrip("/")
USER = os.getenv("EMAG_API_USER")
KEY  = os.getenv("EMAG_API_KEY")

def die(msg, code=1):
    print(msg); sys.exit(code)

if not USER or not KEY:
    die("Lipseste EMAG_API_USER sau EMAG_API_KEY in env/.env")

if len(sys.argv) < 2:
    die("Foloseste: python send_payload_debug.py payload.json")

# citeste payload
try:
    raw_payload = json.load(open(sys.argv[1], "r", encoding="utf-8"))
except Exception as e:
    die(f"Eroare JSON: {e}")

# acceptă fie listă directă, fie obiect cu cheia legacy "products"
if isinstance(raw_payload, dict) and "products" in raw_payload:
    products = raw_payload["products"]
elif isinstance(raw_payload, list):
    products = raw_payload
else:
    die("payload invalid: astept lista de oferte sau obiect cu cheia 'products'")

if not products:
    die("payload invalid: lista de oferte este goala")

first = products[0]
if not isinstance(first, dict) or "id" not in first:
    die("payload invalid: lipsesc detalii valide pentru primul element (ex: 'id')")

tok = base64.b64encode(f"{USER}:{KEY}".encode("ascii")).decode("ascii")
hdr = {"Authorization": f"Basic {tok}", "Accept": "application/json", "Content-Type": "application/json"}
url = f"{HOST}/api-3/product_offer/save"

print(f"[info] host={HOST}")
print(f"[info] user={USER}")
print(f"[info] first_product_id={first.get('id')}")

# test credidentiale cu vat/read (raspuns mic si rapid)
try:
    t = requests.post(f"{HOST}/api-3/vat/read", headers=hdr, json={}, timeout=30)
    print(f"[auth] vat/read HTTP {t.status_code}")
    if t.status_code == 401 or t.status_code == 403:
        die(f"[auth] acces respins: {t.text}", 2)
except requests.exceptions.SSLError as e:
    die(f"[net] SSL error: {e}", 3)
except requests.exceptions.RequestException as e:
    die(f"[net] request error: {e}", 3)

# trimite payload cu retry pe 429
for i in range(6):
    r = requests.post(url, headers=hdr, json=products, timeout=60)
    if r.status_code != 429:
        break
    wait = 5*(2**i)
    print(f"[retry] 429, astept {wait}s...")
    time.sleep(wait)

print(f"[save] HTTP {r.status_code}")
ct = r.headers.get("Content-Type","")
txt = r.text

try:
    resp = r.json()
except ValueError:
    try:
        resp = json.loads(txt)
    except ValueError:
        resp = None

if resp is None:
    print("[save] non-JSON response:")
    print(txt)
    die("[save] esec parse JSON", 5)

print(json.dumps(resp, ensure_ascii=True, indent=2))
if isinstance(resp, dict) and resp.get("isError"):
    die("[save] isError=true -> eroare de business (ex: 'id key is mandatory')", 4)
