from __future__ import annotations

import csv
import io
import json
import os
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import requests

from upload_products import (  # type: ignore
    basic_header,
    clean_key,
    DEFAULT_HANDLING_TIME,
    DEFAULT_SUPPLIER_LEAD_TIME,
    flatten_results,
    post_with_retry,
    row_to_product,
    validate_minimum,
)


class MissingCredentialsError(RuntimeError):
    """Raised when EMAG API credentials are missing."""


class ApiError(RuntimeError):
    """Raised when an upstream API returns an unexpected response."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


BASE_DIR = Path(__file__).resolve().parent.parent
RESPONSES_LOG = BASE_DIR / "responses_product_offer_save.jsonl"
REPORT_CSV = BASE_DIR / "results_product_offer_save.csv"
UI_JSON_LOG = BASE_DIR / "ui_actions.jsonl"

MAX_PRETTY_JSON = 8000


def _pretty_json(data: Any, *, max_chars: int = MAX_PRETTY_JSON) -> str:
    try:
        text = json.dumps(data, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        text = repr(data)
    if len(text) > max_chars:
        return text[: max_chars - 20] + "\n... (truncated)"
    return text


def get_env_status() -> Dict[str, Any]:
    """Return information about configured credentials."""
    host = os.getenv("EMAG_API_HOST", "https://marketplace-api.emag.ro")
    user = os.getenv("EMAG_API_USER")
    key = os.getenv("EMAG_API_KEY")
    return {
        "host": host,
        "has_user": bool(user),
        "has_key": bool(key),
    }


def process_json_payload(payload: Any) -> Dict[str, Any]:
    products = _extract_products(payload)
    user, key, host = _get_credentials()

    for product in products:
        _apply_offer_defaults(product)

    headers = basic_header(user, key)
    _test_auth(host, headers)

    entries, http_status, response_payload = _send_products(
        host, headers, products, row_label="JSON", source="json"
    )

    updated_count = sum(1 for item in entries if item["status"] == "OK")
    return {
        "summary": entries,
        "http_status": http_status,
        "response": response_payload,
        "updated_count": updated_count,
    }


def process_csv_upload(
    file_bytes: bytes,
    *,
    dry_run: bool = False,
    filename: Optional[str] = None,
) -> Dict[str, Any]:
    text = file_bytes.decode("utf-8-sig", "replace")
    reader = csv.DictReader(io.StringIO(text))
    raw_rows = list(reader)

    rows: List[Tuple[int, Dict[str, Any]]] = []
    for idx, raw in enumerate(raw_rows, start=2):
        if not any((value or "").strip() for value in raw.values()):
            continue
        normalized = {
            clean_key(col): (value.strip() if isinstance(value, str) else value)
            for col, value in raw.items()
            if col is not None
        }
        if ("id" not in normalized or not normalized.get("id")) and (normalized.get("id_key") or "").strip():
            normalized["id"] = normalized["id_key"].strip()
        rows.append((idx, normalized))

    if not rows:
        raise ApiError("CSV file does not contain any data rows.", {"filename": filename})

    summary: List[Dict[str, Any]] = []
    updated_count = 0

    if dry_run:
        for sheet_row, row_data in rows:
            product = row_to_product(row_data)
            product_id = product.get("id")
            entry = {
                "row": sheet_row,
                "product_id": product_id,
                "status": "DRYRUN",
                "messages": "Dry run - request not sent",
                "http_status": None,
            }
            summary.append(entry)
            _append_report([entry])
        return {
            "summary": summary,
            "http_status": None,
            "response": {"dry_run": True, "rows": len(summary)},
            "updated_count": 0,
        }

    user, key, host = _get_credentials()
    headers = basic_header(user, key)
    _test_auth(host, headers)

    for sheet_row, row_data in rows:
        product = row_to_product(row_data)
        try:
            product["id"] = int(str(product.get("id")).strip())
        except Exception:
            summary.append(
                {
                    "row": sheet_row,
                    "product_id": product.get("id"),
                    "status": "ERR",
                    "messages": "Invalid numeric ID in column 'id' or 'id_key'",
                    "http_status": None,
                }
            )
            continue

        if not validate_minimum(product):
            summary.append(
                {
                    "row": sheet_row,
                    "product_id": product.get("id"),
                    "status": "ERR",
                    "messages": "Missing mandatory fields, stock, image, or invalid price range",
                    "http_status": None,
                }
            )
            continue

        try:
            _apply_offer_defaults(product)
            entries, http_status, response_payload = _send_products(
                host,
                headers,
                [product],
                row_label=str(sheet_row),
                source="csv",
                extra_meta={"filename": filename},
            )
        except ApiError as exc:
            summary.append(
                {
                    "row": sheet_row,
                    "product_id": product.get("id"),
                    "status": "ERR",
                    "messages": f"Request failed: {exc.message}",
                    "http_status": exc.details.get("http_status"),
                }
            )
            continue

        summary.extend(entries)
        updated_count += sum(1 for entry in entries if entry["status"] == "OK")

    return {
        "summary": summary,
        "http_status": None,
        "response": {"rows_processed": len(rows)},
        "updated_count": updated_count,
    }


def stream_json_payload(payload: Any) -> Iterable[Dict[str, Any]]:
    """Yield streaming events while sending a JSON payload."""
    try:
        products = _extract_products(payload)
    except ApiError as exc:
        yield {
            "type": "error",
            "message": exc.message,
            "details": exc.details,
            "http_status": exc.details.get("http_status") if isinstance(exc.details, dict) else None,
        }
        yield {"type": "done"}
        return

    for product in products:
        _apply_offer_defaults(product)

    try:
        user, key, host = _get_credentials()
    except MissingCredentialsError as exc:
        yield {"type": "error", "message": str(exc), "http_status": 401}
        yield {"type": "done"}
        return

    headers = basic_header(user, key)

    try:
        _test_auth(host, headers)
    except MissingCredentialsError as exc:
        yield {"type": "error", "message": str(exc), "http_status": 401}
        yield {"type": "done"}
        return
    except ApiError as exc:
        yield {"type": "error", "message": exc.message, "details": exc.details}
        yield {"type": "done"}
        return

    yield {
        "type": "start",
        "mode": "json",
        "count": len(products),
        "message": f"Sending {len(products)} product offer(s)",
    }

    payload_preview = _pretty_json(products)
    yield {
        "type": "request",
        "mode": "json",
        "row": "JSON",
        "product_ids": [p.get("id") for p in products],
        "message": f"Sending payload for product IDs {', '.join(str(p.get('id')) for p in products)}",
        "payload": payload_preview,
    }

    try:
        entries, http_status, response_payload = _send_products(
            host,
            headers,
            products,
            row_label="JSON",
            source="json",
            raise_on_http_error=False,
        )
    except ApiError as exc:
        yield {"type": "error", "message": exc.message, "details": exc.details}
        yield {"type": "done"}
        return

    updated_count = sum(1 for entry in entries if entry["status"] == "OK")
    response_preview = _pretty_json(response_payload)
    primary_entry = entries[0] if entries else {}

    yield {
        "type": "result",
        "mode": "json",
        "row": "JSON",
        "status": primary_entry.get("status"),
        "messages": primary_entry.get("messages"),
        "http_status": http_status,
        "entries": entries,
        "response": response_payload,
        "response_preview": response_preview,
    }

    yield {
        "type": "summary",
        "mode": "json",
        "updated_count": updated_count,
        "http_status": http_status,
        "summary": entries,
        "response_preview": response_preview,
    }
    yield {"type": "done"}


def stream_csv_upload(
    file_bytes: bytes,
    *,
    dry_run: bool = False,
    filename: Optional[str] = None,
) -> Iterable[Dict[str, Any]]:
    """Yield streaming events while processing a CSV upload."""
    text = file_bytes.decode("utf-8-sig", "replace")
    reader = csv.DictReader(io.StringIO(text))
    raw_rows = list(reader)

    rows: List[Tuple[int, Dict[str, Any]]] = []
    for idx, raw in enumerate(raw_rows, start=2):
        if not any((value or "").strip() for value in raw.values()):
            continue
        normalized = {
            clean_key(col): (value.strip() if isinstance(value, str) else value)
            for col, value in raw.items()
            if col is not None
        }
        if ("id" not in normalized or not normalized.get("id")) and (normalized.get("id_key") or "").strip():
            normalized["id"] = normalized["id_key"].strip()
        rows.append((idx, normalized))

    if not rows:
        yield {
            "type": "error",
            "message": "CSV file does not contain any data rows.",
            "details": {"filename": filename},
        }
        yield {"type": "done"}
        return

    yield {
        "type": "start",
        "mode": "csv",
        "filename": filename,
        "total_rows": len(rows),
        "dry_run": dry_run,
        "message": f"Processing {len(rows)} CSV row(s){' (dry run)' if dry_run else ''}",
    }

    summary: List[Dict[str, Any]] = []
    updated_count = 0

    if dry_run:
        for sheet_row, row_data in rows:
            product = row_to_product(row_data)
            entry = {
                "row": sheet_row,
                "product_id": product.get("id"),
                "status": "DRYRUN",
                "messages": "Dry run - request not sent",
                "http_status": None,
            }
            summary.append(entry)
            _append_report([entry])
            yield {
                "type": "result",
                "mode": "csv",
                "row": sheet_row,
                "status": entry["status"],
                "messages": entry["messages"],
                "http_status": entry["http_status"],
                "entries": [entry],
            }

        totals = _totals_from_summary(summary)
        yield {
            "type": "summary",
            "mode": "csv",
            "summary": summary,
            "updated_count": updated_count,
            "totals": totals,
            "last_entry": summary[-1] if summary else None,
        }
        yield {"type": "done"}
        return

    try:
        user, key, host = _get_credentials()
    except MissingCredentialsError as exc:
        yield {"type": "error", "message": str(exc), "http_status": 401}
        yield {"type": "done"}
        return

    headers = basic_header(user, key)

    try:
        _test_auth(host, headers)
    except MissingCredentialsError as exc:
        yield {"type": "error", "message": str(exc), "http_status": 401}
        yield {"type": "done"}
        return
    except ApiError as exc:
        yield {"type": "error", "message": exc.message, "details": exc.details}
        yield {"type": "done"}
        return

    yield {
        "type": "info",
        "mode": "csv",
        "message": "Authentication check succeeded (vat/read).",
    }

    for sheet_row, row_data in rows:
        product = row_to_product(row_data)
        row_label = str(sheet_row)

        try:
            product["id"] = int(str(product.get("id")).strip())
        except Exception:
            entry = {
                "row": sheet_row,
                "product_id": product.get("id"),
                "status": "ERR",
                "messages": "Invalid numeric ID in column 'id' or 'id_key'",
                "http_status": None,
            }
            summary.append(entry)
            _append_report([entry])
            yield {
                "type": "result",
                "mode": "csv",
                "row": sheet_row,
                "status": entry["status"],
                "messages": entry["messages"],
                "http_status": entry["http_status"],
                "entries": [entry],
            }
            continue

        if not validate_minimum(product):
            entry = {
                "row": sheet_row,
                "product_id": product.get("id"),
                "status": "ERR",
                "messages": "Missing mandatory fields, stock, image, or invalid price range",
                "http_status": None,
            }
            summary.append(entry)
            _append_report([entry])
            yield {
                "type": "result",
                "mode": "csv",
                "row": sheet_row,
                "status": entry["status"],
                "messages": entry["messages"],
                "http_status": entry["http_status"],
                "entries": [entry],
            }
            continue

        _apply_offer_defaults(product)
        request_payload = [product]
        payload_preview = _pretty_json(request_payload)
        yield {
            "type": "request",
            "mode": "csv",
            "row": sheet_row,
            "product_id": product.get("id"),
            "message": f"Row {sheet_row}: sending offer for product {product.get('id')}",
            "payload": payload_preview,
        }

        try:
            entries, http_status, response_payload = _send_products(
                host,
                headers,
                request_payload,
                row_label=row_label,
                source="csv",
                extra_meta={"filename": filename, "row": sheet_row},
                raise_on_http_error=False,
            )
        except ApiError as exc:
            entry = {
                "row": sheet_row,
                "product_id": product.get("id"),
                "status": "ERR",
                "messages": exc.message,
                "http_status": exc.details.get("http_status") if isinstance(exc.details, dict) else None,
            }
            summary.append(entry)
            _append_report([entry])
            yield {
                "type": "result",
                "mode": "csv",
                "row": sheet_row,
                "status": entry["status"],
                "messages": entry["messages"],
                "http_status": entry["http_status"],
                "entries": [entry],
            }
            continue

        summary.extend(entries)
        updated_count += sum(1 for entry in entries if entry["status"] == "OK")
        primary_entry = entries[0] if entries else {}
        response_preview = _pretty_json(response_payload)

        yield {
            "type": "result",
            "mode": "csv",
            "row": sheet_row,
            "status": primary_entry.get("status"),
            "messages": primary_entry.get("messages"),
            "http_status": http_status,
            "entries": entries,
            "response": response_payload,
            "response_preview": response_preview,
        }

    totals = _totals_from_summary(summary)
    yield {
        "type": "summary",
        "mode": "csv",
        "summary": summary,
        "updated_count": updated_count,
        "totals": totals,
        "last_entry": summary[-1] if summary else None,
    }
    yield {"type": "done"}


def get_log_entries(*, limit: int = 100) -> List[Dict[str, Any]]:
    if not REPORT_CSV.exists():
        return []

    tail: deque[Dict[str, Any]] = deque(maxlen=limit)
    with REPORT_CSV.open("r", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            tail.append(
                {
                    "row": row.get("row"),
                    "product_id": row.get("product_id"),
                    "status": row.get("status"),
                    "messages": row.get("messages"),
                    "http_status": row.get("http_status"),
                }
            )
    # Return newest entries first
    entries = list(tail)
    entries.reverse()
    return entries


def get_report_summary() -> Dict[str, Any]:
    if not REPORT_CSV.exists():
        return {
            "totals": {"rows": 0, "ok": 0, "err": 0, "dry_run": 0},
            "last_entry": None,
        }

    totals = {"rows": 0, "ok": 0, "err": 0, "dry_run": 0}
    last_entry: Optional[Dict[str, Any]] = None

    with REPORT_CSV.open("r", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            totals["rows"] += 1
            status = (row.get("status") or "").upper()
            if status == "OK":
                totals["ok"] += 1
            elif status == "ERR":
                totals["err"] += 1
            elif status == "DRYRUN":
                totals["dry_run"] += 1
            last_entry = {
                "row": row.get("row"),
                "product_id": row.get("product_id"),
                "status": row.get("status"),
                "messages": row.get("messages"),
                "http_status": row.get("http_status"),
            }

    return {"totals": totals, "last_entry": last_entry}


def _extract_products(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, dict) and "products" in payload:
        products = payload["products"]
    elif isinstance(payload, list):
        products = payload
    else:
        raise ApiError("Payload must be a list or an object containing 'products'.")

    if not isinstance(products, list) or not products:
        raise ApiError("Payload must contain at least one product offer.")

    normalized: List[Dict[str, Any]] = []
    for idx, product in enumerate(products):
        if not isinstance(product, dict):
            raise ApiError(f"Product at index {idx} is not an object.")
        normalized.append(product)
    return normalized


def _send_products(
    host: str,
    headers: Dict[str, str],
    products: Sequence[Dict[str, Any]],
    *,
    row_label: str,
    source: str,
    extra_meta: Optional[Dict[str, Any]] = None,
    raise_on_http_error: bool = True,
) -> Tuple[List[Dict[str, Any]], int, Any]:
    url = f"{host.rstrip('/')}/api-3/product_offer/save"
    try:
        response = post_with_retry(url, headers, list(products))
    except requests.exceptions.RequestException as exc:
        raise ApiError("Network error while calling product_offer/save", {"error": str(exc)}) from exc

    http_status = response.status_code
    try:
        payload = response.json()
    except ValueError:
        payload = {"raw": response.text, "http_status": http_status}

    entries = _summarize_response(payload, http_status, products, row_label)

    _append_json_log(payload, http_status, products, source=source, extra=extra_meta)
    _append_report(entries)

    if http_status >= 400 and raise_on_http_error:
        raise ApiError("HTTP error from product_offer/save", {"http_status": http_status, "response": payload})

    return entries, http_status, payload


def _summarize_response(
    payload: Any,
    http_status: int,
    products: Sequence[Dict[str, Any]],
    row_label: str,
) -> List[Dict[str, Any]]:
    flat = flatten_results(payload if isinstance(payload, dict) else {})
    entries: List[Dict[str, Any]] = []

    if flat:
        for idx, item in enumerate(flat):
            if not isinstance(item, dict):
                continue
            raw_messages = item.get("messages", [])
            if isinstance(raw_messages, str):
                messages = raw_messages
            elif isinstance(raw_messages, Iterable):
                messages = "; ".join(str(msg) for msg in raw_messages if msg)
            else:
                messages = ""

            is_error = bool(item.get("isError")) or http_status >= 400
            product_id = item.get("id") or item.get("product_id") or item.get("offer_id")
            if not product_id and idx < len(products):
                product_id = products[idx].get("id")

            entries.append(
                {
                    "row": row_label,
                    "product_id": product_id,
                    "status": "ERR" if is_error else "OK",
                    "messages": messages,
                    "http_status": http_status,
                }
            )

    if not entries:
        message_parts: List[str] = []
        if isinstance(payload, dict):
            for key in ("messages", "errors", "error", "message"):
                value = payload.get(key)
                if isinstance(value, list):
                    message_parts.extend(str(v) for v in value)
                elif value:
                    message_parts.append(str(value))
        if not message_parts and isinstance(payload, dict):
            message_parts.append(json.dumps(payload, ensure_ascii=False))

        fallback_status = "ERR" if http_status >= 400 else "INFO"
        for product in products:
            entries.append(
                {
                    "row": row_label,
                    "product_id": product.get("id"),
                    "status": fallback_status,
                    "messages": "; ".join(message_parts),
                    "http_status": http_status,
                }
            )

    return entries


def _append_json_log(
    payload: Any,
    http_status: int,
    products: Sequence[Dict[str, Any]],
    *,
    source: str,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    timestamp = datetime.now(timezone.utc).isoformat()
    meta = {
        "timestamp": timestamp,
        "http_status": http_status,
        "product_ids": [p.get("id") for p in products],
        "source": source,
    }
    if extra:
        meta.update({k: v for k, v in extra.items() if v is not None})

    log_entry = {"meta": meta, "response": payload}

    with UI_JSON_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(log_entry, ensure_ascii=False) + "\n")

    # Maintain compatibility with existing tooling that tails responses_product_offer_save.jsonl
    with RESPONSES_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False) + "\n")


def _append_report(entries: Sequence[Dict[str, Any]]) -> None:
    need_header = not REPORT_CSV.exists() or REPORT_CSV.stat().st_size == 0
    with REPORT_CSV.open("a", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        if need_header:
            writer.writerow(["row", "product_id", "status", "messages", "http_status"])
        for entry in entries:
            writer.writerow(
                [
                    entry.get("row"),
                    entry.get("product_id"),
                    entry.get("status"),
                    entry.get("messages"),
                    entry.get("http_status"),
                ]
            )


def _totals_from_summary(entries: Sequence[Dict[str, Any]]) -> Dict[str, int]:
    totals = {"rows": len(entries), "ok": 0, "err": 0, "dry_run": 0}
    for entry in entries:
        status = (entry.get("status") or "").upper()
        if status == "OK":
            totals["ok"] += 1
        elif status == "ERR":
            totals["err"] += 1
        elif status == "DRYRUN":
            totals["dry_run"] += 1
    return totals


def _apply_offer_defaults(product: Dict[str, Any]) -> None:
    handling = product.get("handling_time")
    if handling in (None, "", []):
        product["handling_time"] = DEFAULT_HANDLING_TIME
    else:
        product["handling_time"] = _safe_int(handling, DEFAULT_HANDLING_TIME, "handling_time")

    supplier_lead = product.get("supplier_lead_time")
    if supplier_lead in (None, "", []):
        product["supplier_lead_time"] = DEFAULT_SUPPLIER_LEAD_TIME
    else:
        product["supplier_lead_time"] = _safe_int(
            supplier_lead, DEFAULT_SUPPLIER_LEAD_TIME, "supplier_lead_time"
        )


def _safe_int(value: Any, fallback: int, field_name: str) -> int:
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return fallback


def _get_credentials() -> Tuple[str, str, str]:
    user = os.getenv("EMAG_API_USER")
    key = os.getenv("EMAG_API_KEY")
    host = os.getenv("EMAG_API_HOST", "https://marketplace-api.emag.ro")

    if not user or not key:
        raise MissingCredentialsError("Set EMAG_API_USER and EMAG_API_KEY in your environment or .env file.")
    return user, key, host


def _test_auth(host: str, headers: Dict[str, str]) -> None:
    url = f"{host.rstrip('/')}/api-3/vat/read"
    try:
        response = requests.post(url, headers=headers, json={}, timeout=30)
    except requests.exceptions.SSLError as exc:
        raise ApiError("SSL error during vat/read check", {"error": str(exc)}) from exc
    except requests.exceptions.RequestException as exc:
        raise ApiError("Network error during vat/read check", {"error": str(exc)}) from exc

    if response.status_code in (401, 403):
        raise MissingCredentialsError(f"Access denied when calling vat/read: {response.text}")


__all__ = [
    "process_json_payload",
    "process_csv_upload",
    "stream_json_payload",
    "stream_csv_upload",
    "get_log_entries",
    "get_report_summary",
    "get_env_status",
    "MissingCredentialsError",
    "ApiError",
]
