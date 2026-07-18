# WireCRM LinkedIn Enrichment Script

This script enriches contacts in WireCRM with LinkedIn profile URLs. It pulls
each contact and their linked company from WireCRM, looks the person up in
Apollo's People Enrichment API using their name and company, and writes the
matched LinkedIn URL back into a custom field on the contact record.

## What it does

1. Looks up the custom field on WireCRM contacts named `LinkedIn URL`
   (configurable).
2. Fetches all contacts from WireCRM, paginating automatically.
3. For each contact, looks up their linked company name via the `accounts`
   endpoint (cached so each company is only fetched once).
4. Sends first name, last name, and company name to Apollo's `people/match`
   endpoint.
5. If Apollo returns a LinkedIn URL, writes it back into the contact's
   custom field in WireCRM.
6. Skips contacts that already have a LinkedIn URL set, and contacts missing
   a first/last name or a linked company.

## Requirements

- Python 3.8 or later
- The `requests` library: `pip install requests`
- A WireCRM API key: available at https://secure.wirecrm.com/profile
- An Apollo API key: available at
  https://app.apollo.io/#/settings/integrations/api
- An Apollo plan with enough enrichment credits to cover your contact count

## Setup

1. Download `enrich_linkedin.py` to a folder on your computer.

2. In WireCRM, create a custom field on contacts named `LinkedIn URL`
   (Settings > Contacts > Custom fields), unless one already exists. If you
   use a different name, update `LINKEDIN_FIELD_NAME` near the top of the
   script to match it.

3. Set your API keys as environment variables so they are not hardcoded in
   the file:

   On Mac or Linux:
   ```
   export WIRECRM_API_KEY="your_wirecrm_key"
   export APOLLO_API_KEY="your_apollo_key"
   ```

   On Windows (Command Prompt):
   ```
   set WIRECRM_API_KEY=your_wirecrm_key
   set APOLLO_API_KEY=your_apollo_key
   ```

   Alternatively, paste the keys directly into the `WIRECRM_API_KEY` and
   `APOLLO_API_KEY` variables at the top of the script.

4. Install the dependency:
   ```
   pip install requests
   ```

## Running the script

The script defaults to a dry run, which prints what it would do without
writing anything to WireCRM. Run it once this way first:

```
python3 enrich_linkedin.py
```

Review the output. Once you are satisfied with the matches, open the script,
set `DRY_RUN = False`, and run it again to write the LinkedIn URLs back into
WireCRM:

```
python3 enrich_linkedin.py
```

## Configuration reference

All configuration lives near the top of the script:

| Variable              | Purpose                                                        |
|-----------------------|------------------------------------------------------------------|
| `WIRECRM_API_KEY`     | Your WireCRM API key                                            |
| `APOLLO_API_KEY`      | Your Apollo API key                                              |
| `LINKEDIN_FIELD_NAME` | Name of the WireCRM custom field to write the LinkedIn URL into |
| `DRY_RUN`             | `True` to preview only, `False` to write changes                |
| `REQUEST_DELAY`       | Seconds to wait between Apollo API calls                        |

## Adjusting field names for your account

WireCRM accounts can differ slightly in how contact fields are named. If the
script errors while reading `firstname`, `lastname`, or the linked company
ID, fetch one sample contact record from the API and check the actual field
names, then update these lines in `main()`:

```python
first_name = (c.get("firstname") or c.get("first_name") or "").strip()
last_name = (c.get("lastname") or c.get("last_name") or "").strip()
account_id = c.get("account_id") or c.get("account")
```

## Extending the script to pull phone numbers and email addresses

Apollo's `people/match` endpoint can return phone numbers and email
addresses in the same response used for LinkedIn URLs, so no extra API call
is needed. The changes below cover both.

### 1. Request the additional data from Apollo

Apollo only returns verified phone numbers and emails if you ask for them
explicitly in the request. Update the payload in `apollo_lookup()`:

