# Transaction Editing

## Overview

The bank transaction list, forms, and actions are implemented in
`blueprints/finance/finance/transactions/routes.py`. Request parsing and redirects stay in the
blueprint; reusable transaction operations live in
`services/finance/transaction_service.py`.

## Current Routes

| Route | Methods | Purpose |
| --- | --- | --- |
| `/finance/transactions` | GET | List, filter, and review bank transactions |
| `/finance/transactions/create` | GET, POST | Create one or recurring transaction records |
| `/finance/transactions/<id>/edit` | GET, POST | Edit a transaction and synchronize linked records |
| `/finance/transactions/<id>/delete` | POST | Delete a transaction and handle linked records |
| `/finance/transactions/<id>/toggle_paid` | POST | Toggle paid status and synchronize applicable links |
| `/finance/transactions/<id>/toggle_fixed` | POST | Lock or unlock a transaction |
| `/finance/transactions/bulk-edit` | POST | Edit supported fields on selected records |
| `/finance/transactions/bulk-delete` | POST | Delete selected records and handle linked records |
| `/finance/transactions/transfer` | GET, POST | Create paired account-transfer transactions |
| `/finance/transactions/save-filter-preference` | POST | Save the user's filter-panel preference |
| `/finance/transactions/consolidated` | GET | Review bank, card, and loan activity together |

The recurring-payment management routes are also part of the transactions blueprint;
see [Recurring Payments](RECURRING_PAYMENTS.md).

## Weekend and bank holiday handling

When creating a single transaction or a recurring batch, choose Keep scheduled
date (default), Move to next working day, or Move to previous working day.
Working days exclude weekends and England & Wales bank holidays. Each batch
occurrence is calculated from the original date, then adjusted independently;
moving a charge across a month or year boundary does not shift the recurrence.
Calendar fields are recalculated from the adjusted date when it moves, even if
the form auto-filled them from the original date. A manual payday-period override
is still respected. This is a creation-time option, not a stored rule for
individual transactions; existing transactions are not moved automatically.
Recurring payments save the option for future generation and editing.

## Balance and Linked Records

The transaction list's Running column shows the balance of that account after
each transaction, including earlier paid and pending entries hidden by filters
or pagination. Balances follow transaction date, using transaction ID to break
same-day ties. Newest first reverses the row order without changing any row's
balance.

The account balance helper recalculates an account from its transaction
amounts. In this application, positive amounts increase the account balance
and negative amounts decrease it. Transaction services and routes call the
helper after changes, including when an edit moves a record between accounts.
This is explicit service/route behavior; it is not implemented by the
`after_insert` / `after_update` / `after_delete` listeners described in older
versions of this document.

An edit or delete can also affect linked records:

- A linked credit-card payment is synchronized through `CreditCardService`.
- A linked loan payment or expense may have status or link fields updated.
- A transfer has a paired transaction whose account balance must also be
  recalculated.
- Paid-status changes can update the linked card/loan payment, transfer, or
  expense state where that relationship applies.

These links are maintained by the domain services. Do not assume that setting a
foreign key alone performs the full synchronization or that database cascades
cover every workflow.

### Deleting

Single and bulk delete share `TransactionService._delete_with_links()`:

- Both legs of a transfer are deleted, even if only one leg was selected, and
  both accounts are recalculated.
- A linked credit-card payment is deleted and its card recalculated.
- Every other household record that points at a deleted transaction (expense,
  loan payment, income, fuel record, plan item, mortgage snapshot, childcare
  summary) is unlinked, not deleted. This includes other members' private
  records, because a remaining reference would block the delete on PostgreSQL.

## Household Isolation

Routes and services resolve transaction IDs with household-scoped helpers and
validate submitted account/category/vendor IDs against the active family.
Service-created transactions set `family_id` explicitly. The tenancy guard
checks new or changed foreign keys as a backstop; it does not replace scoped
lookups.

## Editing Workflow

1. Use the transaction list filters to locate a record, or choose the create
   action.
2. Edit the transaction using the form; linked domain records are handled by
   the service workflow.
3. Use paid/fixed toggles to change reconciliation state or protect a forecast
   from regeneration.
4. For batches, use bulk edit/delete. Transfers should be created through the
   paired-transfer workflow rather than by independently editing one side.

The list's edit and plan-link modals submit to URLs generated by Flask, so they
continue to work under the Finance prefix and when the application is mounted
under a URL prefix.

Database amount, date, and relationship fields are defined by
`models/finance/transactions.py`. See [Integrated Transactions](INTEGRATED_TRANSACTIONS.md)
for linked-domain behavior and [Database Schema](DATABASE_SCHEMA.md) for the
current model inventory.
