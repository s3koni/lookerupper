#!/usr/bin/env python3
"""
enrich_linkedin.py
------------------
Pulls contacts + their linked company (account) from WireCRM, looks each
person up in Apollo's People Enrichment API using name + company, and writes
the matched LinkedIn profile URL back into a custom field on the WireCRM
contact record.

Requirements:
    pip install -r requirements.txt

Setup:
    1. Get your WireCRM API key: https://secure.wirecrm.com/profile
    2. Get your Apollo API key: https://app.apollo.io/#/settings/integrations/api
    3. Fill in WIRECRM_API_KEY and APOLLO_API_KEY below (or set as env vars)
    4. Run once with DRY_RUN = True to preview matches before writing anything
"""

import os
import sys
import time
import requests

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------

WIRECRM_API_KEY = os.environ.get("WIRECRM_API_KEY", "PASTE_YOUR_WIRECRM_KEY_HERE")
APOLLO_API_KEY = os.environ.get("APOLLO_API_KEY", "PASTE_YOUR_APOLLO_KEY_HERE")

WIRECRM_BASE = "https://wirecrm.com/api/v1"
APOLLO_ENRICH_URL = "https://api.apollo.io/api/v1/people/match"

# Name of the custom field on WireCRM contacts that should hold the LinkedIn URL.
# The script will look this field up by name. If it doesn't exist yet,
# create it once in WireCRM (Settings > Contacts > Custom fields) with this
# exact name, or edit LINKEDIN_FIELD_NAME to match an existing field.
LINKEDIN_FIELD_NAME = "LinkedIn URL"

# If True, nothing is written back to WireCRM -- just prints what it would do.
DRY_RUN = True

# Seconds to wait for Apollo rate limits
REQUEST_DELAY = 0.6

# ---------------------------------------------------------------------------


def wirecrm_headers():
    return {"Content-Type": "application/json", "X-API-KEY": WIRECRM_API_KEY}


def get_linkedin_field_id():
    """Find the custom field ID for LINKEDIN_FIELD_NAME on contacts."""
    resp = requests.get(f"{WIRECRM_BASE}/contacts/custom_fields", headers=wirecrm_headers())
    resp.raise_for_status()
    fields = resp.json()
    for f in fields:
        if f.get("name", "").strip().lower() == LINKEDIN_FIELD_NAME.strip().lower():
            return f["id"]
    print(f"ERROR: No custom field named '{LINKEDIN_FIELD_NAME}' found on contacts.")
    print("Create it in WireCRM first (Settings > Contacts > Custom fields), "
          "or change LINKEDIN_FIELD_NAME to match an existing one.")
    print("Fields found:", [f.get("name") for f in fields])
    sys.exit(1)


def get_all_contacts():
    """Fetch all contacts, paginating through results."""
    contacts = []
    offset = 0
    limit = 50
    while True:
        resp = requests.get(
            f"{WIRECRM_BASE}/contacts",
            headers=wirecrm_headers(),
            params={"limit": limit, "offset": offset},
        )
        resp.raise_for_status()
        batch = resp.json()
        if not batch:
            break
        contacts.extend(batch)
        if len(batch) < limit:
            break
        offset += limit
    return contacts


def get_account_name(account_id, accounts_cache):
    """Look up a company/account name by id, using a cache to avoid repeat calls."""
    if account_id in accounts_cache:
        return accounts_cache[account_id]
    resp = requests.get(f"{WIRECRM_BASE}/accounts/{account_id}", headers=wirecrm_headers())
    if resp.status_code != 200:
        accounts_cache[account_id] = None
        return None
    name = resp.json().get("name")
    accounts_cache[account_id] = name
    return name


def apollo_lookup(first_name, last_name, company_name):
    """Call Apollo's People Enrichment (match) endpoint."""
    payload = {
        "api_key": APOLLO_API_KEY,
        "first_name": first_name,
        "last_name": last_name,
        "organization_name": company_name,
    }
    resp = requests.post(APOLLO_ENRICH_URL, json=payload)
    if resp.status_code != 200:
        print(f"  Apollo error {resp.status_code}: {resp.text[:200]}")
        return None
    data = resp.json()
    person = data.get("person") or {}
    return person.get("linkedin_url")


def update_contact_linkedin(contact_id, field_id, linkedin_url):
    """PUT the LinkedIn URL into the contact's custom field."""
    payload = {"custom_fields": {str(field_id): linkedin_url}}
    resp = requests.put(
        f"{WIRECRM_BASE}/contacts/{contact_id}",
        headers=wirecrm_headers(),
        json=payload,
    )
    resp.raise_for_status()


def main():
    if "PASTE_YOUR" in WIRECRM_API_KEY or "PASTE_YOUR" in APOLLO_API_KEY:
        print("Set WIRECRM_API_KEY and APOLLO_API_KEY (env vars or in the script) before running.")
        sys.exit(1)

    field_id = get_linkedin_field_id()
    print(f"Using LinkedIn custom field id: {field_id}")

    contacts = get_all_contacts()
    print(f"Found {len(contacts)} contacts in WireCRM.")

    accounts_cache = {}
    matched, skipped, already_set = 0, 0, 0

    for c in contacts:
        contact_id = c.get("id")
        first_name = (c.get("firstname") or c.get("first_name") or "").strip()
        last_name = (c.get("lastname") or c.get("last_name") or "").strip()
        existing = (c.get("custom_fields") or {}).get(str(field_id))

        if existing:
            already_set += 1
            continue

        if not first_name or not last_name:
            skipped += 1
            continue

        account_id = c.get("account_id") or c.get("account")
        company_name = get_account_name(account_id, accounts_cache) if account_id else None

        if not company_name:
            skipped += 1
            continue

        print(f"Looking up: {first_name} {last_name} @ {company_name}")
        linkedin_url = apollo_lookup(first_name, last_name, company_name)
        time.sleep(REQUEST_DELAY)

        if not linkedin_url:
            print("  No match found.")
            skipped += 1
            continue

        print(f"  Found: {linkedin_url}")
        matched += 1

        if DRY_RUN:
            print(f"  [DRY RUN] Would update contact {contact_id} with this URL.")
        else:
            update_contact_linkedin(contact_id, field_id, linkedin_url)
            print(f"  Updated contact {contact_id} in WireCRM.")

    print("\n--- Summary ---")
    print(f"Already had LinkedIn URL: {already_set}")
    print(f"Matched via Apollo:       {matched}")
    print(f"Skipped / no match:       {skipped}")
    if DRY_RUN:
        print("\nThis was a DRY RUN -- no data was written. Set DRY_RUN = False to apply changes.")


if __name__ == "__main__":
    main()
