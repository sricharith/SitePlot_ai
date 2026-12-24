"""Provision SitePilot locally using the configured database and an OS operator identity."""

import argparse
import getpass
import json
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

load_dotenv()

from backend import auth, core, performance


def provision(command, data, *, company_id=None, site_id=None, assignment_id=None):
    """Trusted local entry point. HTTP callers cannot supply a local operator identity."""
    with core.SessionLocal() as db:
        db.info["local_operator"] = getpass.getuser()
        if command == "company":
            owner = auth.create_company_owner(auth.NewCompany(**data), db)
            db.commit()
            return auth.public_user(db, owner)
        site = db.get(core.Site, site_id) if site_id is not None else None
        if site_id is not None and site is None:
            raise HTTPException(404, "Site not found.")
        if site:
            if company_id is not None and site.company_id != company_id:
                raise HTTPException(404, "Site does not belong to the selected company.")
            company_id = site.company_id
        if command in {"assign", "end-assignment", "edit-site", "propose"} and site is None:
            raise HTTPException(422, "Select a site.")
        # The existing write services use the company owner for relational scope.
        # The separate local audit identifies the real OS operator for each change.
        owner = db.scalar(select(core.User).where(core.User.company_id == company_id,
                          core.User.role == "COMPANY_ADMIN").order_by(core.User.id).limit(1))
        if owner is None:
            raise HTTPException(404, "Company or founding administrator not found.")
        if command == "user":
            return auth.create_user(auth.NewUser(**data), owner, db)
        if command == "site":
            return auth.create_site(auth.NewSite(**data), owner, db)
        if command == "assign":
            return auth.assign(auth.NewAssignment(**data), site, owner, db)
        if command == "edit-site":
            return auth.edit_site(auth.SiteUpdate(**data), site, owner, db)
        if command == "end-assignment":
            return auth.end_assignment(assignment_id, auth.EndAssignment(**data), site, owner, db)
        if command == "rename-company":
            return auth.update_company(auth.CompanyUpdate(**data), owner, db)
        if command == "rules":
            return performance.set_rules(performance.RulesInput(**data), owner, db)
        if command == "propose":
            return performance.propose(performance.Proposal(**data), site, owner, db)
        raise ValueError("Unknown provisioning operation.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    company = commands.add_parser("company", help="Create a company and its first reviewer")
    company.add_argument("--company-name", required=True)
    user = commands.add_parser("user", help="Create a member of an existing company")
    user.add_argument("--company-id", type=int, required=True)
    user.add_argument("--role", choices=["SITE_MANAGER", "COMPANY_ADMIN"], default="SITE_MANAGER")
    for member in (company, user):
        member.add_argument("--name", required=True)
        member.add_argument("--email", required=True)
    site = commands.add_parser("site", help="Create a site")
    site.add_argument("--company-id", type=int, required=True)
    site.add_argument("--name", required=True)
    site.add_argument("--location", default="")
    site.add_argument("--description", default="")
    assign = commands.add_parser("assign", help="Assign a manager to a site")
    assign.add_argument("--site-id", type=int, required=True)
    assign.add_argument("--user-id", type=int, required=True)
    assign.add_argument("--start-date")
    assign.add_argument("--end-date")
    assign.add_argument("--responsibility", default="")
    edit = commands.add_parser("edit-site", help="Update site details or record project completion")
    edit.add_argument("--site-id", type=int, required=True)
    for key in ("name", "location", "description"):
        edit.add_argument("--" + key)
    edit.add_argument("--progress", type=int)
    edit.add_argument("--status", choices=["active", "completed"])
    end = commands.add_parser("end-assignment", help="Close an open assignment")
    end.add_argument("--site-id", required=True, type=int)
    end.add_argument("--assignment-id", required=True, type=int)
    end.add_argument("--end-date", required=True)
    rename = commands.add_parser("rename-company", help="Change the company name")
    rename.add_argument("--company-id", type=int, required=True)
    rename.add_argument("--name", required=True)
    rules = commands.add_parser("rules", help="Set company deduction rules")
    rules.add_argument("--company-id", type=int, required=True)
    for severity in ("minor", "moderate", "major"):
        rules.add_argument("--" + severity, required=True, type=int)
    proposal = commands.add_parser("propose", help="Submit an evidence-backed proposal for human review")
    proposal.add_argument("--site-id", required=True, type=int)
    proposal.add_argument("--json-file", required=True, type=Path,
        help="JSON object with assignment_id, issue_id, incident_date, category, description, "
             "responsibility_assessment, evidence_ids, attributable and avoidable")
    args = vars(parser.parse_args())
    command = args.pop("command")
    # assignment_id is a proposal payload value. Only end-assignment takes it as context.
    context = {key: args.pop(key) for key in ("company_id", "site_id", "assignment_id") if key in args}
    data = {key: value for key, value in args.items() if value is not None}
    if command in {"company", "user"}:
        data["password"] = getpass.getpass("New account password (10+ characters): ")
        if data["password"] != getpass.getpass("Confirm password: "):
            parser.exit(2, "Passwords do not match.\n")
    try:
        if command == "propose":
            data = json.loads(data["json_file"].read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object.")
        core.init_db()
        result = provision(command, data, **context)
    except ValidationError as exc:
        errors = [{"field": ".".join(map(str, e["loc"])), "error": e["msg"]} for e in exc.errors()]
        parser.exit(2, json.dumps(errors) + "\n")
    except HTTPException as exc:
        parser.exit(2, str(exc.detail) + "\n")
    except (ValueError, OSError) as exc:
        parser.exit(2, str(exc) + "\n")
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
