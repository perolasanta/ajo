# Paystack payments design

Implemented: delivery unit 1 (provider port and schema) is done — migration
`0049` adds `payment_provider_accounts`, `payment_collection_requests`, and
`payment_provider_events`, plus `payments.provider_event_id`,
`gross_amount_kobo`, `net_amount_kobo`, and `settled_on`; the collection
port and `FakeProvider` are in `domains/payments/providers.py` and the pure
Paystack signature/parsing adapter in `domains/payments/paystack.py`. The
design below is unchanged.

Implemented: unit 2 (webhook inbox) is done — `POST /webhooks/paystack`
verifies the HMAC-SHA512 signature on the raw body (secret from
`PAYSTACK_SECRET_KEY`; unset returns 503, bad/missing signature 401 with
nothing stored), stores each delivery idempotently in
`payment_provider_events`, resolves the cooperative by sub-account then
collection reference, and for a matched `charge.success` creates one pending
payment (channel `paystack`/`virtual_account`, recorded by the disabled
per-cooperative system user) linked to the event, reusing the existing
`payment_confirmation` notification. Unknown reference/sub-account is stored
`unmatched`, unsupported events `ignored`, duplicates return 200 with no new
rows, and amount mismatches stay pending with a visible `mismatch_reason`
(migration `0050`). Nothing posts to the ledger on a webhook; confirmation by
a different officer/treasurer remains the only path to posting.

Implemented: unit 3 (collection requests) is done — an officer/treasurer
creates a temporary pay-with-transfer account through the Paystack Charge
API (`POST /charge`, sub-account, reference derived from the collection
request id) via `POST /payments/collection-requests`; the request keeps the
24h expiry while Paystack caps the temporary account itself at 8 hours
(stored/returned separately as `provider_account_expires_at`). Pay details
and idempotency live on `payment_collection_requests` (migration `0051`,
statuses add `part_paid`/`failed`); a member without an email fails clearly
before any provider call. `PUT /payments/paystack/subaccount` (admin only,
audit logged) records the cooperative's sub-account code. The webhook links
the pending payment to the request and marks it `paid`/`part_paid`; amount
mismatches stay pending for a human. Fee gross-up remains unit 4 and
dedicated virtual accounts unit 3b.

Implemented: unit 3c (collection requests screen) is done — a frontend-only
"Collection requests" page next to Payments: officers/treasurers create a
request (member picker, existing purposes, loan picker for repayments, exact
naira-to-kobo conversion) and see the transfer pay details with a copy
button; admins/auditors read the list and detail (status badges, linked
pending payment) only. An admin-only box on the page records the Paystack
sub-account code via the unit 3 endpoint and shows only its last 4
characters after saving (no read endpoint exists yet). Hand-written typed
client calls are used until `gen:api` can run against a live backend. No
backend, route, role or API behaviour changed.

Implemented: unit 3d (expiry fix and member Telegram details) is done — the
adapter sends `account_expires_at` equal to the collection request expiry
(Paystack caps the temporary account at 8 hours and returns the earlier
time, which is stored); the API and screen show one expiry only, the
earlier of the two. After creation, pay details are queued once to the
member only (existing notification outbox/worker, Telegram channel, kind
`collection_pay_details`, notification id derived from the request id)
when the member has a linked chat in `member_telegram_links` (migration
`0052`; no member link existed before — staff `telegram_links` is
separate); otherwise the detail shows "Member not on Telegram". Staff
alerts never carry the details. Plan: unit 3e (member starts payment
from the bot, including member Telegram linking) and unit 3b (dedicated
permanent virtual accounts).

