from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth.cognito import UserDirectory, UserNotFoundError
from app.auth.dependencies import (
    ClaimsUser,
    CurrentUser,
    CurrentUserDep,
    get_user_directory,
    require_roles,
    unauthorized,
)
from app.auth.roles import Role
from app.auth.tokens import InvalidTokenError
from app.users.schemas import MeResponse, RoleResponse, RoleUpdate, UserRead
from app.users.service import (
    RoleNotAssignableError,
    SelfRoleChangeError,
    list_assignable_reviewers,
    list_claim_submitters,
    set_role,
)

router = APIRouter(tags=["users"])

DirectoryDep = Annotated[UserDirectory, Depends(get_user_directory)]


@router.get("/me", response_model=MeResponse)
async def me(user: CurrentUserDep, directory: DirectoryDep) -> MeResponse:
    try:
        email = await directory.get_email(user.access_token)
    except InvalidTokenError:
        raise unauthorized() from None
    return MeResponse(sub=user.sub, email=email, role=user.role)


@router.get(
    "/users",
    response_model=list[UserRead],
    summary="List the users who can submit claims",
    description="Reviewers only. Employees and reviewers, sorted by email.",
    dependencies=[Depends(require_roles(Role.REVIEWER))],
)
async def list_users(directory: DirectoryDep) -> list[UserRead]:
    users = await list_claim_submitters(directory)
    return [UserRead(sub=user.sub, email=user.email) for user in users]


@router.get(
    "/reviewers",
    response_model=list[UserRead],
    summary="List the reviewers a claim can be assigned to",
    description="Employees and reviewers. Every reviewer but the caller, sorted by email.",
)
async def list_reviewers(user: ClaimsUser, directory: DirectoryDep) -> list[UserRead]:
    reviewers = await list_assignable_reviewers(directory, user)
    return [UserRead(sub=reviewer.sub, email=reviewer.email) for reviewer in reviewers]


@router.put("/users/{sub}/role", response_model=RoleResponse)
async def update_role(
    sub: str,
    body: RoleUpdate,
    admin: Annotated[CurrentUser, Depends(require_roles(Role.ADMIN))],
    directory: DirectoryDep,
) -> RoleResponse:
    try:
        await set_role(directory, admin, sub, body.role)
    except SelfRoleChangeError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot change your own role") from None
    except RoleNotAssignableError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"Role {body.role} cannot be assigned"
        ) from None
    except UserNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found") from None
    return RoleResponse(sub=sub, role=body.role)
