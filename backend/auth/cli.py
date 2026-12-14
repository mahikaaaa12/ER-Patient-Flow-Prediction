"""Administrative CLI for provisioning ERFlow users, Super Admin bootstrapping, roles, and facility grants."""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from .rbac import DEFAULT_FACILITY_ID, AccountStatus, Role, normalize_role
from .service import DuplicateEmailError, auth_service


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="ERFlow enterprise user and Super Admin provisioning CLI (no default passwords).")
    sub = parser.add_subparsers(dest="command", required=True)

    create_cmd = sub.add_parser("create-user", help="Create a persistent ERFlow user with an explicit RBAC role.")
    create_cmd.add_argument("--email", required=True, help="Account email address")
    create_cmd.add_argument("--full-name", required=True, help="User full name")
    create_cmd.add_argument(
        "--role",
        default=Role.VIEWER.value,
        choices=[
            r.value for r in Role
        ] + ["ADMINISTRATOR", "ADMIN", "HOSPITAL_ADMINISTRATOR", "CHARGE_NURSE", "CLINICIAN", "ANALYST", "USER"],
        help="Account RBAC role (defaults to least-privilege VIEWER)",
    )
    create_cmd.add_argument("--designation", default=None, help="Optional clinical or operational designation")
    create_cmd.add_argument(
        "--facility-id",
        action="append",
        dest="facility_ids",
        help=f"Authorized facility/hospital ID (can repeat; defaults to '{DEFAULT_FACILITY_ID}' when privileged)",
    )
    create_cmd.add_argument(
        "--password-env",
        default=None,
        help="Optional environment variable name containing password (prompts interactively if omitted)",
    )

    boot_cmd = sub.add_parser(
        "bootstrap-super-admin",
        help="Idempotently provision the initial SUPER_ADMIN account strictly from environment variables.",
    )
    boot_cmd.add_argument("--email-env", default="ERFLOW_BOOTSTRAP_SUPER_ADMIN_EMAIL")
    boot_cmd.add_argument("--password-env", default="ERFLOW_BOOTSTRAP_SUPER_ADMIN_PASSWORD")
    boot_cmd.add_argument("--name-env", default="ERFLOW_BOOTSTRAP_SUPER_ADMIN_NAME")

    deactivate_cmd = sub.add_parser("deactivate-user", help="Disable an existing user account.")
    deactivate_cmd.add_argument("--user-id", required=True, help="User ID to disable")

    args = parser.parse_args(argv)

    if args.command == "bootstrap-super-admin":
        try:
            user, created = auth_service.bootstrap_super_admin_from_env(
                email_env=args.email_env,
                password_env=args.password_env,
                name_env=args.name_env,
            )
            if user is None:
                print(
                    f"Bootstrap skipped cleanly: set {args.email_env} and {args.password_env} (or a SUPER_ADMIN already exists)."
                )
                return 0
            action = "Bootstrapped initial" if created else "Verified existing"
            print(f"{action} SUPER_ADMIN id={user.id} email={user.email} role={user.role} status={user.account_status}")
            return 0
        except Exception as exc:
            print(f"Error bootstrapping SUPER_ADMIN: {exc}", file=sys.stderr)
            return 1

    if args.command == "create-user":
        if args.password_env:
            pw = os.getenv(args.password_env, "")
            if not pw:
                print(f"Error: environment variable '{args.password_env}' is empty or unset.", file=sys.stderr)
                return 1
        else:
            pw = getpass.getpass("Enter password (min 12 chars, upper/lower/digit/special): ")
            confirm = getpass.getpass("Confirm password: ")
            if pw != confirm:
                print("Error: passwords do not match.", file=sys.stderr)
                return 1

        try:
            canon_role = normalize_role(args.role).value
            fac_ids = args.facility_ids or ([DEFAULT_FACILITY_ID] if canon_role != Role.VIEWER.value else [])
            user = auth_service.create_user(
                full_name=args.full_name,
                email=args.email,
                password=pw,
                role=canon_role,
                designation=args.designation,
                facility_ids=fac_ids,
                account_status=AccountStatus.ACTIVE.value,
                allow_disabled_registration_override=True,
            )
            print(
                f"Created user id={user.id} email={user.email} role={user.role} "
                f"facilities={[f.id for f in user.facilities]} status={user.account_status}"
            )
            return 0
        except (ValueError, DuplicateEmailError) as exc:
            print(f"Error creating user: {exc}", file=sys.stderr)
            return 1

    if args.command == "deactivate-user":
        try:
            user = auth_service.set_account_status(args.user_id, AccountStatus.DISABLED.value)
            print(f"Deactivated user id={user.id} status={user.account_status}")
            return 0
        except KeyError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
