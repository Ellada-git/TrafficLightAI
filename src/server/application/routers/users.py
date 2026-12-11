import asyncio
from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.application.auth_service import (
    AdminDep,
    PasswordTooLongError,
    SessionDep,
    hash_password,
    load_roles,
    record_event,
)
from src.shared.models import (
    AppRole,
    AppUser,
    OperatorAssignment,
    TrafficObject,
    UserRole,
)
from src.shared.schemas import (
    EventTypeCode,
    OperatorAssignmentRead,
    OperatorAssignmentsPut,
    RoleCode,
    UserCreate,
    UserDetail,
    UserUpdate,
)

router = APIRouter(prefix="/users", tags=["Пользователи"])

UserIdPath = Annotated[int, Path(gt=0)]

# Вспомогательные функции
def _detail(user: AppUser, roles: Sequence[RoleCode]) -> UserDetail:
    return UserDetail(
        app_user_id=user.app_user_id,
        login=user.login,
        full_name=user.full_name,
        roles=list(roles),
        is_blocked=user.is_blocked,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )

async def _get_user_or_404(session: AsyncSession, user_id: int) -> AppUser:
    user = await session.get(AppUser, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Пользователь не найден")
    return user

async def _role_ids(
    session: AsyncSession, codes: Sequence[RoleCode]
) -> dict[RoleCode, int]:
    rows = await session.execute(
        select(AppRole.code, AppRole.app_role_id).where(
            AppRole.code.in_([code.value for code in codes])
        )
    )
    mapping = {RoleCode(code): role_id for code, role_id in rows.all()}
    missing = [code.value for code in codes if code not in mapping]
    if missing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Роли отсутствуют в справочнике: {', '.join(missing)}",
        )
    return mapping

async def _hash_or_422(password: str) -> str:
    try:
        return await asyncio.to_thread(hash_password, password)
    except PasswordTooLongError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)
        ) from exc

async def _list_assignments(
    session: AsyncSession, user_id: int
) -> list[OperatorAssignmentRead]:
    rows = await session.scalars(
        select(OperatorAssignment)
        .where(OperatorAssignment.app_user_id == user_id)
        .order_by(OperatorAssignment.traffic_object_id)
        .execution_options(populate_existing=True)
    )
    return [OperatorAssignmentRead.model_validate(row) for row in rows.all()]

# Пользователи
@router.get("", response_model=list[UserDetail])
async def list_users(
    session: SessionDep, _admin: AdminDep
) -> list[UserDetail]:
    users = (
        await session.scalars(select(AppUser).order_by(AppUser.app_user_id))
    ).all()
    roles = await load_roles(session, [u.app_user_id for u in users])
    return [_detail(u, roles.get(u.app_user_id, [])) for u in users]


@router.post("", response_model=UserDetail, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreate, session: SessionDep, admin: AdminDep
) -> UserDetail:
    taken = await session.scalar(
        select(AppUser.app_user_id).where(AppUser.login == body.login)
    )
    if taken is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Пользователь с таким логином уже существует"
        )

    roles = list(dict.fromkeys(body.roles))
    role_ids = await _role_ids(session, roles)
    user = AppUser(
        login=body.login,
        password_hash=await _hash_or_422(body.password),
        full_name=body.full_name,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Пользователь с таким логином уже существует"
        ) from exc

    session.add_all(
        UserRole(app_user_id=user.app_user_id, app_role_id=role_ids[role])
        for role in roles
    )
    await record_event(
        session,
        EventTypeCode.USER_CHANGED,
        app_user_id=admin.app_user_id,
        details=(
            f"Создана учётная запись {user.login} (id={user.app_user_id}), "
            f"роли: {', '.join(role.value for role in roles)}"
        ),
    )
    await session.flush()
    await session.refresh(user)
    return _detail(user, sorted(roles))

