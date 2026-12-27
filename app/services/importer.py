from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import BinaryIO

import openpyxl
from sqlalchemy import func
from sqlmodel import Session, select

from app.models import MediaItem, MediaPerson, Rating
from app.services.ranking import safe_url

SHEET_TYPES: dict[str, str] = {
    "Movies": "movie",
    "TV Shows": "tv",
}

SERVICE_MAP: dict[str, str] = {
    "plex": "Plex",
    "jellyfin": "Jellyfin",
    "disney": "Disney+",
    "disney+": "Disney+",
    "netflix": "Netflix",
    "amazon": "Prime Video",
    "prime": "Prime Video",
    "prime video": "Prime Video",
    "apple": "Apple TV+",
    "apple tv": "Apple TV+",
    "apple tv+": "Apple TV+",
    "\uf8ff": "Apple TV+",
    "crunchyroll": "Crunchyroll",
    "crunchyroll / netflix": "Crunchyroll / Netflix",
    "bd": "Blu-ray",
    "ubd": "4K UHD",
    "uhd": "4K UHD",
    "bd/ubd": "Blu-ray / 4K UHD",
    "dvd": "DVD",
    "dvd (to rip)": "DVD (to rip)",
    "iplayer": "iPlayer",
    "tbc": "TBC",
    "-": "",
}

CATEGORY_MAP: dict[str, str] = {
    "animé": "Anime",
    "anime": "Anime",
}


@dataclass
class ParsedRow:
    media_type: str
    title: str
    status: str
    service: str
    category: str
    url: str
    ratings: dict[str, int]  # short_code -> 0..3
    sheet_name: str
    row_number: int


@dataclass
class ImportPreview:
    rows: list[ParsedRow] = field(default_factory=list)
    people_codes: list[str] = field(default_factory=list)
    skipped_sheets: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    counts_by_type: dict[str, int] = field(default_factory=dict)
    counts_by_status: dict[str, int] = field(default_factory=dict)


@dataclass
class ImportResult:
    created_items: int = 0
    updated_items: int = 0
    skipped_duplicates: int = 0
    created_people: list[str] = field(default_factory=list)
    ratings_written: int = 0
    skipped_sheets: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def normalize_service(raw: object) -> str:
    text = str(raw).strip() if raw is not None else ""
    if not text:
        return ""
    key = " ".join(text.lower().split())
    return SERVICE_MAP.get(key, " ".join(text.split()))


def normalize_category(raw: object) -> str:
    text = str(raw).strip() if raw is not None else ""
    if not text:
        return ""
    cleaned = " ".join(text.split())
    return CATEGORY_MAP.get(cleaned.lower(), cleaned)


def _classify_status(raw_score: object) -> str:
    if raw_score is None:
        return "to_watch"
    if isinstance(raw_score, str):
        text = raw_score.strip()
        if text.startswith("="):
            return "to_watch"
        if text == "-1":
            return "watched"
        if text == "92":
            return "watching"
        if text == "91":
            return "on_break"
        return "to_watch"
    if isinstance(raw_score, (int, float)):
        val = int(raw_score)
        if val == -1:
            return "watched"
        if val == 92:
            return "watching"
        if val == 91:
            return "on_break"
    return "to_watch"


