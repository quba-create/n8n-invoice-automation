# Invoice Automation Pipeline (n8n)

Three workflows that take an invoice from an email inbox all the way to the accountant — sorting, storage, reminders and the monthly handoff — without anyone filing anything by hand.

Built and run on my own Gmail account as a working proof of concept. **20 invoices processed end to end.**

## Why this exists

Small businesses lose time on the same loop every month: an invoice arrives by email, someone downloads it, drops it into the right monthly folder, tries to remember which ones are still missing, then sends the whole set to the accountant before the deadline. Each step is trivial. Together they eat hours, and they fail silently when someone forgets.

This pipeline removes the filing work and — the part that matters more — makes the missing pieces visible instead of forgotten.

## Stack

| Component | Role |
|---|---|
| **n8n** (self-hosted), timezone `Europe/Warsaw` | orchestration — triggers, branching, error paths |
| **Gmail API** | inbox trigger, attachment download, label management |
| **Google Drive API** | folder creation, file storage, sharing with the accountant |
| **Gmail labels as state** | `Invoices` → `Manual review` → `Processed` |

No database. Drive folders and Gmail labels carry the state — deliberately, so the whole thing stays inspectable and recoverable by hand if n8n goes down. State you can read in the Gmail UI beats state locked in a table nobody opens.

---

## Workflow 1 — Invoice intake and sorting

`workflows/01-invoice-intake-and-sorting.json`

**Trigger:** Gmail Trigger, polling every minute for new mail under the `Invoices` label, attachments downloaded.

```
Gmail Trigger (label: Invoices, every minute)
   │
Has attachment?
   ├── yes → upload to Drive root
   │           ↓
   │         set folderName = YYYY-MM
   │           ↓
   │         search Drive for that folder
   │           ↓
   │         folder exists?
   │           ├── yes → move file in → remove Invoices → add Processed
   │           └── no  → create folder → move file in → remove Invoices → add Processed
   │
   └── no  → remove Invoices → add Manual review
```

**Design notes**

**The month-rollover branch.** The naive version breaks on the first day of every month: the upload targets a `YYYY-MM` folder that doesn't exist yet and the invoice silently lands at the Drive root, outside the structure the accountant will be given. The existence check tests the **result of the Drive search** (`$json.id`) rather than a locally-set variable — testing a variable that's always populated would make the condition permanently true and the folder-creation branch unreachable.

**Both branches converge on the same label state.** Folder-found and folder-created paths each end at `remove Invoices → add Processed`. Getting that wrong means the first invoice of every month vanishes from the label system while the file itself is fine — the kind of failure nobody notices for three months.

**Node names describe what the condition actually tests.** The attachment gate is called `Has attachment?` because that's what it checks: the presence of binary data on the message, not a file type. Naming a node after an assumption it doesn't verify is how a reader ends up debugging the wrong thing.

**Messages without an attachment are surfaced, not swallowed.** An invoice pasted into the email body or hidden behind a download link can't be filed automatically. Rather than erroring or dropping it, the workflow labels it `Manual review` so it stays visible — and Workflow 2 counts it and reminds you before the handoff.

---

## Workflow 2 — Missing-invoice reminder

`workflows/02-missing-invoice-reminder.json`

**Trigger:** Schedule Trigger, the day before the accountant handoff.

1. Count messages under `Manual review` for the accounting period, filtered by receive date.
2. Resolve the Drive link for that month's folder.
3. Send one email with the count, the folder link, and a hard deadline.

**Design notes**

- **Zero pending means no email.** The Gmail node is set not to emit data on an empty result, so the chain stops there. Nobody needs a message telling them they have nothing to do.
- **One reminder, not one per invoice.** n8n runs downstream nodes once per input item, so an unguarded chain sends N identical emails for N pending invoices. The Drive lookup runs with *Execute Once*, collapsing the branch to a single item so the send fires exactly once regardless of the count. The pending total still comes out right — it's read from the Gmail node's full item list inside the message body.
- **Scoped to the accounting period.** The `Manual review` search is bounded by receive date to the month being closed, so invoices that arrive after the cutoff aren't counted against a period they don't belong to.