Implemented: unit 3e-1 (member Telegram linking) is done — an officer or
treasurer creates a single-use, hashed, 24-hour link code for a member
(`member_telegram_link_tokens`, migration `0053`, copying the staff
pattern; rate limited like the staff one, refused when already linked,
audit `member_telegram_link_created` without the code); the member sends
`/start CODE` to the bot, the `/start` handler links that chat in
`member_telegram_links` (unique per member and per chat), burns the code
and audits `member_telegram_linked`, with staff linking unchanged.
Officers/treasurers can read link status (never a chat id) and unlink
(audit `member_telegram_unlinked`) from the Telegram box in the Channels
tab of the member detail page. Linked members now receive unit 3d's
`collection_pay_details` message. Member starts payment from the bot
remains the rest of unit 3e; dedicated accounts remain unit 3b.

Implemented: unit 3e-2 (maker exclusion and Telegram deep link) is done —
the creator of a collection request counts as a maker of the payment it
produces, so the shared eligibility rules and the confirm/reject code
exclude that person from confirming, alerts, badges and actionable lists
(the no-eligible-confirmer warning still shows when no other officer or
treasurer exists); member link-code creation also returns a
`https://t.me/<bot>?start=<CODE>` deep link with Copy when
`TELEGRAM_BOT_USERNAME` is configured, and omits it when not.

Implemented: unit 3e-3 (member starts payment from Telegram) is done — a
linked member sends `/pay`, picks an existing purpose (loan repayment uses
their single disbursed/repaying loan), enters a naira amount (integer kobo,
no floats; ₦100 minimum, ₦5,000,000 maximum constant, at most 3 open and 10
requests per member per day), and confirms; draft state lives in
`member_telegram_pay_drafts` (migration `0055`, 10-minute expiry, replayed
Telegram update ids are no-ops). The request is created through the same
collection service with `created_by` NULL (no staff creator), so every
officer/treasurer is alerted and may confirm; the bot replies with the pay
details directly and no outbox pay-details message is queued. Unlinked
chats and members without an email on file are refused before any provider
call; provider errors show a short safe message.

Implemented: unit 3f (tell the member what happened) is done — a linked
member gets one Telegram message per outcome, queued in the same
transaction as the decision and never to staff chats: confirmed (amount
and purpose, credited), rejected (no reason, no staff names), or held
for review when the webhook amount mismatches (received amount only,
never the expected amount or mismatch reason; do not pay again). The
kinds `member_payment_confirmed`, `member_payment_rejected` and
`member_payment_held` follow the unit 3d member-kind pattern (not staff
`ACTION_SPECS` kinds, no recipient user, so no CHECK, summary, frontend
type or migration change and no staff badge). Idempotency is payment id
plus outcome, so replays queue no duplicate; no linked chat queues
nothing and the decision still succeeds; non-Paystack channels are
unchanged.

Status: design only, for owner/EXCO approval. Grounded in the current code:
`backend/app/domains/payments/{providers,service,cash_rules}.py`,
`backend/app/api/payments.py`, `backend/app/domains/ledger/chart.py`,
`backend/app/domains/notifications/{eligibility,outbox}.py`,
`backend/app/worker/outbox.py`, `backend/app/scheduler/{__main__,overdue_cash}.py`,
`backend/app/domains/audit/service.py` (`append_audit`), and tables `payments`,
`payment_action_idempotency`, `payment_receipt_counters`, `accounts`,
`journal_entries`, `journal_lines`, `notifications`, `audit_logs`,
`cooperative_policy_versions`, `bank_statement_imports/lines`. Decisions cited:
`docs/decisions.md` §2b, §2c, §7, §10, §1h.

## a. Goal and non-goals

Goal: let a member pay savings, shares, dues, or a loan repayment through
Paystack and have that payment land in the existing payments inbox as
`pending`, for confirmation by a different officer or treasurer (§2c).
Ajo records and enforces approvals; it never holds or moves money. Paystack
only reports payments; settlement goes to the cooperative's own bank account
(or its Paystack sub-account), never through Ajo. Non-goals: disbursements
or payouts via Paystack, Ajo holding balances/wallets, auto-confirmation,
replacing cash/bank-transfer recording, bank-feed reconciliation (§1h keeps
that out of scope), and virtual accounts in the first delivery (designed
for, not built).

