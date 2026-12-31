import argparse
import base64
import getpass
import os
import secrets
import sys

from sqlalchemy import func, select


def generate_secrets() -> None:
    key = base64.b64encode(secrets.token_bytes(32)).decode()
    print(f"GODSEYE_CREDENTIAL_KEYS=k1:{key}")
    print(f"GODSEYE_SIGNING_SECRET={secrets.token_hex(32)}")
    print(f"GODSEYE_MEDIA_API_PASSWORD={secrets.token_hex(32)}")


def create_admin(email: str, name: str) -> None:
    from godseye.audit import service as audit
    from godseye.auth.models import User
    from godseye.auth.permissions import Role
    from godseye.auth.service import hash_password
    from godseye.core.db import new_session

    password = os.environ.get("GODSEYE_ADMIN_PASSWORD") or getpass.getpass("Password: ")
    if not 12 <= len(password) <= 128:
        sys.exit("The password must be 12 to 128 characters long")
    email = email.strip().lower()
    with new_session() as db:
        if db.scalar(select(User.id).where(func.lower(User.email) == email)):
            sys.exit("That email is already in use")
        user = User(
            email=email,
            display_name=name,
            role=Role.SUPER_ADMIN,
            password_hash=hash_password(password),
        )
        db.add(user)
        db.flush()
        audit.record(
            db,
            "user.created",
            target_type="user",
            target_id=user.id,
            details={"email": email, "role": Role.SUPER_ADMIN, "via": "cli"},
        )
        db.commit()
    print(f"Created super administrator {email}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="godseye")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("generate-secrets", help="print new secrets for the .env file")
    admin = commands.add_parser("create-admin", help="create a super administrator")
    admin.add_argument("email")
    admin.add_argument("--name", default="Administrator")
    commands.add_parser("supervisor", help="keep the media server in step with the cameras")
    commands.add_parser("vision", help="find people and vehicles in live video, and raise alerts")
    commands.add_parser("recorder", help="list, delete and export recorded footage")
    commands.add_parser("gateway", help="connect this site to the centre")
    commands.add_parser("mailer", help="send alerts by email")
    args = parser.parse_args()
    if args.command == "generate-secrets":
        generate_secrets()
    elif args.command == "supervisor":
        from godseye.streams.supervisor import run

        run()
    elif args.command == "vision":
        from godseye.vision.worker import run

        run()
    elif args.command == "recorder":
        from godseye.footage.recorder import run

        run()
    elif args.command == "gateway":
        from godseye.gateways.agent import run

        run()
    elif args.command == "mailer":
        from godseye.alerts.mailer import run

        run()
    else:
        create_admin(args.email, args.name)


if __name__ == "__main__":
    main()
