#!/usr/bin/env python3
"""Write data-broker opt-out request emails from a broker list.

This script never sends anything. It only writes text files into an output
folder, plus an index.csv. Review the files, then send them yourself or use
each broker's opt-out web form (see the opt_out_url column in index.csv).

Usage:
  python3 generate.py --brokers path/to/brokers.yaml --profile profile.yaml
"""

import argparse
import csv
import datetime
import re
import sys
from pathlib import Path

import yaml

REQUIRED_FIELDS = ["first_name", "last_name", "email"]
# Only these optional fields are included, to share as little as possible.
# Date of birth is deliberately left out.
OPTIONAL_FIELDS = [
    ("city", "City"),
    ("state", "State"),
    ("zip_code", "ZIP code"),
    ("phone", "Phone"),
]
SUBJECT = "Request to delete my personal information"


def load_profile(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    profile = data.get("profile", data)
    missing = [k for k in REQUIRED_FIELDS if not str(profile.get(k) or "").strip()]
    if missing:
        sys.exit(f"Profile is missing required fields: {', '.join(missing)}")
    return profile


def load_brokers(path: Path) -> list:
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data.get("brokers", [])


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", value)


def build_body(broker: dict, profile: dict, date: str) -> str:
    full_name = f"{profile['first_name'].strip()} {profile['last_name'].strip()}"
    details = [f"Full name: {full_name}", f"Email: {profile['email'].strip()}"]
    for key, label in OPTIONAL_FIELDS:
        value = str(profile.get(key) or "").strip()
        if value:
            details.append(f"{label}: {value}")
    detail_lines = "\n".join(f"- {line}" for line in details)

    return f"""To the privacy team at {broker['name']},

I am writing to request that you delete all personal information you hold about me and stop selling or sharing it with third parties.

So that you can locate my records, my details are:
{detail_lines}

Please:
1. Delete all personal information about me from your databases, including any people-search or marketing lists.
2. Stop selling or sharing my personal information with third parties.
3. Confirm in writing once this is complete.

Please reply to {profile['email'].strip()}. Thank you.

{full_name}
{date}
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--brokers", required=True, type=Path, help="path to a brokers.yaml file")
    parser.add_argument("--profile", required=True, type=Path, help="your profile.yaml (keep it private)")
    parser.add_argument("--out", type=Path, default=Path("out"), help="output folder (default: out)")
    parser.add_argument("--region", action="append", default=[], help="only this region, e.g. us (repeatable)")
    parser.add_argument("--skip", action="append", default=[], help="broker id to skip (repeatable)")
    args = parser.parse_args()

    profile = load_profile(args.profile)
    brokers = load_brokers(args.brokers)
    today = datetime.date.today().isoformat()
    args.out.mkdir(parents=True, exist_ok=True)

    rows = []
    no_email = 0
    for broker in brokers:
        broker_id = str(broker.get("id") or "")
        if not broker_id or broker_id in args.skip:
            continue
        if args.region and broker.get("region") not in args.region:
            continue
        email = str(broker.get("email") or "").strip()
        if not email:
            no_email += 1
            continue

        filename = f"{safe_name(broker_id)}.txt"
        content = f"To: {email}\nSubject: {SUBJECT}\n\n" + build_body(broker, profile, today)
        (args.out / filename).write_text(content, encoding="utf-8")
        rows.append({
            "id": broker_id,
            "name": broker.get("name", ""),
            "email": email,
            "opt_out_url": broker.get("opt_out_url", "") or "",
            "region": broker.get("region", ""),
            "category": broker.get("category", ""),
            "file": filename,
        })

    with (args.out / "index.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["id"])
        writer.writeheader()
        writer.writerows(rows)

    web_forms = sum(1 for r in rows if r["opt_out_url"])
    print(f"Wrote {len(rows)} request files to {args.out}/")
    print(f"Skipped {no_email} brokers with no email address.")
    print(f"{web_forms} of these also list an opt-out web form (see index.csv).")
    print("Nothing was sent.")


if __name__ == "__main__":
    main()
