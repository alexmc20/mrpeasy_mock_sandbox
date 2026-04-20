import secrets
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from server.config import API_KEY, API_SECRET, REQUIRE_AUTH


security = HTTPBasic(auto_error=False)


def require_basic_auth(credentials: Annotated[HTTPBasicCredentials | None, Depends(security)]) -> str:
    if not REQUIRE_AUTH:
        return "__anonymous__"

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Basic"},
        )

    is_valid_user = secrets.compare_digest(credentials.username, API_KEY)
    is_valid_password = secrets.compare_digest(credentials.password, API_SECRET)

    if not (is_valid_user and is_valid_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )

    return credentials.username