@router.patch("/{user_id}", response_model=UserDetail)
async def update_user(
    user_id: UserIdPath,
    body: UserUpdate,
    session: SessionDep,
    admin: AdminDep,
) -> UserDetail:
    if all(value is None for value in body.model_dump().values()):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Не передано ни одного изменяемого поля"
        )
    user = await _get_user_or_404(session, user_id)

    # Защита от потери доступа: администратор не блокирует и не лишает прав администратора самого себя.
    if user_id == admin.app_user_id:
        if body.is_blocked:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Нельзя заблокировать собственную учётную запись",
            )
        if body.roles is not None and RoleCode.ADMIN not in body.roles:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Нельзя снять с себя роль администратора",
            )

    changes: list[str] = []
    if body.full_name is not None:
        user.full_name = body.full_name
        changes.append("ФИО")
    if body.is_blocked is not None and body.is_blocked != user.is_blocked:
        user.is_blocked = body.is_blocked
        changes.append("заблокирована" if body.is_blocked else "разблокирована")
    if body.password is not None:
        user.password_hash = await _hash_or_422(body.password)
        changes.append("пароль изменён")

    if body.roles is not None:
        target = list(dict.fromkeys(body.roles))
        target_ids = set((await _role_ids(session, target)).values())
        current = (
            await session.scalars(
                select(UserRole).where(UserRole.app_user_id == user_id)
            )
        ).all()
        current_ids = {row.app_role_id for row in current}
        if target_ids != current_ids:
            for row in current:
                if row.app_role_id not in target_ids:
                    await session.delete(row)
            for role_id in target_ids - current_ids:
                session.add(UserRole(app_user_id=user_id, app_role_id=role_id))
            changes.append(
                "роли: " + ", ".join(role.value for role in sorted(target))
            )

    if changes:
        await record_event(
            session,
            EventTypeCode.USER_CHANGED,
            app_user_id=admin.app_user_id,
            details=(
                f"Изменена учётная запись {user.login} (id={user_id}): "
                + "; ".join(changes)
            ),
        )
    await session.flush()
    await session.refresh(user)
    roles = (await load_roles(session, [user_id])).get(user_id, [])
    return _detail(user, roles)


# Закрепление объектов за оператором (зона ответственности)
@router.get(
    "/{user_id}/assignments", response_model=list[OperatorAssignmentRead]
)
async def get_assignments(
    user_id: UserIdPath, session: SessionDep, _admin: AdminDep
) -> list[OperatorAssignmentRead]:
    await _get_user_or_404(session, user_id)
    return await _list_assignments(session, user_id)

@router.put(
    "/{user_id}/assignments", response_model=list[OperatorAssignmentRead]
)
async def put_assignments(
    user_id: UserIdPath,
    body: OperatorAssignmentsPut,
    session: SessionDep,
    admin: AdminDep,
) -> list[OperatorAssignmentRead]:
    user = await _get_user_or_404(session, user_id)
    roles = (await load_roles(session, [user_id])).get(user_id, [])
    if RoleCode.OPERATOR not in roles:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Объекты закрепляются только за пользователем с ролью оператора",
        )

    wanted = list(dict.fromkeys(body.traffic_object_ids))
    if wanted:
        found = set(
            (
                await session.scalars(
                    select(TrafficObject.traffic_object_id).where(
                        TrafficObject.traffic_object_id.in_(wanted)
                    )
                )
            ).all()
        )
        missing = [object_id for object_id in wanted if object_id not in found]
        if missing:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                "Светофорные объекты не найдены: "
                + ", ".join(str(object_id) for object_id in missing),
            )

    current = (
        await session.scalars(
            select(OperatorAssignment).where(
                OperatorAssignment.app_user_id == user_id
            )
        )
    ).all()
    current_ids = {row.traffic_object_id for row in current}
    wanted_set = set(wanted)
    for row in current:
        if row.traffic_object_id not in wanted_set:
            await session.delete(row)
    for object_id in wanted:
        if object_id not in current_ids:
            session.add(
                OperatorAssignment(
                    app_user_id=user_id, traffic_object_id=object_id
                )
            )

    if wanted_set != current_ids:
        await record_event(
            session,
            EventTypeCode.USER_CHANGED,
            app_user_id=admin.app_user_id,
            details=(
                f"Изменена зона ответственности оператора {user.login} "
                f"(id={user_id}): объекты "
                f"{', '.join(str(i) for i in sorted(wanted_set)) or 'нет'}"
            ),
        )
    await session.flush()
    return await _list_assignments(session, user_id)