## b. Provider-neutral interface

Extend `domains/payments/providers.py`, which today has a `PaymentProvider`
protocol (`provider_code`, `normalize_reference`) and only `ManualProvider`.
Add a collection port beside it, still in the service layer (no financial
logic in routers):

```python
class CollectionProvider(Protocol):
    provider_code: str  # "paystack"
    async def create_collection_channel(self, *, cooperative, member, purpose,
        amount_kobo, reference, metadata) -> CollectionChannel  # checkout URL or account details
    def verify_and_parse_webhook(self, *, raw_body: bytes, signature: str) -> ProviderEvent
    async def fetch_transaction(self, reference: str) -> ProviderTransaction
    async def list_settlements(self, *, since: date) -> list[ProviderSettlement]
```

`ProviderEvent`/`ProviderTransaction` are normalised dataclasses: provider
reference, status, gross/fee/net kobo (integers, never float), channel,
paid-at timestamp, raw-payload hash. `PaystackProvider` is the first
adapter; a virtual-account adapter later implements the same port, returning
account details from `create_collection_channel` instead of a checkout URL —
`payments.channel` already allows `paystack` and `virtual_account`
(migration `0029_payments_inbox.py`). HTTP calls to Paystack live only in
the adapter; the domain service consumes normalised events.

## c. Data model sketch

Existing `payments` already carries `channel`, `provider`,
`provider_reference`, `amount_kobo`, `fee_kobo`, `fee_bearer`
(`member|cooperative`, default `member`), `status`, `recorded_by`,
`confirmed_by`, `ledger_entry_id`, `idempotency_key`, `request_hash`.
New tables, all tenant-scoped exactly like `payments`: composite
`(cooperative_id, id)` primary key, composite foreign keys, forced RLS with
the standard `cooperative_isolation` policy
(`cooperative_id = app_current_cooperative_id()`), and access only inside
`app.core.db.transaction()` tenant context:

- `payment_provider_accounts` — one row per cooperative per provider:
  `provider`, `subaccount_code` (nullable), `settlement_bank_code`,
  `settlement_account_last4`, `status` (`pending|active|disabled`),
  `created_by`, timestamps. No secret keys stored here; keys stay in env.
- `payment_provider_events` — one row per webhook received:
  `provider`, `event_type`, `provider_reference`, `raw_payload_hash`
  (SHA-256 of the raw body), `payload` (jsonb, for replay/audit),
  `idempotency_key` = `provider:reference:event_type`, unique per
  cooperative; `signature_valid`, `processing_status`
  (`received|matched|unmatched|ignored|failed`), `payment_id` (nullable FK
  to `payments`), `received_at`, `processed_at`.
- `payment_collection_requests` — intent created before the member pays:
  `member_id`, `purpose`, `loan_id`, `expected_amount_kobo`, `reference`
  (unique per cooperative), `channel`, `expires_at`, `status`
  (`open|paid|expired|cancelled`), `payment_id` once matched. This is what
  makes matching deterministic instead of guessing from narration.
- Columns on `payments`: `provider_event_id` (FK), `gross_amount_kobo`,
  `net_amount_kobo`, `settled_on` (date, nullable). `amount_kobo` stays the
  amount credited to the member's purpose; fee fields already exist.

One schema tension to resolve in delivery: `payments.recorded_by` is
`NOT NULL` with an FK to `users`, and eligibility excludes the recorder
from confirming. A webhook has no staff recorder, so either a per-cooperative
system user records provider payments (then any officer/treasurer may
confirm), or `recorded_by` becomes nullable with a `recorded_via` marker.
Recommended: system user, no schema weakening (see open questions).

## d. Flow

1. Member (or officer on their behalf) starts a payment: service creates a
   `payment_collection_requests` row with a unique reference, then calls
   `create_collection_channel`; member pays on Paystack checkout.
