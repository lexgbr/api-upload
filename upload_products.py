# upload_products.py
import os, re, csv, json, time, base64, argparse, requests, io
from collections import defaultdict

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass


def env_int(name, default):
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default


DEFAULT_HANDLING_TIME = env_int("EMAG_DEFAULT_HANDLING_TIME", 10)
DEFAULT_SUPPLIER_LEAD_TIME = env_int("EMAG_DEFAULT_SUPPLIER_LEAD_TIME", 14)

def basic_header(user, key):
    tok = base64.b64encode(f"{user}:{key}".encode("ascii")).decode("ascii")
    return {"Authorization": f"Basic {tok}", "Accept": "application/json", "Content-Type": "application/json"}

def post_with_retry(url, headers, body, attempts=6, timeout=60):
    for i in range(attempts):
        r = requests.post(url, headers=headers, json=body, timeout=timeout)
        if r.status_code != 429:
            return r
        time.sleep(5 * (2 ** i))
    return r

IMG_RE   = re.compile(r"^images\[(\d+)\]\.(display_type|url)$")
STOCK_RE = re.compile(r"^stock\[(\d+)\]\.(warehouse_id|value)$")
EAN_RE   = re.compile(r"^ean\[(\d+)\]$")

def to_int(v):
    if v is None or str(v).strip() == "": return None
    try: return int(float(str(v).replace(",", ".")))
    except: return None

def to_float(v):
    if v is None or str(v).strip() == "": return None
    try: return float(str(v).replace(",", "."))
    except: return None

def row_to_product(row):
    p = {}
    direct = (
        "id",
        "category_id",
        "name",
        "part_number",
        "description",
        "brand",
        "vat_id",
        "status",
        "sale_price",
        "min_sale_price",
        "max_sale_price",
        "part_number_key",
        "warranty",
        "url",
        "handling_time",
        "supplier_lead_time",
    )
    for k in direct:
        if k in row and row[k] != "": p[k] = row[k]

    for k in ("id","category_id","status","vat_id","warranty","handling_time","supplier_lead_time"):
        if k in p: p[k] = to_int(p[k])
    for k in ("sale_price","min_sale_price","max_sale_price"):
        if k in p: p[k] = to_float(p[k])

    if "part_number" in p and isinstance(p["part_number"], str):
        p["part_number"] = p["part_number"].replace(" ", "").replace(",", "").replace(";", "")

    # ean[]
    eans = []
    for col,val in row.items():
        m = EAN_RE.match(col or "")
        if m and str(val).strip(): eans.append(str(val).strip())
    if eans: p["ean"] = eans

    # images[]
    imgs = defaultdict(dict)
    for col,val in row.items():
        m = IMG_RE.match(col or "")
        if m and str(val).strip():
            idx, fld = int(m.group(1)), m.group(2)
            imgs[idx][fld] = to_int(val) if fld=="display_type" else str(val).strip()
    if imgs:
        img_list = []
        for i in sorted(imgs):
            url = imgs[i].get("url")
            if not url: continue
            x = imgs[i].get("display_type")
            disp = x if isinstance(x,int) and x in (0,1,2) else (1 if i==1 else 2)
            img_list.append({"display_type":disp,"url":url})
        if img_list: p["images"] = img_list

    # stock[]
    stocks = defaultdict(dict)
    for col,val in row.items():
        m = STOCK_RE.match(col or "")
        if m and str(val).strip()!="":
            idx, fld = int(m.group(1)), m.group(2)
            stocks[idx][fld] = to_int(val)
    if stocks:
        p["stock"] = [{"warehouse_id":stocks[i].get("warehouse_id"),"value":stocks[i].get("value")}
                      for i in sorted(stocks) if stocks[i].get("warehouse_id") and stocks[i].get("value") is not None]

    if p.get("handling_time") is None:
        p["handling_time"] = DEFAULT_HANDLING_TIME
    if p.get("supplier_lead_time") is None:
        p["supplier_lead_time"] = DEFAULT_SUPPLIER_LEAD_TIME
    return p

def validate_minimum(p):
    req = ["id","category_id","name","brand","part_number","description","vat_id","status",
           "sale_price","min_sale_price","max_sale_price","handling_time"]
    ok = all(p.get(k) not in (None,"") for k in req) and bool(p.get("ean"))
    has_img_main = any(((img.get("display_type") or 2)==1) for img in p.get("images",[]))
    has_stock = bool(p.get("stock"))
    if not (1 <= int(p["id"]) <= 16777215): return False
    if not (1 <= int(p["category_id"]) <= 65535): return False
    try:
        sp=float(p["sale_price"]); mn=float(p["min_sale_price"]); mx=float(p["max_sale_price"])
        if not (sp>0 and mn>0 and mx>0 and mn<=sp<=mx): return False
    except Exception:
        return False
    return ok and has_img_main and has_stock

def clean_key(k): 
    return k.lstrip("\ufeff").strip() if isinstance(k,str) else k

