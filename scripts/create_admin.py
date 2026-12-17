import argparse
import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from src.server.application.auth_service import (  # noqa: E402
    PasswordTooLongError,
    hash_password,
)
from src.shared.db import dispose_engine, session_scope  # noqa: E402
from src.shared.models import AppRole, AppUser, UserRole  # noqa: E402

MIN_PASSWORD_LENGTH = 8

def _read_password() -> str | None:
    from_env = os.environ.get("TLAI_ADMIN_PASSWORD")
    if from_env:
        return from_env
    password = getpass.getpass("Пароль: ")
    if getpass.getpass("Повторите пароль: ") != password:
        print("Пароли не совпадают.")
        return None
    return password

def main() -> int:
    parser = argparse.ArgumentParser(description="Создание учётной записи администратора")
    parser.add_argument("--login", required=True)
    parser.add_argument("--full-name", default="Администратор")
    parser.add_argument(
        "--with-operator",
        action="store_true",
        help="дополнительно назначить роль оператора",
    )
    args = parser.parse_args()

    password = _read_password()
    if password is None:
        return 1
    if len(password) < MIN_PASSWORD_LENGTH:
        print(f"Пароль должен быть не короче {MIN_PASSWORD_LENGTH} символов.")
        return 1
    try:
        password_hash = hash_password(password)
    except PasswordTooLongError as exc:
        print(exc)
        return 1

    role_codes = ["ADMIN"] + (["OPERATOR"] if args.with_operator else [])
    try:
        with session_scope() as session:
            exists = session.scalar(
                select(AppUser.app_user_id).where(AppUser.login == args.login)
            )
            if exists is not None:
                print(f"Пользователь {args.login!r} уже существует.")
                return 1
            roles = session.scalars(
                select(AppRole).where(AppRole.code.in_(role_codes))
            ).all()
            if len(roles) != len(role_codes):
                print(
                    "Справочник ролей не заполнен: примените "
                    "scripts/database/002_reference_data.sql."
                )
                return 1
            user = AppUser(
                login=args.login,
                password_hash=password_hash,
                full_name=args.full_name,
            )
            session.add(user)
            session.flush()
            session.add_all(
                UserRole(
                    app_user_id=user.app_user_id,
                    app_role_id=role.app_role_id,
                )
                for role in roles
            )
            user_id = user.app_user_id
    finally:
        dispose_engine()

    print(f"Создан пользователь {args.login!r} (id={user_id}), роли: "
          f"{', '.join(role_codes)}.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())