```python
def apollo_lookup(first_name, last_name, company_name):
    payload = {
        "api_key": APOLLO_API_KEY,
        "first_name": first_name,
        "last_name": last_name,
        "organization_name": company_name,
        "reveal_personal_emails": True,
        "reveal_phone_number": True,
    }
    resp = requests.post(APOLLO_ENRICH_URL, json=payload)
    if resp.status_code != 200:
        print(f"  Apollo error {resp.status_code}: {resp.text[:200]}")
        return None
    data = resp.json()
    person = data.get("person") or {}
    return {
        "linkedin_url": person.get("linkedin_url"),
        "email": person.get("email"),
        "phone": (person.get("phone_numbers") or [{}])[0].get("sanitized_number"),
    }
```

Note: revealing phone numbers through Apollo may trigger a separate async
webhook flow on some plans rather than an inline response. Check your
Apollo plan's documentation for phone number reveal behavior before relying
on it.

### 2. Add custom fields in WireCRM for email and phone

Create two more custom fields on contacts, for example `Email (Enriched)`
and `Phone (Enriched)`, and look up their IDs the same way the script
already does for LinkedIn:

```python
def get_field_id(field_name):
    resp = requests.get(f"{WIRECRM_BASE}/contacts/custom_fields", headers=wirecrm_headers())
    resp.raise_for_status()
    fields = resp.json()
    for f in fields:
        if f.get("name", "").strip().lower() == field_name.strip().lower():
            return f["id"]
    print(f"ERROR: No custom field named '{field_name}' found on contacts.")
    sys.exit(1)
```

Call this once for each field name you need:

```python
linkedin_field_id = get_field_id(LINKEDIN_FIELD_NAME)
email_field_id = get_field_id(EMAIL_FIELD_NAME)
phone_field_id = get_field_id(PHONE_FIELD_NAME)
```

### 3. Write all three fields back in one update

Update `update_contact_linkedin()` into a more general update function:

```python
def update_contact_fields(contact_id, field_values):
    """field_values is a dict of {field_id: value}."""
    payload = {"custom_fields": {str(k): v for k, v in field_values.items() if v}}
    if not payload["custom_fields"]:
        return
    resp = requests.put(
        f"{WIRECRM_BASE}/contacts/{contact_id}",
        headers=wirecrm_headers(),
        json=payload,
    )
    resp.raise_for_status()
```

Then in the main loop, use the dictionary Apollo now returns:

```python
result = apollo_lookup(first_name, last_name, company_name)

if not result or not any(result.values()):
    print("  No match found.")
    skipped += 1
    continue

print(f"  Found: {result}")

if DRY_RUN:
    print(f"  [DRY RUN] Would update contact {contact_id} with {result}")
else:
    update_contact_fields(contact_id, {
        linkedin_field_id: result["linkedin_url"],
        email_field_id: result["email"],
        phone_field_id: result["phone"],
    })
```

### A note on cost and compliance

Revealing personal emails and phone numbers through Apollo consumes
additional credits beyond a plain LinkedIn URL match, often at a higher
rate. Confirm your plan's credit cost for phone and email reveals before
running this against your full contact list. Also check your organization's
data privacy policy and any applicable regulations (such as GDPR or CCPA)
before storing personal phone numbers and email addresses obtained through a
third party enrichment service in your CRM.

## Troubleshooting

- **401 or 403 errors from WireCRM**: check that the API key is correct and
  passed in the `X-API-KEY` header.
- **Apollo returns no match for someone you know is on LinkedIn**: Apollo's
  match quality depends on having an accurate company name; try passing a
  company domain instead of a name if matches are inconsistent.
- **HTTP 429 from either API**: you have hit a rate limit. Increase
  `REQUEST_DELAY` or add retry logic with backoff.
- **Field not found errors**: the custom field name in the script does not
  exactly match the name configured in WireCRM. Names are matched
  case-insensitively but must otherwise match exactly.