2. Webhook arrives at a new router endpoint that does no financial logic:
   it passes raw body + signature to the adapter, which verifies the
   HMAC-SHA512 signature against the cooperative's Paystack secret before
   anything is trusted. Invalid signature: reject, log, audit, no rows
   beyond the event record marked invalid.
3. Valid event is stored in `payment_provider_events` idempotently
   (unique idempotency key; §7 payload-binding applies: same key, different
   payload hash → conflict, no financial change). Processing is
   at-least-once safe: duplicates return the original outcome.
4. The service matches the reference to an open collection request, checks
   amount and purpose, and creates a `pending` row in the existing
   payments inbox (`channel='paystack'`, `provider='paystack'`,
   `provider_reference`, fee fields populated). It enqueues the existing
   `payment_confirmation` action notification in the same tenant
   transaction (§10: generic text, link only, recorder excluded).
5. A different officer or treasurer confirms or rejects through the
   existing confirm path (`confirm_payment`/`_decide_payment` in
   `domains/payments/service.py`). Only then does
   `_post_confirmed_payment` post to the ledger (`journal_entries`/
   `journal_lines`, funding account `bank`, or via `post_repayment` for
   loan repayments) and issue the receipt number.

Automatic: channel creation, signature verification, event storage,
matching, pending-payment creation, notifications, expiry of stale
collection requests (scheduler job beside `overdue_cash`). Maker-checker,
unchanged: confirmation/rejection, rejection reason, recorder exclusion,
role rules (§2c), and all ledger posting. Nothing posts on webhook alone.

## e. Fees

Members bear Paystack fees by default. This is a per-cooperative policy
setting, `payment_fee_bearer` in `cooperative_policy_versions.settings`
(validated in `domains/policies/service.py` like `savings_backing_bps`),
changed only through the existing propose/approve flow with a second admin
approving (§2b); the value in force at payment time is snapshotted onto
`payments.fee_bearer`. Ledger treatment at confirmation, one journal entry:
debit `bank` the net settled amount; credit the purpose account
(`member_savings`, `member_shares`, `dues_income`, or the repayment split)
the credited amount; the fee is a separate line — debit a new
`payment_fees` expense account (added to `DEFAULT_CHART` in
`ledger/chart.py`) when the cooperative bears it, or, when the member bears
it, the member is credited gross-minus-fee only if that is the approved
policy, with the fee shown explicitly rather than netted silently. Member
statements and receipts show three lines: amount paid, Paystack fee, amount
credited. Exact gross-up vs net-credit behaviour is an open question;
whichever is chosen, fee lines are never hidden inside the purpose amount.

## f. Failure cases

- **Duplicate webhook:** unique event idempotency key; replay returns the
  stored outcome, creates nothing (§7).
- **Webhook before payment/record:** event stored as `unmatched`; a
  scheduler sweep re-matches against collection requests and, failing that,
  surfaces it in the payments inbox as an exception for officers — never
  auto-posted. `fetch_transaction` is the source of truth when in doubt.
- **Amount mismatch** (paid ≠ expected): payment created `pending` but
  flagged; confirmer sees expected vs received and must reject or accept
  with reason per policy (open question); no silent partial credit.
- **Unknown reference:** stored, alerted generically, no payment row until
  an officer matches it to a member/purpose manually.
- **Refund/chargeback:** reversal only, never edits: a reversing journal
  entry linked to the original, payment status annotated via a new event
  row; member balance corrections follow existing reversal rules. Who may
  approve a refund posting is an open question.
- **Settlement mismatch:** daily scheduler job calls `list_settlements`,
  compares settled net per reference to confirmed payments, stamps
  `settled_on`; mismatches queue for treasurer review, ledger untouched
  until a human decides. Bank-statement evidence (§1h) remains a second,
  independent check.
