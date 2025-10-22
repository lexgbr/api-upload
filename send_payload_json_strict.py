import os
import base64
import requests

from dotenv import load_dotenv

load_dotenv()

HOST = os.getenv("EMAG_API_HOST", "https://marketplace-api.emag.ro").rstrip("/")
USER = os.getenv("EMAG_API_USER")
KEY = os.getenv("EMAG_API_KEY")

if not USER or not KEY:
    raise SystemExit("Missing EMAG_API_USER or EMAG_API_KEY in environment/.env")

token = base64.b64encode(f"{USER}:{KEY}".encode("ascii")).decode("ascii")
HEADERS = {
    "Authorization": f"Basic {token}",
    "Accept": "application/json",
    "Content-Type": "application/json",
}

product = {
    "id": 108710,
    "id_key": "108710",
    "category_id": 3105,
    "name": "Test",
    "brand": "Zfish",
    "part_number": "ZF-AP-FR-F-FEEDER-MAX",
    "description": "Desc",
    "vat_id": 9,
    "status": 1,
    "sale_price": 313.42,
    "min_sale_price": 310.2858,
    "max_sale_price": 388.6408,
    "ean": ["5060382746755"],
    "images": [
        {
            "display_type": 1,
            "url": "https://cdn.zfish.eu/images/0/efc68ac7b7acd7bc/100/ap-lanseta-feeder-max-3m-75gr-mulineta-max-40-gratuit.jpg?hash=-2",
        }
    ],
    "stock": [
        {
            "warehouse_id": 1,
            "value": 50,
        }
    ],
}

payload = [product]
print(f"product_id={product['id']}")

response = requests.post(
    f"{HOST}/api-3/product_offer/save",
    headers=HEADERS,
    json=payload,
    timeout=60,
)

print(response.status_code)
try:
    print(response.json())
except ValueError:
    print(response.text)
