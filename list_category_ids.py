#!/usr/bin/env python3
"""
Fetch and print all eMAG category IDs (and names) using the Marketplace API.

The script paginates the `category/read` endpoint until every page is exhausted.
Credentials and host are read from the environment (optionally via a .env file).
"""

import argparse
import base64
import json
import os
import sys
from typing import Dict, Iterable, List, Optional

import requests

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    # .env support is optional; ignore if python-dotenv is not installed
    pass


HOST = os.getenv("EMAG_API_HOST", "https://marketplace-api.emag.ro").rstrip("/")
USER = os.getenv("EMAG_API_USER")
KEY = os.getenv("EMAG_API_KEY")


class EmagApiError(RuntimeError):
    """Raised when the eMAG API signals an error."""


def build_headers() -> Dict[str, str]:
    if not USER or not KEY:
        raise RuntimeError("Missing EMAG_API_USER or EMAG_API_KEY in the environment.")

    token = base64.b64encode(f"{USER}:{KEY}".encode("ascii")).decode("ascii")
    return {
        "Authorization": f"Basic {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def extract_categories(payload: Dict) -> List[Dict]:
    """
    Normalise the response payload and return the list of categories.
    The API documentation shows responses keyed either as `results` or `categories`.
    """
    for key in ("results", "categories", "category"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
    return []


def next_page(current_page: int, payload: Dict, items_returned: int, per_page: int) -> Optional[int]:
    """
    Decide the next page number based on metadata commonly found in eMAG responses.
    """
    paging = payload.get("paging")
    if isinstance(paging, dict):
        total_pages = paging.get("totalPages") or paging.get("pages")
        if isinstance(total_pages, int) and current_page >= total_pages:
            return None

    for key in ("totalPages", "pages"):
        total_pages = payload.get(key)
        if isinstance(total_pages, int) and current_page >= total_pages:
            return None

    # Fallback: stop when the server returned fewer items than requested.
    if items_returned < per_page:
        return None

    return current_page + 1


def fetch_all_categories(language: Optional[str], per_page: int, timeout: int) -> Iterable[Dict]:
    headers = build_headers()
    page = 1

    while True:
        payload: Dict[str, object] = {"currentPage": page, "itemsPerPage": per_page}
        if language:
            payload["language"] = language.upper()

        response = requests.post(
            f"{HOST}/api-3/category/read",
            headers=headers,
            json=payload,
            timeout=timeout,
        )
        if response.status_code == 401:
            raise EmagApiError(
                "Unauthorized (401). Confirm IP whitelisting and API credentials."
            )

        try:
            data = response.json()
        except ValueError as exc:  # pragma: no cover - network failure guard
            raise RuntimeError(f"Failed to decode JSON response: {exc}") from exc

        if response.status_code >= 400:
            message = data.get("messages") or data.get("message") or response.text
            raise EmagApiError(f"HTTP {response.status_code}: {message}")

        if data.get("isError"):
            message = data.get("messages") or data.get("message") or data
            raise EmagApiError(f"API error: {message}")

        categories = extract_categories(data)
        if not categories:
            break

        for category in categories:
            yield category

        nxt = next_page(page, data, len(categories), per_page)
        if nxt is None:
            break
        page = nxt


def write_xlsx(path: str, categories: List[Dict]) -> None:
    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise RuntimeError(
            "openpyxl is required for XLSX export. Install it with `pip install openpyxl`."
        ) from exc

    directory = os.path.dirname(os.path.abspath(path))
    if directory and not os.path.exists(directory):
        os.makedirs(directory, exist_ok=True)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "categories"
    sheet.append(["Category ID", "Category Name"])

    for category in categories:
        sheet.append([category.get("id"), category.get("name", "")])

    workbook.save(path)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pull all eMAG category IDs via the Marketplace API.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--language",
        help="Optional language code (EN, RO, HU, BG, PL, GR, DE) for category names.",
    )
    parser.add_argument(
        "--items-per-page",
        type=int,
        default=100,
        help="Number of categories to request per page (max 100 according to docs).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="Request timeout in seconds.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the full category payloads as JSON instead of a compact CSV.",
    )
    parser.add_argument(
        "--xlsx",
        help="Write the result set to an XLSX file with columns: Category ID, Category Name.",
    )
    parser.add_argument(
        "--no-stdout",
        action="store_true",
        help="Suppress the default CSV output (useful when exporting to XLSX/JSON).",
    )

    args = parser.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        # Python versions prior to 3.7 on Windows will ignore this gracefully.
        pass

    if args.items_per_page <= 0:
        parser.error("--items-per-page must be a positive integer.")
    if args.items_per_page > 100:
        parser.error("--items-per-page cannot exceed 100 (API limit).")

    try:
        categories = list(
            fetch_all_categories(args.language, args.items_per_page, args.timeout)
        )
    except EmagApiError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover - last resort
        print(f"[error] {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(categories, ensure_ascii=False, indent=2))
    elif not args.no_stdout:
        for category in categories:
            cat_id = category.get("id")
            name = category.get("name", "")
            print(f"{cat_id},{name}")

    if args.xlsx:
        try:
            write_xlsx(args.xlsx, categories)
            print(f"[info] XLSX written to {args.xlsx}", file=sys.stderr)
        except Exception as exc:
            print(f"[error] Failed to write XLSX: {exc}", file=sys.stderr)
            return 3

    print(f"# total categories: {len(categories)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
