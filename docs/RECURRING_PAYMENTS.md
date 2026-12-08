# Recurring Payments

Recurring payments manage recurring expenses as reusable rules rather than
one-time batches. A rule can create pending charges for either a bank account
or a credit card.

Recurring payments and dated price changes are household-scoped. Submitted
account, card, category, vendor, and recurring payment IDs must be resolved
within the current family. A rule targets either a bank account or a credit
card, and its generated records use separate synchronization paths for those
destinations.

## Scheduling

Choose a first charge date, a frequency (weekly, every four weeks, monthly,
quarterly, or yearly), and an individual planning horizon from one to five
years. An optional end date can shorten that horizon. The application
maintains pending transactions only through the earlier of the selected
horizon or end date; it does not generate an unlimited series.

**Weekend & bank holiday handling** offers Keep scheduled date (the default),
Move to next working day, or Move to previous working day. Working days exclude
weekends and England & Wales bank holidays, using the same calendar as income
and loans. Each occurrence is calculated from the original first charge date
before adjustment, so moving one charge does not shift later charges.
The horizon and end date bound the original scheduled dates; an adjusted charge
may cross a month, year, or end-date boundary. Only adjusted dates today or
later are generated. Dated price changes apply to the adjusted transaction
date. Changing this option refreshes future unpaid, unfixed charges without
recreating occurrences already paid or manually fixed under another adjustment
option. Existing recurring payments retain their scheduled dates until the
option is changed.

## Updating and cancelling

Editing a rule refreshes its future pending entries to match the updated
schedule and amount. Entries already marked paid are never changed. Pausing a
rule stops it from creating new pending entries but leaves existing pending
entries in place; editing a paused rule can update matching pending charges but
does not add new ones. Cancelling removes the rule's remaining pending entries
and retains paid transaction history.

Open **Banking → Recurring Payments** to create or manage rules. The
transaction list also links to recurring payment management.

An optional **Assigned to** person or household label is copied to generated
bank and credit-card charges. An optional **Payment type** is available for
bank-account charges and is copied to their transactions. Editing these fields
refreshes unpaid, unfixed linked charges; paid and manually fixed charges retain
their details.
If a rule has no value for either field, existing transaction values for that
field are retained until a value is assigned on the rule.

Select a payment's row or name to open its detail page. **Upcoming** lists
unpaid linked charges dated today or later, earliest first. **History** lists
paid charges and overdue unpaid charges, latest first, including visible paid
charges from previous bank or card targets. These are existing linked
transactions, not an unlimited forecast. Generation follows the rule's
planning horizon and end date; pausing retains existing pending charges.

The default **By category** view groups payments by their assigned category and
shows each group's payment count and annualised current run rate. Payments
without a category appear under **Uncategorized**. Choose **List** for an
ungrouped view. The information icon beside the page title shows planning
horizon guidance as a tooltip on hover or keyboard focus.

Use **New** beside the vendor selector to quick-add and select a vendor without
leaving the recurring payment form or losing entered details.

## Cost and renewal review

The recurring payments list annualizes the current charge using its schedule
(52 weekly, 13 every four weeks, 12 monthly, 4 quarterly, or 1 yearly). This
run-rate estimate does not include future dated price changes and is not a
statement of actual spending.

When a paid linked charge differs from the current rule amount, the list shows
the most recently paid amount for comparison. Paid history is retained when a
rule is edited, so this can help identify a changed price without changing
historical entries.

The dashboard **Needs attention** queue includes the next scheduled charge
within your personal reminder window. It links to the rule for review; it does
not send an external notification or change the scheduled transaction.

## Dated price changes

Use **Change price** on a recurring payment to record an upgrade, downgrade,
annual increase, or temporary discount. Enter the new amount, the date it takes
effect, and the reason for the change, such as the new plan or discount. The
preview lists the forecast charges that will use the new amount before it is
saved. The effective date must be today or later so overdue pending entries are
not silently repriced.

For a temporary discount, add another dated change for the normal price when
the discount ends. The recurring payment edit form keeps the starting price
intact; use the dated price workflow for amount changes so the change is
recorded.

After confirmation, unpaid forecast charges dated on or after the effective
date are updated. For active recurring payments, missing forecast charges in
the planning horizon are included in the preview and generated using the dated
price. Paid charges and manually fixed charges are preserved. Paused recurring
payments update existing pending charges but do not generate new ones. Price
changes are retained as dated history on the recurring payment edit page, and
later changes supersede earlier ones from their own effective dates. Historical
changes without a recorded reason are labeled accordingly; new changes require
a reason. The detail, edit and change-price pages share the same price-history
component and stylesheet, with stacked history entries on phones and tables on
larger screens. The change-price page also uses before-and-after forecast
cards on phones.

If no charges are currently forecast for the effective date, the price change
can still be saved for future forecast generation. A single recurring payment
can have only one price change per effective date.