def _parse_rating(
    raw: object,
    *,
    sheet_name: str,
    row_num: int,
    title: str,
    code: str,
    warnings: list[str],
) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        if text.lower() == "x":
            warnings.append(f"{sheet_name}!R{row_num} ({title}) [{code}]: 'X' imported as 2.")
            return 2
        try:
            num = Decimal(text)
        except Exception:
            warnings.append(f"{sheet_name}!R{row_num} ({title}) [{code}]: unrecognized rating {text!r} ignored.")
            return None
    elif isinstance(raw, (int, float)):
        if isinstance(raw, bool):
            return None
        num = Decimal(str(raw))
    else:
        return None

    rounded = int(num.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if num != rounded:
        warnings.append(f"{sheet_name}!R{row_num} ({title}) [{code}]: {num} rounded to {rounded}.")
    if rounded < 0 or rounded > 3:
        warnings.append(f"{sheet_name}!R{row_num} ({title}) [{code}]: out-of-range rating {rounded} ignored.")
        return None
    return rounded


def _find_columns(headers: list[str], media_type: str) -> tuple[int, int, int | None, list[tuple[int, str]], int]:
    """Return (title_col, service_col, category_col, [(col_idx, code), ...], score_col)."""
    lower = [h.strip().lower() for h in headers]
    title_col = 0
    service_col = 1
    category_col: int | None = None
    score_col = -1

    for idx, name in enumerate(lower):
        if name in ("service", "where"):
            service_col = idx
        elif name in ("length", "category", "genre"):
            category_col = idx
        elif name == "score":
            score_col = idx
            break

    # Person columns sit between service/category/who and score.
    start_col = (category_col + 1) if category_col is not None else (service_col + 1)
    if score_col == -1:
        score_col = len(headers)

    person_cols: list[tuple[int, str]] = []
    for idx in range(start_col, score_col):
        label = headers[idx].strip()
        if not label:
            continue
        if label.lower() in ("who", "scores", "notes"):
            continue
        if 1 <= len(label) <= 4 and label.isalpha():
            person_cols.append((idx, label.upper()))

    return title_col, service_col, category_col, person_cols, score_col


def _is_repeated_header(cell_a: object, media_type: str) -> bool:
    text = str(cell_a or "").strip().lower()
    if media_type == "movie":
        return text in ("films", "film", "movie", "movies", "title")
    return text in ("tv series", "tv show", "tv shows", "series", "title")


def parse_workbook(file_obj: str | BinaryIO) -> ImportPreview:
    """Parse Movies and TV Shows sheets from an .xlsx workbook (formulas preserved)."""
    wb = openpyxl.load_workbook(file_obj, data_only=False)
    preview = ImportPreview()
    seen_codes: list[str] = []
    seen_keys: set[tuple[str, str]] = set()

    for sheet_name in wb.sheetnames:
        media_type = SHEET_TYPES.get(sheet_name)
        if not media_type:
            preview.skipped_sheets.append(sheet_name)
            continue

        ws = wb[sheet_name]
        rows_iter = list(ws.iter_rows(values_only=False))
        if not rows_iter:
            continue

        header_vals = [str(c.value).strip() if c.value is not None else "" for c in rows_iter[0]]
        title_col, service_col, category_col, person_cols, score_col = _find_columns(header_vals, media_type)
        for _, code in person_cols:
            if code not in seen_codes:
                seen_codes.append(code)

        for row_idx, row_cells in enumerate(rows_iter[1:], start=2):
            if title_col >= len(row_cells):
                continue
            title_cell = row_cells[title_col]
            raw_title = title_cell.value
            if raw_title is None:
                continue
            title = " ".join(str(raw_title).strip().split())
            if not title:
                continue
            if _is_repeated_header(title, media_type):
                preview.warnings.append(f"{sheet_name}!R{row_idx}: skipped repeated header row '{title}'.")
                continue

            key = (media_type, title.lower())
            if key in seen_keys:
                preview.warnings.append(f"{sheet_name}!R{row_idx}: duplicate title in workbook '{title}' skipped.")
                continue
            seen_keys.add(key)

            raw_service = row_cells[service_col].value if service_col < len(row_cells) else None
            service = normalize_service(raw_service)

            raw_category = (
                row_cells[category_col].value
                if category_col is not None and category_col < len(row_cells)
                else None
            )
            category = normalize_category(raw_category) if media_type == "tv" else ""

            raw_score = row_cells[score_col].value if 0 <= score_col < len(row_cells) else None
            status = _classify_status(raw_score)

            url = ""
            if title_cell.hyperlink and title_cell.hyperlink.target:
                candidate = safe_url(title_cell.hyperlink.target)
                if candidate:
                    url = candidate
                else:
                    preview.warnings.append(
                        f"{sheet_name}!R{row_idx} ({title}): dropped unsafe hyperlink scheme."
                    )

            ratings: dict[str, int] = {}
            for col_idx, code in person_cols:
                if col_idx < len(row_cells):
                    val = _parse_rating(
                        row_cells[col_idx].value,
                        sheet_name=sheet_name,
                        row_num=row_idx,
                        title=title,
                        code=code,
                        warnings=preview.warnings,
                    )
                    if val is not None:
                        ratings[code] = val

            parsed = ParsedRow(
                media_type=media_type,
                title=title,
                status=status,
                service=service,
                category=category,
                url=url,
                ratings=ratings,
                sheet_name=sheet_name,
                row_number=row_idx,
            )
            preview.rows.append(parsed)
            preview.counts_by_type[media_type] = preview.counts_by_type.get(media_type, 0) + 1
            preview.counts_by_status[status] = preview.counts_by_status.get(status, 0) + 1

    preview.people_codes = seen_codes
    return preview


def apply_import(db: Session, preview: ImportPreview, *, update_existing: bool = False) -> ImportResult:
    result = ImportResult(
        skipped_sheets=list(preview.skipped_sheets),
        warnings=list(preview.warnings),
    )

    # Resolve or create MediaPerson rows for each header short code.
    people_by_code: dict[str, MediaPerson] = {}
    for p in db.exec(select(MediaPerson)).all():
        people_by_code[p.short_code.upper()] = p

    for code in preview.people_codes:
        upper = code.upper()
        if upper not in people_by_code:
            person = MediaPerson(name=upper, short_code=upper, active=True)
            db.add(person)
            db.flush()
            people_by_code[upper] = person
            result.created_people.append(upper)

    now = datetime.now(timezone.utc)
    for row in preview.rows:
        existing = db.exec(
            select(MediaItem).where(
                MediaItem.media_type == row.media_type,
                func.lower(MediaItem.title) == row.title.lower(),
            )
        ).first()
        if existing and not update_existing:
            result.skipped_duplicates += 1
            continue

        if existing:
            item = existing
            item.title = row.title
            item.status = row.status
            item.service = row.service
            item.category = row.category
            if row.url:
                item.url = row.url
            item.updated_at = now
            db.add(item)
            db.flush()
            result.updated_items += 1
        else:
            item = MediaItem(
                title=row.title,
                media_type=row.media_type,
                status=row.status,
                service=row.service,
                category=row.category,
                url=row.url,
                created_at=now,
                updated_at=now,
                status_changed_at=now,
            )
            db.add(item)
            db.flush()
            result.created_items += 1

        for code, score in row.ratings.items():
            person = people_by_code.get(code.upper())
            if not person:
                continue
            existing_rating = db.get(Rating, (item.id, person.id))
            if existing_rating:
                existing_rating.score = score
                db.add(existing_rating)
            else:
                db.add(Rating(media_item_id=item.id, person_id=person.id, score=score))
            result.ratings_written += 1

    db.commit()
    return result
