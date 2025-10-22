from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from upload_products import (
    DEFAULT_HANDLING_TIME,
    DEFAULT_SUPPLIER_LEAD_TIME,
    clean_key,
    row_to_product,
)

from .db import session_scope
from .models import Product, Supplier


class InventoryError(RuntimeError):
    pass


def list_suppliers() -> List[Dict[str, Any]]:
    with session_scope() as session:
        suppliers = session.scalars(select(Supplier).order_by(Supplier.name)).all()
        return [supplier.to_dict() for supplier in suppliers]


def create_supplier(name: str, code: Optional[str] = None, contact_info: Optional[str] = None) -> Dict[str, Any]:
    if not name or not name.strip():
        raise InventoryError("Supplier name is required.")
    name = name.strip()
    code = (code or slugify(name)).strip()

    with session_scope() as session:
        supplier = Supplier(name=name, code=code, contact_info=contact_info)
        session.add(supplier)
        try:
            session.commit()
        except IntegrityError as exc:  # pragma: no cover - depends on DB state
            session.rollback()
            raise InventoryError("Supplier with the same name/code already exists.") from exc
        return supplier.to_dict()


def slugify(value: str) -> str:
    value = value.lower().strip()
    allowed = []
    for ch in value:
        if ch.isalnum():
            allowed.append(ch)
        elif ch in {" ", "-", "_", "."}:
            allowed.append("-")
    slug = "".join(allowed).strip("-")
    return slug or "supplier"


def _parse_csv(file_bytes: bytes) -> List[Tuple[int, Dict[str, Any]]]:
    text = file_bytes.decode("utf-8-sig", "replace")
    reader = csv.DictReader(io.StringIO(text))
    rows: List[Tuple[int, Dict[str, Any]]] = []
    for idx, raw in enumerate(reader, start=2):
        if not raw:
            continue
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
    return rows


def import_products(file_bytes: bytes, *, supplier_id: Optional[int], supplier_name: Optional[str] = None,
                    supplier_code: Optional[str] = None, supplier_contact: Optional[str] = None) -> Dict[str, Any]:
    rows = _parse_csv(file_bytes)
    if not rows:
        raise InventoryError("CSV file does not contain any data rows.")

    with session_scope() as session:
        supplier = _resolve_supplier(session, supplier_id, supplier_name, supplier_code, supplier_contact)

        inserted = 0
        updated = 0
        messages: List[str] = []

        for sheet_row, row_data in rows:
            try:
                product_dict = row_to_product(row_data)
            except Exception as exc:
                messages.append(f"Row {sheet_row}: failed to interpret product data ({exc})")
                continue

            product_id = _safe_int(row_data.get("id") or product_dict.get("id"))
            if not product_id:
                messages.append(f"Row {sheet_row}: missing numeric product id.")
                continue

            _ensure_offer_defaults(product_dict)

            product = session.get(Product, product_id)
            is_new = product is None
            if is_new:
                product = Product(id=product_id, supplier_id=supplier.id, supplier_tag=supplier.code)
                session.add(product)

            _populate_product_from_payload(product, supplier, row_data, product_dict)
            if is_new:
                inserted += 1
            else:
                updated += 1

        result = {
            "supplier": supplier.to_dict(),
            "rows": len(rows),
            "inserted": inserted,
            "updated": updated,
            "messages": messages,
        }
        return result


def import_stock(file_bytes: bytes, *, supplier_id: int) -> Dict[str, Any]:
    rows = _parse_csv(file_bytes)
    if not rows:
        raise InventoryError("CSV file does not contain any data rows.")

    with session_scope() as session:
        supplier = session.get(Supplier, supplier_id)
        if not supplier:
            raise InventoryError("Supplier not found.")

        updated = 0
        unchanged = 0
        missing = []

        for sheet_row, row_data in rows:
            product_id = _safe_int(row_data.get("id"))
            if not product_id:
                continue

            product = session.get(Product, product_id)
            if not product or product.supplier_id != supplier.id:
                missing.append(product_id)
                continue

            product_dict = row_to_product(row_data)
            _ensure_offer_defaults(product_dict)

            new_stock = product_dict.get("stock") or []
            if not isinstance(new_stock, list):
                new_stock = []

            if (product.stock_available or []) == new_stock:
                unchanged += 1
                continue

            product.stock_available = new_stock
            product.updated_at = datetime.now(timezone.utc)
            updated += 1

        return {
            "supplier": supplier.to_dict(),
            "rows": len(rows),
            "updated": updated,
            "unchanged": unchanged,
            "missing": missing,
        }


def get_products_with_stock_changes(*, supplier_id: Optional[int] = None) -> List[Dict[str, Any]]:
    with session_scope() as session:
        stmt = select(Product)
        if supplier_id:
            stmt = stmt.where(Product.supplier_id == supplier_id)
        products = session.scalars(stmt).all()
        changed = [p for p in products if p.has_stock_change()]
        payload: List[Dict[str, Any]] = []
        for product in changed:
            payload.append(
                {
                    **product.to_dict(),
                    "name": product.name,
                    "stock_available": product.stock_available,
                    "stock_synced": product.stock_synced,
                    "supplier_name": product.supplier.name if product.supplier else None,
                }
            )
        return payload


