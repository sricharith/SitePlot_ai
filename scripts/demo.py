"""Populate an assigned practice site through the local running API, then continue in the UI."""
import argparse
from datetime import date, timedelta
from getpass import getpass
from pathlib import Path

import httpx


EXAMPLE = ("The concrete delivery was delayed by two days. Because of this, foundation work "
           "could not continue as planned. We also had additional labour and equipment costs.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True, help="Existing local site manager email")
    parser.add_argument("--site", default="Practice · Concrete delivery")
    parser.add_argument("--audio", type=Path, help="Optional recording of the example observation")
    parser.add_argument("--contract", type=Path, help="Optional real source document relevant to this exercise")
    args = parser.parse_args()
    with httpx.Client(base_url="http://127.0.0.1:8000/api/", timeout=240, trust_env=False) as api:
        def post(path, **kwargs):
            result = api.post(path, **kwargs)
            result.raise_for_status()
            return result.json()

        user = post("auth/login", json={"email": args.email, "password": getpass("Local manager password: ")})
        if user["role"] != "SITE_MANAGER":
            raise SystemExit("Sign in as the assigned site manager.")
        sites = api.get("sites")
        sites.raise_for_status()
        site = next((s for s in sites.json() if s["name"] == args.site), None)
        if site is None:
            raise SystemExit("Specify an assigned practice site with --site.")
        prefix = f"sites/{site['id']}/"
        print(f"Using {site['name']} (site {site['id']}).")
        today = date.today()
        schedule = f"reference,activity,planned_date\npractice-delivery,foundation work,{today - timedelta(days=2)}\n"
        delivery = f"reference,activity,actual_date,delay_days\npractice-delivery,foundation work,{today},2\n"
        for name, category, contents in (("practice-schedule.csv", "schedule", schedule),
                                           ("practice-delivery.csv", "delivery", delivery)):
            post(prefix + "uploads", files={"file": (name, contents.encode(), "text/csv")},
                 data={"kind": "document", "category": category})
        observed = post(prefix + "observations", json={"title": "Practice observation · concrete delivery",
                        "text": EXAMPLE, "date": today.isoformat(), "activity": "foundation work"})
        print(f"Reported observation #{observed['id']}. Review its evidence in Site Diary.")
        for file, kind, category in ((args.contract, "document", "contract"), (args.audio, "audio", "observation")):
            if file:
                with file.open("rb") as source:
                    upload = post(prefix + "uploads", files={"file": (file.name, source)},
                                  data={"kind": kind, "category": category})
                print(f"Uploaded {file.name} as source #{upload['id']}.")
        print("Open the site in the browser. Review the observation or transcribe the audio, "
              "then attach two distinct photos in Reports. Open the detected deviation to prepare a notice. "
              "Review source conflicts, evidence gaps and approval status before recording any human decision.")


if __name__ == "__main__":
    try:
        main()
    except httpx.HTTPStatusError as exc:
        raise SystemExit(f"API returned {exc.response.status_code}: {exc.response.json().get('detail', 'Request failed')}") from None