---

## Workflow 3 — Monthly handoff to the accountant

`workflows/03-monthly-accountant-handoff.json`

**Trigger:** Schedule Trigger, once a month at a fixed hour.

```
Schedule Trigger (monthly)
   ↓
set folderName = previous month (YYYY-MM)
   ↓
search Drive for that folder (requesting webViewLink)
   ↓
folder exists?
   ├── yes → share read-only with the accountant
   │           ↓
   │         email the link
   │           ↓
   │         re-label Manual review messages as Processed
   └── no  → no-op
```

**Design notes**

- **The existence check tests the Drive lookup result** (`$json.id`), not a locally-set variable. A variable that's always populated makes the condition permanently true, the empty-period branch dead code, and the share step crash on an undefined folder ID. A month with no invoices is a valid state, not a failure.
- **One Drive call, not two.** The folder search requests `webViewLink` in its field list, so the shareable URL comes back with the lookup instead of needing a second round-trip to the same API for the same folder.
- **Read-only sharing.** The accountant gets `reader`, not `writer`. No reason to grant more.
- **Timezone pinned in workflow settings.** Left to the instance default, a month-boundary trigger can resolve to the wrong month entirely — the folder name is derived from the trigger time.
- **Label cleanup runs after the email, not before.** If the send fails, the manual-review messages keep their label and stay visible instead of being marked done for a handoff that never happened.

---

## What this demonstrates

- Multi-step orchestration across two Google APIs with conditional branching
- Handling the edge cases that break naive automations: month rollover, empty periods, unsupported attachments, off-by-one date boundaries
- Understanding n8n's per-item execution model and constraining it where a single action is wanted
- Exception surfacing — the system reports what it *couldn't* do rather than failing quietly
- Using existing tooling (Gmail labels, Drive folders) as state instead of adding a database

## Honest scope

A proof of concept, not a product:

- Runs on my own inbox, 20 invoices processed
- The accountant recipient is a second address I control, used for testing
- Invoices arriving without an attachment need a human — by design, routed to `Manual review` and reported rather than silently dropped
- Sticky notes inside the workflows are in Polish

## Repository contents

```
README.md
sanitize_n8n.py                              pre-commit secret scrubber for n8n exports
workflows/
  01-invoice-intake-and-sorting.json
  02-missing-invoice-reminder.json
  03-monthly-accountant-handoff.json
screenshots/
```

## Running it yourself

1. Import the three workflows into n8n.
2. Reconnect credentials — every one in the exports is `REPLACE_WITH_YOUR_CREDENTIAL` (Gmail, Google Drive).
3. Replace the placeholders:
   - `REPLACE_WITH_YOUR_DRIVE_FOLDER_ID` — root folder for invoices
   - `REPLACE_WITH_LABEL_ID_INBOX_INVOICES`, `..._MANUAL_REVIEW`, `..._PROCESSED` — your Gmail label IDs
   - `REPLACE_WITH_YOUR_EMAIL`, `REPLACE_WITH_ACCOUNTANT_EMAIL`, `REPLACE_WITH_YOUR_NAME`
4. Check `settings.timezone` matches yours.
5. Activate 1, then 2, then 3.

Gmail label IDs aren't shown in the Gmail UI. Get them from the `users.labels.list` API endpoint, or read them off an n8n Gmail node after picking the label from its dropdown.

## About `sanitize_n8n.py`

n8n exports carry more than the workflow: credential IDs and names, webhook paths, Drive file IDs, Gmail label IDs, email addresses, and an instance fingerprint. This script strips them, then greps the output for anything that still looks like a secret and **exits non-zero if it finds something** — so a bad export fails loudly instead of getting committed.

```bash
python3 sanitize_n8n.py workflows/*.json --in-place
```

Add your own values to `SECRETS` at the top before the first run.
