from __future__ import annotations

import json
from http import HTTPStatus

from flask import Blueprint, Flask, jsonify, render_template, request

from .services import (
    ApiError,
    MissingCredentialsError,
    get_env_status,
    get_log_entries,
    get_report_summary,
    process_json_payload,
)

from .background import job_manager
from .inventory import (
    InventoryError,
    apply_stock_updates,
    create_supplier,
    get_products_with_stock_changes,
    import_products,
    import_stock,
    list_suppliers,
)


bp = Blueprint("ui", __name__)


@bp.get("/")
def index():
    return render_template("index.html")


@bp.get("/api/env")
def env_status():
    status = get_env_status()
    return jsonify(status)


@bp.post("/api/payload")
def send_payload():
    try:
        payload = request.get_json(silent=True)
        if payload is None:
            raw = request.data.decode("utf-8", "ignore")
            payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        return jsonify({"ok": False, "error": f"Invalid JSON payload: {exc}"}), HTTPStatus.BAD_REQUEST

    try:
        result = process_json_payload(payload)
    except MissingCredentialsError as exc:
        return jsonify({"ok": False, "error": str(exc)}), HTTPStatus.UNAUTHORIZED
    except ApiError as exc:
        return jsonify({"ok": False, "error": exc.message, "details": exc.details}), HTTPStatus.BAD_GATEWAY
    except Exception as exc:  # pragma: no cover - fallback
        return jsonify({"ok": False, "error": f"Unexpected error: {exc}"}), HTTPStatus.INTERNAL_SERVER_ERROR

    return jsonify({"ok": True, **result})


@bp.post("/api/upload")
def upload_csv():
    if "file" not in request.files:
        return jsonify({"ok": False, "error": "Missing CSV file in form field 'file'."}), HTTPStatus.BAD_REQUEST

    file_storage = request.files["file"]
    dry_run = request.form.get("dry_run", "false").lower() == "true"

    job = job_manager.start_csv_job(
        file_bytes=file_storage.read(),
        dry_run=dry_run,
        filename=file_storage.filename,
    )
    return jsonify({"ok": True, "job_id": job.id})


@bp.get("/api/logs")
def logs():
    limit = request.args.get("limit", default="100")
    try:
        limit_int = max(1, min(500, int(limit)))
    except ValueError:
        limit_int = 100
    lines = get_log_entries(limit=limit_int)
    return jsonify({"ok": True, "entries": lines})


@bp.get("/api/summary")
def summary():
    return jsonify({"ok": True, **get_report_summary()})


@bp.get("/api/jobs/<job_id>")
def job_status(job_id: str):
    job = job_manager.get(job_id)
    if not job:
        return jsonify({"ok": False, "error": "Job not found"}), HTTPStatus.NOT_FOUND
    return jsonify({"ok": True, "job": job})


@bp.get("/api/suppliers")
def suppliers_list():
    return jsonify({"ok": True, "suppliers": list_suppliers()})


@bp.post("/api/suppliers")
def suppliers_create():
    payload = request.get_json(silent=True) or {}
    try:
        supplier = create_supplier(
            name=payload.get("name"),
            code=payload.get("code"),
            contact_info=payload.get("contact_info"),
        )
    except InventoryError as exc:
        return jsonify({"ok": False, "error": str(exc)}), HTTPStatus.BAD_REQUEST
    return jsonify({"ok": True, "supplier": supplier})


@bp.post("/api/db/products/import")
def db_import_products():
    if "file" not in request.files:
        return jsonify({"ok": False, "error": "Missing CSV file in form field 'file'."}), HTTPStatus.BAD_REQUEST

    supplier_id = request.form.get("supplier_id")
    supplier_name = request.form.get("supplier_name")
    supplier_code = request.form.get("supplier_code")
    supplier_contact = request.form.get("supplier_contact")

    try:
        supplier_id_int = int(supplier_id) if supplier_id else None
    except ValueError:
        return jsonify({"ok": False, "error": "Invalid supplier_id"}), HTTPStatus.BAD_REQUEST

    try:
        result = import_products(
            request.files["file"].read(),
            supplier_id=supplier_id_int,
            supplier_name=supplier_name,
            supplier_code=supplier_code,
            supplier_contact=supplier_contact,
        )
    except InventoryError as exc:
        return jsonify({"ok": False, "error": str(exc)}), HTTPStatus.BAD_REQUEST
    return jsonify({"ok": True, **result})


@bp.post("/api/db/stock/import")
def db_import_stock():
    if "file" not in request.files:
        return jsonify({"ok": False, "error": "Missing CSV file in form field 'file'."}), HTTPStatus.BAD_REQUEST

    supplier_id = request.form.get("supplier_id")
    try:
        supplier_id_int = int(supplier_id) if supplier_id else None
    except ValueError:
        return jsonify({"ok": False, "error": "Invalid supplier_id"}), HTTPStatus.BAD_REQUEST
    if not supplier_id_int:
        return jsonify({"ok": False, "error": "supplier_id is required"}), HTTPStatus.BAD_REQUEST

    try:
        result = import_stock(request.files["file"].read(), supplier_id=supplier_id_int)
    except InventoryError as exc:
        return jsonify({"ok": False, "error": str(exc)}), HTTPStatus.BAD_REQUEST
    return jsonify({"ok": True, **result})


@bp.get("/api/db/stock/changes")
def db_stock_changes():
    supplier_id = request.args.get("supplier_id")
    try:
        supplier_id_int = int(supplier_id) if supplier_id else None
    except ValueError:
        return jsonify({"ok": False, "error": "Invalid supplier_id"}), HTTPStatus.BAD_REQUEST
    products = get_products_with_stock_changes(supplier_id=supplier_id_int)
    return jsonify({"ok": True, "products": products})


@bp.post("/api/db/stock/apply")
def db_stock_apply():
    payload = request.get_json(silent=True) or {}
    product_ids = payload.get("product_ids")
    if product_ids is not None:
        if not isinstance(product_ids, list):
            return jsonify({"ok": False, "error": "product_ids must be a list"}), HTTPStatus.BAD_REQUEST
        try:
            product_ids = [int(pid) for pid in product_ids]
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "product_ids must contain integers"}), HTTPStatus.BAD_REQUEST

    try:
        result = apply_stock_updates(product_ids)
    except MissingCredentialsError as exc:
        return jsonify({"ok": False, "error": str(exc)}), HTTPStatus.UNAUTHORIZED
    except ApiError as exc:
        return jsonify({"ok": False, "error": exc.message, "details": exc.details}), HTTPStatus.BAD_GATEWAY
    except InventoryError as exc:
        return jsonify({"ok": False, "error": str(exc)}), HTTPStatus.BAD_REQUEST
    return jsonify({"ok": True, **result})


def register_routes(app: Flask) -> None:
    app.register_blueprint(bp)