def apply_stock_updates(product_ids: Optional[Iterable[int]] = None) -> Dict[str, Any]:
    from .services import process_json_payload  # local import to avoid circular

    with session_scope() as session:
        stmt = select(Product)
        if product_ids:
            stmt = stmt.where(Product.id.in_(list(product_ids)))
        products = session.scalars(stmt).all()
        products_to_update = [p for p in products if p.has_stock_change()]

        if not products_to_update:
            return {"updated": 0, "responses": [], "message": "No products with pending stock changes."}

        payload = []
        for product in products_to_update:
            offer = _build_offer_payload(product)
            payload.append(offer)

        result = process_json_payload(payload)

        now = datetime.now(timezone.utc)
        for product in products_to_update:
            product.stock_synced = product.stock_available
            product.last_synced_at = now

        return {
            "updated": len(products_to_update),
            "response": result,
        }


def _build_offer_payload(product: Product) -> Dict[str, Any]:
    base = {
        "id": product.id,
        "status": product.status,
        "vat_id": product.vat_id,
        "sale_price": product.sale_price,
        "min_sale_price": product.min_sale_price,
        "max_sale_price": product.max_sale_price,
        "handling_time": product.handling_time or DEFAULT_HANDLING_TIME,
        "supplier_lead_time": product.supplier_lead_time or DEFAULT_SUPPLIER_LEAD_TIME,
        "stock": product.stock_available or [],
    }

    # Include stock structure even if empty
    if not base["stock"]:
        base["stock"] = []

    # Some fields might be required by API even if not stored; fallback to raw payload
    if not all(base.get(k) is not None for k in ("status", "vat_id", "sale_price", "min_sale_price", "max_sale_price")):
        if product.raw_payload:
            for key in ("status", "vat_id", "sale_price", "min_sale_price", "max_sale_price"):
                if base.get(key) is None and key in product.raw_payload:
                    base[key] = product.raw_payload[key]

    return base


def _resolve_supplier(
    session: Session,
    supplier_id: Optional[int],
    supplier_name: Optional[str],
    supplier_code: Optional[str],
    supplier_contact: Optional[str],
) -> Supplier:
    if supplier_id:
        supplier = session.get(Supplier, supplier_id)
        if not supplier:
            raise InventoryError("Supplier not found.")
        return supplier

    if not supplier_name:
        raise InventoryError("Supplier information missing. Provide supplier_id or supplier_name.")

    supplier_code = (supplier_code or slugify(supplier_name)).strip()
    supplier = Supplier(name=supplier_name.strip(), code=supplier_code, contact_info=supplier_contact)
    session.add(supplier)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise InventoryError("Supplier with the same name/code already exists.") from exc
    return supplier


def _populate_product_from_payload(
    product: Product,
    supplier: Supplier,
    row_data: Dict[str, Any],
    payload: Dict[str, Any],
) -> None:
    product.supplier_id = supplier.id
    product.supplier_tag = supplier.code
    product.supplier_sku = row_data.get("supplier_sku") or row_data.get("sku") or row_data.get("id_key")
    product.category_id = _safe_int(payload.get("category_id"))
    product.name = payload.get("name") or product.name
    product.brand = payload.get("brand") or product.brand
    product.part_number = payload.get("part_number") or product.part_number
    product.description = payload.get("description") or product.description
    product.vat_id = _safe_int(payload.get("vat_id"))
    product.status = _safe_int(payload.get("status"))
    product.sale_price = _safe_float(payload.get("sale_price"))
    product.min_sale_price = _safe_float(payload.get("min_sale_price"))
    product.max_sale_price = _safe_float(payload.get("max_sale_price"))
    product.url = payload.get("url")
    product.warranty = _safe_int(payload.get("warranty"))
    product.handling_time = _safe_int(payload.get("handling_time"), DEFAULT_HANDLING_TIME)
    product.supplier_lead_time = _safe_int(payload.get("supplier_lead_time"), DEFAULT_SUPPLIER_LEAD_TIME)

    ean = payload.get("ean")
    if isinstance(ean, list):
        product.ean_list = ean

    images = payload.get("images")
    if isinstance(images, list):
        product.images = images

    stock = payload.get("stock") or []
    if not isinstance(stock, list):
        stock = []
    product.stock_available = stock
    if product.stock_synced is None:
        product.stock_synced = stock
        product.last_synced_at = datetime.now(timezone.utc)

    try:
        product.raw_payload = json.loads(json.dumps(payload, ensure_ascii=False))
    except (TypeError, ValueError):
        product.raw_payload = payload


def _ensure_offer_defaults(product_dict: Dict[str, Any]) -> None:
    if not product_dict.get("handling_time"):
        product_dict["handling_time"] = DEFAULT_HANDLING_TIME
    if not product_dict.get("supplier_lead_time"):
        product_dict["supplier_lead_time"] = DEFAULT_SUPPLIER_LEAD_TIME


def _safe_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value is None or value == "":
        return default
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
