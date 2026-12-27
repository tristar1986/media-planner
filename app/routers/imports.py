import io
import secrets
import time

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlmodel import Session

from app.auth import AuthContext, require_admin
from app.config import MAX_IMPORT_BYTES
from app.db import get_session
from app.services.importer import ImportPreview, apply_import, parse_workbook
from app.services.ranking import STATUS_LABELS
from app.templating import templates

router = APIRouter(prefix="/import")

_PREVIEW_TTL_SECONDS = 30 * 60
_PREVIEW_MAX_ENTRIES = 20
_PREVIEWS: dict[str, tuple[int, float, ImportPreview]] = {}


def _prune_previews() -> None:
    now = time.monotonic()
    expired = [tok for tok, (_, ts, _) in _PREVIEWS.items() if now - ts > _PREVIEW_TTL_SECONDS]
    for tok in expired:
        _PREVIEWS.pop(tok, None)
    while len(_PREVIEWS) >= _PREVIEW_MAX_ENTRIES:
        oldest = min(_PREVIEWS.items(), key=lambda kv: kv[1][1])[0]
        _PREVIEWS.pop(oldest, None)


@router.get("")
def import_form(request: Request, ctx: AuthContext = Depends(require_admin)):
    return templates.TemplateResponse(request, "import.html", {"error": None})


@router.post("/preview")
async def import_preview(
    request: Request,
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(require_admin),
):
    filename = (file.filename or "").lower()
    if not filename.endswith(".xlsx"):
        return templates.TemplateResponse(
            request, "import.html", {"error": "Please upload an .xlsx Excel workbook."}, status_code=400
        )
    data = await file.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        return templates.TemplateResponse(
            request, "import.html", {"error": "File is too large (maximum 5 MB)."}, status_code=400
        )
    try:
        preview = parse_workbook(io.BytesIO(data))
    except Exception:
        return templates.TemplateResponse(
            request, "import.html", {"error": "Could not read that .xlsx file."}, status_code=400
        )

    _prune_previews()
    token = secrets.token_urlsafe(24)
    _PREVIEWS[token] = (ctx.user.id, time.monotonic(), preview)
    return templates.TemplateResponse(
        request,
        "import_preview.html",
        {
            "token": token,
            "preview": preview,
            "status_labels": STATUS_LABELS,
            "sample_rows": preview.rows[:25],
        },
    )


@router.post("/commit")
def import_commit(
    request: Request,
    token: str = Form(""),
    update_existing: str = Form("0"),
    ctx: AuthContext = Depends(require_admin),
    db: Session = Depends(get_session),
):
    _prune_previews()
    entry = _PREVIEWS.pop(token, None)
    if not entry or entry[0] != ctx.user.id:
        return templates.TemplateResponse(
            request,
            "import.html",
            {"error": "Import preview expired. Please upload the spreadsheet again."},
            status_code=400,
        )
    _, _, preview = entry
    result = apply_import(db, preview, update_existing=(update_existing == "1"))
    return templates.TemplateResponse(
        request,
        "import_result.html",
        {"result": result},
    )
