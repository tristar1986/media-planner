from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from app.auth import check_csrf, delete_session_cookie, hash_token
from app.auth_client import HttpAuthClient, get_auth_client
from app.config import auth_portal_url, cookie_name

router = APIRouter()


@router.post("/logout")
async def logout(
    request: Request,
    auth_client: HttpAuthClient = Depends(get_auth_client),
):
    token = request.cookies.get(cookie_name())
    if token:
        token_h = hash_token(token)
        res = auth_client.introspect(token_h)
        if res.active:
            await check_csrf(request, res.csrf_token)
            auth_client.revoke(token_h)
    portal = auth_portal_url()
    target = f"{portal}/login" if portal else "/login"
    response = RedirectResponse(target, status_code=303)
    delete_session_cookie(response)
    return response