def flatten_results(payload):
    res = payload.get("results") or payload.get("data") or []
    if isinstance(res, dict):
        for k in ("items","products","offers","result","list"):
            if k in res:
                res = res[k]
                break
        else:
            if all(isinstance(v, dict) for v in res.values()):
                merged = []
                for key, value in res.items():
                    if isinstance(value, dict):
                        merged.append({**value, "__key": key})
                    else:
                        merged.append({"__key": key, "value": value})
                return merged
            return [res]
    flat = []
    if isinstance(res, list):
        for el in res:
            if isinstance(el, list):
                flat += [sub for sub in el if isinstance(sub, dict)]
            elif isinstance(el, dict):
                flat.append(el)
    elif isinstance(res, dict):
        flat.append(res)
    return flat

def main():
    ap = argparse.ArgumentParser(description="Upload product_offer/save produs-cu-produs. Map id_key -> id.")
    ap.add_argument("--csv", required=True)
    ap.add_argument("--host", default=os.getenv("EMAG_API_HOST","https://marketplace-api.emag.ro"))
    ap.add_argument("--user", default=os.getenv("EMAG_API_USER"))
    ap.add_argument("--key",  default=os.getenv("EMAG_API_KEY"))
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default="responses_product_offer_save.jsonl")
    ap.add_argument("--report", default="results_product_offer_save.csv")
    args = ap.parse_args()

    if not args.user or not args.key:
        raise SystemExit("Setează EMAG_API_USER și EMAG_API_KEY în .env/env sau pasează --user/--key.")

    url = f"{args.host.rstrip('/')}/api-3/product_offer/save"
    headers = basic_header(args.user, args.key)

    # --- CSV read + filter ---
    raw  = open(args.csv,"rb").read()
    text = raw.decode("utf-8-sig","replace")
    reader = csv.DictReader(io.StringIO(text))
    raw_rows = list(reader)

    rows=[]
    for r in raw_rows:
        if not any((v or "").strip() for v in r.values()):  # skip empty lines
            continue
        nr = { clean_key(k):(v.strip() if isinstance(v,str) else v) for k,v in r.items() if k is not None }
        # map id_key -> id
        if ("id" not in nr or not nr.get("id")) and (nr.get("id_key") or "").strip():
            nr["id"] = nr["id_key"].strip()
        rows.append(nr)

    if args.verbose:
        print(f"[debug] rows_after_filter: {len(rows)}")

    need_header = not os.path.exists(args.report) or os.path.getsize(args.report)==0
    ok_cnt=0
    with open(args.out,"a",encoding="utf-8") as outf, open(args.report,"a",encoding="utf-8",newline="") as csvout:
        w = csv.writer(csvout)
        if need_header: w.writerow(["row","product_id","status","messages","http_status"])

        for idx,row in enumerate(rows, start=2):
            p = row_to_product(row)

            try:
                p["id"] = int(str(p.get("id")).strip())
            except Exception:
                msg = f"invalid id value from column 'id_key': {p.get('id')!r}"
                w.writerow([idx, p.get("id"), "ERR", msg, None])
                if args.verbose: print(f"[row {idx}] ERR - {msg}")
                continue

            if not validate_minimum(p):
                msg = "missing mandatory fields or main image or stock or price range"
                w.writerow([idx, p.get("id"), "ERR", msg, None])
                if args.verbose: print(f"[row {idx}] {p.get('id')}: ERR - {msg}")
                continue

            if args.dry_run:
                w.writerow([idx, p.get("id"), "DRYRUN", "", None])
                if args.verbose: print(f"[row {idx}] {p.get('id')}: DRYRUN")
                continue

            request_payload = [p]
            if args.verbose: print("[debug request]", json.dumps(request_payload, ensure_ascii=False))

            r = post_with_retry(url, headers, request_payload)
            http_status = r.status_code
            try:    resp_payload = r.json()
            except: resp_payload = {"http_status":http_status,"text":r.text}
            outf.write(json.dumps(resp_payload, ensure_ascii=False)+"\n")

            flat = flatten_results(resp_payload)
            if not flat:
                msgs = resp_payload.get("messages") or resp_payload.get("errors") or []
                if not isinstance(msgs,list): msgs=[str(msgs)]
                status = "ERR" if (resp_payload.get("isError") or http_status>=400) else "INFO"
                w.writerow([idx, p.get("id"), status, "; ".join([m for m in msgs if m]), http_status])
                if args.verbose: print(f"[row {idx}] {p.get('id')}: {status} - {'; '.join(msgs)} (HTTP {http_status})")
                continue

            item = flat[0]
            pid = item.get("id") or item.get("product_id") or item.get("offer_id") or item.get("__key") or p.get("id")
            is_err = bool(item.get("isError"))
            msgs = item.get("messages",[]); 
            if not isinstance(msgs,list): msgs=[str(msgs)]
            msg_join="; ".join(m for m in msgs if m)

            w.writerow([idx, pid, "ERR" if is_err else "OK", msg_join, http_status])
            if args.verbose: print(f"[row {idx}] {pid}: {'ERR' if is_err else 'OK'} - {msg_join} (HTTP {http_status})")
            if not is_err: ok_cnt += 1

    print(json.dumps({"uploaded_rows_ok": ok_cnt, "total_rows": len(rows)}, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