- **Paystack downtime:** checkout creation fails cleanly with retry;
  webhooks delayed are caught by the scheduler sweep polling
  `fetch_transaction` for open collection requests past a threshold;
  cash/bank-transfer paths are unaffected.

## g. Security

Webhook signature verified on the raw body before parsing is trusted;
constant-time comparison; endpoint reveals no failure detail (same posture
as the Telegram webhook, §11). Secrets (`PAYSTACK_SECRET_KEY`, webhook
secret — the same key for Paystack) live only in `/opt/ajo/.env` on the VPS
and the staging equivalent, loaded via `core/config.py` as `SecretStr`,
never in the database, code, logs, or alerts; per-cooperative sub-account
codes are identifiers, not secrets, and may be stored. Alerts reuse §10:
action kind plus link only — never names, amounts, or references. Every
state change writes `audit_logs` via `append_audit` (event received,
matched, payment created, confirmed/rejected, refund posted), with
summaries free of payload data and secrets. Raw payloads are retained for
replay but access is tenant-scoped under RLS like every other table.

## h. Test plan

Real-path integration tests in `backend/tests/integration/` beside
`test_payments_inbox.py`: HTTP webhook endpoint against a real database
under the restricted `ajo_app` role, proving RLS isolation between two
cooperatives; signature accept/reject; duplicate webhook replay; §7
key-reuse conflict; recorder-exclusion on confirm; ledger lines balanced
and fee lines correct for both fee bearers; amount-mismatch and
unknown-reference handling; settlement sweep with a fake adapter. Adapter
unit tests use recorded Paystack payloads with test signatures. Sandbox
smoke test on staging with Paystack test keys: create channel, pay with a
test card, receive webhook, confirm as a second user, verify receipt,
statement lines, and settlement listing; run before any production key is
configured.

## i. Open questions (recommended default first)

1. Who is `recorded_by` for webhook payments? Default: per-cooperative
   system user; any officer/treasurer may confirm.
2. Member-borne fee: gross-up (member pays amount + fee, credited in full)
   or net-credit? Default: gross-up, fee shown before payment.
3. One Paystack account with sub-accounts per cooperative, or each
   cooperative's own Paystack account? Default: sub-accounts under one
   platform account, settlement direct to each cooperative's bank.
4. Amount mismatch: reject-and-refund, or confirmer may accept with
   reason? Default: accept with reason only if overpaid; underpayment
   stays pending until topped up or rejected.
5. Refund/chargeback approval: treasurer-only, or admin second approval?
   Default: treasurer posts reversal, admin notified; chargebacks above a
   policy threshold need admin approval.
6. Member-initiated payments from Telegram/WhatsApp in v1, or officer-
   initiated links only? Default: officer/member web link first; chat
   channels after (decisions §2c follow-up mentions member-initiated).
7. Collection-request expiry window? Default: 24 hours, then reference is
   dead and a late payment becomes an unmatched exception.
8. Exit fees and other purposes beyond savings/shares/dues/repayment?
   Default: out of scope until EXCO approves the purpose list.

## j. Delivery plan

1. **Port + schema:** collection-provider protocol, `PaystackProvider`
   skeleton with signature verification, migrations for the three new
   tables and `payments` columns, RLS, system user. No behaviour change.
2. **Webhook inbox:** endpoint, idempotent event storage, matching to
   collection requests, pending payment creation, notifications, audit.
3. **Collection creation:** service + API to create a collection request
   and checkout channel; officer UI entry point in Payments.
4. **Fees + posting:** policy setting with approval flow, fee journal
   lines, receipt/statement lines, `payment_fees` chart account.
5. **Reconciliation sweep:** scheduler jobs for unmatched events, stale
   requests, settlement comparison; treasurer exception list.
6. **Hardening + staging smoke:** failure-case tests, runbook for keys and
   rotation in `/opt/ajo/.env`, sandbox smoke test, then production enable
   per cooperative behind `cooperative_modules`.
