# Database Schema Design for JonesHQ Finance

### Games

- `game_sessions` stores a play-through per player (`user_id`) and selected
  household (`family_id`), including the variant, mode, JSON game state,
  result, score, moves, duration, and timestamps. A non-null daily puzzle key
  is unique per household, player, game, variant and mode. A revision column
  prevents simultaneous game updates from silently overwriting each other.
- `families.game_reward_points` defaults to zero and allows 0–10 points.
  `reward_points.kind = 'game'` is distinct from chore approvals and manual
  bonuses. A unique `game_session_id` makes the award idempotent; the unique
  membership/day pair caps awards across games and variants. The ledger keeps
  the point entry if its linked game session is deleted. Downgrading Games
  preserves already-awarded balances by converting game credits to bonuses.

## Overview
This document summarizes the implemented SQLAlchemy schema for the Flask
application. The model modules and Flask-Migrate revision history are
authoritative; this guide is a domain-oriented reference rather than a
complete generated table catalog.

The application uses SQLite by default for local development and tests.
Production runs on PostgreSQL 17 (configured via `DATABASE_URL` or
`SQLALCHEMY_DATABASE_URI`); migrations must work on both backends. Most household domain records carry `family_id` and are queried through the
family-scoped helpers. A separate, optional `owner_id` controls within-family
privacy on supported records; see the application instructions and model code
for the exact models and inherited visibility rules. Service-wide and
account-owned records are not household financial data.

## Configuration and Personal Preferences

- `Settings` stores family-scoped functional rules and defaults, including payday,
  credit-card generation, expense workflow and the shared net-worth timeline start.
  Household owners edit each area independently; saving one never resets another.
- `User.preferences` is a nullable JSON object containing allowlisted
  dashboard and category/vendor display preferences, plus personal appearance. Reads and writes use only the
  authenticated user; members do not need household-settings permission.
- `User.default_account_id` remains the personal dashboard account. Submitted IDs
  must identify an active account visible to the current user and family.
- `appearance.palette` accepts `blue` (default), `graphite`, `green`, `pink`, `sky`
  or `purple`; `appearance.mode` accepts `light` (default), `dark` or `auto`.
  Both are saved atomically to `User.preferences`, with no new columns or migration.
  Signed-in pages use account appearance before paint; `jhq-theme` browser storage
  applies only to signed-out display mode and never overrides an account.
- Migration `f2a4c6e8b0d1` copies existing household display defaults to each attached
  user's initial preferences without altering financial rules. Legacy rows remain
  for downgrade compatibility but are no longer read or written by preference
  screens. New users receive application display defaults. Downgrading removes
  personal display choices and restores the original household defaults.

## Passkey Authentication

- `user_passkeys`: account-owned WebAuthn credentials (unique credential ID,
  public key, signature counter, display name, created/last-used timestamps).
  Credentials follow the user across household changes; they are not family data.
- `passkey_challenges`: hashed browser flow token, challenge bytes, purpose,
  optional bound user, five-minute expiry and login/registration context.
  Consumed once in the database; expired rows are removed when starting flows.
- `user_sessions.authentication_method`: persisted sign-in/confirmation method,
  used to distinguish a verified passkey session from password-only fallback.
- Migration `b9e4a7c1d6f2` adds these tables and column without changing financial
  records. User-account deletion explicitly removes credentials and challenges.

## Household Membership and Active Context

- `household_memberships` links a user to each household with a unique
  `(user_id, family_id)` pair. Role, Finance section access and member display
  name are stored on this association because they can differ by household.
- `User.family_id`, `role`, `member_name` and `allowed_sections` remain the
  compatibility/default-household fields. `active_household_id` in the signed
  session selects the current membership; `family_query()` and related helpers
  scope reads and writes to that household.
- Migration `f42b7a91c6d3` backfills one membership from each existing user's
  legacy household fields. Removing a membership or household preserves any
  other memberships and does not revoke sessions for users who retain access.
- Migration `c81d4e6f9a20` adds per-membership `allowed_modules` JSON grants
  and account-level `User.account_type` / nullable `guardian_id`. Existing
  accounts remain adults and existing memberships retain Finance access.
  The named self-referencing guardian foreign key restricts deleting a guardian
  until responsibility has been transferred or the managed accounts released.
- Module grants are independent of role, Finance sections and record privacy.
  Managed-child accounts cannot access Finance or household administration,
  regardless of grants or household role. See [access policy](ACCESS_POLICY.md).

## Household Forum

- `forum_categories`, `forum_topics`, `forum_posts`, `forum_attachments`,
  `forum_reactions` and `forum_notifications` belong to one household.
  Posts and topics retain nullable membership attribution after departure.
- Attachments are stored as binary data in the database; database backups
  include them. Reactions and in-app notifications are membership-specific.
  Migration `4ca8e12f9b31` adds the forum tables and indexes.
- Migration `91be0a73d426` adds per-post pins, mention-aware notifications and
  membership-linked `forum_mentions`; departing members' references are cleared.

## Household Calendar

- `calendar_events` is household-scoped. `creator_membership_id` references the
  creator's membership, not their legacy/default household; a nullable `SET NULL`
  foreign key lets shared events survive creator departure.
- `starts_on` / `ends_on` are inclusive London calendar dates. All-day events
  have no UTC timestamps; timed events also have UTC `starts_at` / `ends_at`,
  with a strict positive duration. The end date excludes an exact midnight end.
- Visibility is `shared` or `private`. Scoped query helpers include a private
  event only for its creator or that managed child's designated guardian in the
  same household. No owner override is applied.
- Independent `edit_policy` / `delete_policy` values are `creator`, `selected`
  or `household`; JSON member lists store selected membership IDs.
- Migration `d72e8a4c901b` creates only this table and its two lookup indexes.
  Household deletion removes every event. Account/membership deletion removes
  private events and detaches the creator from surviving shared events.

## Household Meal Planning

- `meals` stores household-shared names, ingredients, instructions, sources and archive
  status. It has no account owner and survives individual account deletion.
- `planned_meals` optionally references `meals.id` and carries its own explicit
  `family_id`, London calendar date, breakfast/lunch/dinner slot, independent
  title/description/source and planning notes. A nullable `creator_membership_id`
  references the active membership for added-by attribution (`SET NULL` on departure).
  Multiple rows per date/slot are intentional; there is no unique-slot constraint.
  The tenancy write guard rejects a meal reference from another household.
- Migration `e83f9b5d012c` creates only these two tables, their lookup indexes
  and the named slot constraint. Household deletion removes plans before meals.
- Follow-up migration `f94a0c6e123d` makes library selection nullable, adds the
  independent fields and creator FK, and copies existing same-household recipe
  details into plans. Historical creators are not guessed. Downgrade creates
  library entries to retain independent details (source appended to instructions).
  Its native SQLite column removal requires SQLite 3.35 or later.
- Calendar feeds read these source rows directly, not duplicated calendar events.
  Archiving meals preserves plans. Shared records have no per-event ACL;
  adults manage them and managed children can only view.

## Household Activities

- `activities` stores explicit `family_id`, title, description, comments, location,
  inclusive London dates and optional UTC start/end times. It uses the same
  midnight-end convention as manual calendar events.
- `recurrence` is `none` or `weekly`; weekly series require `repeat_until` (the
  inclusive last allowed start date). Occurrences are computed, not persisted.
  Whole-series edits affect past and future displays; there is no exception table.
- `status` is `pending`, `approved` or `rejected`. Creator/reviewer links reference
  household memberships with `SET NULL`; `reviewed_at` records the UTC review time.
  Adults create approved rows; children create pending suggestions regardless of
  submitted status. Scoped helpers hide unapproved suggestions from other children.
- `activity_attendees` stores its own explicit `family_id`, `activity_id` and
  `membership_id`, with a named unique activity/membership pair and cascading FKs.
  Visibility inherits the activity. The write guard rejects cross-household links.
  Membership/account removal deletes attendance, not the activity.
- Migration `a05b1d7f234e` creates only these two tables, named constraints and
  lookup indexes. Household deletion removes attendees before activities and
  memberships. Activities do not create duplicate `calendar_events`.

## Household Tasks

- `task_lists` carries explicit `family_id`, title, allowlisted icon/colour,
  immutable `personal`/`shared` visibility and a nullable creator-membership FK.
  Personal visibility is creator-only, plus a child's designated guardian within
  the same household. Shared lists survive creator departure; personal lists
  are removed by the membership/account deletion services.
- `household_tasks` carries explicit `family_id`, a required list FK, title,
  notes, checked priority (`low`/`medium`/`high`/`urgent`), optional London due
  date/time, completion flag and UTC completion timestamp. A due time requires a
  date; completed rows require a timestamp, reopened rows clear completion metadata.
- Creator, assignee and completer reference household memberships with `SET NULL`.
  The list FK uses `CASCADE`. Services explicitly delete personal tasks before
  lists and detach links from surviving shared work. Completion dates are retained
  if the completer leaves. The tenancy guard checks list and membership references.
- Scoped helpers apply list visibility to tasks; no `owner_id` is needed on
  either table. Migration `b16c2e8a345f` creates only these two tables, named CHECK
  constraints and lookup indexes. Calendar feeds read incomplete dated tasks
  directly; recurrence and task movement are not implemented.

## Household Rewards

Migration `c27d3f9b456a` adds five household-scoped tables only:

- `household_rewards`: title, description, checked 1–10,000 point cost, icon and
  availability. Pausing replaces destructive deletion.
- `reward_jobs`: nullable unique shared-task FK, child membership, title snapshot,
  1–1,000 points, open/submitted/approved/closed state, review actor/time/note.
  Task deletion detaches its FK and closes unapproved work, retaining earned history.
- `reward_requests`: nullable child/reward/reviewer FKs, title/cost snapshot,
  pending/approved/declined state and timestamps/note. A membership/request UUID
  unique constraint makes replayed submissions idempotent.
- `reward_points`: append-only service ledger, signed integer points, checked
  earned/reserved/returned kind, nullable job/request/member/actor references.
  Unique job and request/kind constraints prevent duplicate credits/debits.
  Spendable balance is SUM(points); pending requests already reserve their cost.
- `reward_goals`: one nullable membership FK per child's selected reward goal.
  Membership references use `SET NULL`; services explicitly detach before departure
  to prevent SQLite ID reuse inheriting records. No rewards cross households or
  link to Finance. Named constraints match the models for migration round trips.

Migration `d4b8f2a61c37` expands rewards:

- `families.rewards_defaults_seeded` and `household_memberships.rewards_participant`
  (adult opt-in; managed children always participate).
- `household_rewards`: category plus optional checked stock (0–1,000),
  cooldown days (1–365) and per-person limit with week/month/year/ever period.
- `reward_requests.fulfilled_at`/`fulfilled_by_membership_id` track handover;
  existing approved requests are backfilled as given.
- `reward_points`: new `bonus`/`deduction`/`milestone` kinds, optional
  recognition `category` and unique `unlock_id` for achievement bonuses.
- `reward_goals`: several goals per member, unique per member/reward.
- `reward_achievements`: editable per-household metric/threshold/bonus rules.
- `reward_achievement_unlocks`: one unlock per achievement/member with title/icon snapshot.
- `reward_chore_templates`: household chore library (title, notes, 1–1,000 points).
  Activity is derived from these tables; there is no separate event log.

## Core Financial Models

### 1. **Account** (accounts.py)
Represents bank accounts (Joint Account, Second Bank Account, etc.)
- `name`: Account name
- `account_type`: Joint, Personal, Savings
- `balance`: Current balance
- `is_active`: Whether account is active

**Relationships:**
- One-to-many with `Transaction`
- One-to-many with `Balance` (historical balances)

### 2. **Category** (categories.py)
Hierarchical budget categories matching your Excel "Head Budget" and "Sub Budget" structure
- `head_budget`: Main category (Family, General, Home, Income, etc.)
- `sub_budget`: Sub category (Hobbies/Interests, General Spending, etc.)
- `parent_id`: For hierarchical categories
- `category_type`: Income, Expense, Transfer

**Relationships:**
- Self-referential (parent/children categories)
- One-to-many with `Transaction`
- One-to-many with `Budget`
- One-to-many with `Vendor` (as default_category)

### 2a. **Vendor** (vendors.py)
Standardized vendor/merchant tracking for consistent transaction categorization
- `name`: Unique vendor name (indexed, e.g., "Tesco", "Amazon")
- `vendor_type`: Category of vendor (Grocery, Fuel, Restaurant, Online, Utility, etc.)
- `default_category_id`: Default category for transactions with this vendor
- `website`: Vendor's website URL
- `notes`: Additional information
- `is_active`: Whether vendor is active (allows deactivation without deletion)
- `created_at`, `updated_at`: Timestamps

**Relationships:**
- Many-to-one with `Category` (default category)
- One-to-many with `Transaction`

### 3. **Transaction** (transactions.py)
Main transaction table combining data from JOINTACCOUNT and SECONDBANKACCOUNT sheets
- `family_id`: Household security boundary
- `account_id`: Link to account
- `category_id`: Link to category (Head Budget + Sub Budget)
- `vendor_id`: Link to vendor/merchant (standardized names)
- `amount`: Transaction amount
- `transaction_date`: Date of transaction
- `description`: Transaction description
- `item`: Specific item/details (e.g., "Weekly shop" when vendor=Tesco)
- `assigned_to`: Person (Keiron, Emma, Ivy, etc.)
- `payment_type`: BACS, Direct Debit, Card Payment, Transfer
- `running_balance`: Balance after transaction
- `is_paid`: Payment status
- `is_fixed`, `is_forecasted`: Lock and forecast flags
- `credit_card_id`, `loan_id`: Optional related finance records
- `linked_transaction_id`: Paired account-to-account transfer
- `recurring_payment_id`: Source recurring payment, if generated
- `recurring_occurrence_date`: Scheduled date the generated row fulfils; stays fixed if the user moves the row's date
- `claim_group`, `reimbursement_group_id`: Expense reimbursement tracking
- `payday_period`: Assigned payday period
- `year_month`: For reporting (2026-01)
- `week_year`: For reporting (03-2026)
- `day_name`: Day of week
- `created_at`, `updated_at`: Audit timestamps

**Relationships:**
- Many-to-one with `Account`
- Many-to-one with `Category`
- Many-to-one with `Vendor` (optional)
- Many-to-one with `CreditCard` (optional)
- Many-to-one with `Loan` (optional)

## Credit Card Models

### 4. **CreditCard** (credit_cards.py)
From your CREDIT CARD HEADER sheet
- `family_id`, `owner_id`: Household boundary and optional within-family privacy
- `card_name`: Barclaycard, M&S, Natwest
- `annual_apr`: Annual interest rate %
- `monthly_apr`: Monthly interest rate %
- `min_payment_percent`: Minimum payment %
- `credit_limit`: Credit limit
- `set_payment`: Regular payment amount
- `statement_date`: Day of month for statement
- `current_balance`: Current balance (negative = owe money)
- `available_credit`: Available credit
- `is_active`: Active status

**Relationships:**
- One-to-many with `CreditCardTransaction`

The same module defines `CreditCardPromotion` for dated promotional APR offers.

### 5. **CreditCardTransaction** (credit_card_transactions.py)
From your CREDIT CARD TRANSACTIONS sheet
- `family_id`: Household security boundary
- `credit_card_id`: Which card
- `category_id`, `vendor_id`: Optional classification and vendor links
- `date`: Transaction date
- `head_budget`, `sub_budget`: Category
- `item`: Merchant
- `assigned_to`: Optional family member or custom assignment label (same names as bank transactions)
  - Available when adding/editing a card transaction; recurring entries retain the assignment.
  - Shown in the card transaction list. Existing transactions remain unassigned.
- `vendor_id`: Optional vendor; the add/edit form supports quick-add without leaving the page.
- `transaction_type`: Purchase, Payment, Interest, Rewards
- `amount`: Amount (negative for purchases, positive for payments)
- `balance`: Card balance after transaction
- `credit_available`: Available credit after transaction
- `bank_transaction_id`: Linked bank-side payment, when applicable
- `statement_id`, `linked_cc_transaction_id`: Statement and paired balance-transfer links
- `recurring_payment_id`: Source recurring payment for generated card charges
- `recurring_occurrence_date`: Scheduled date the generated charge fulfils; stays fixed if the user moves the charge's date
- `is_paid`, `is_fixed`: Reconciliation and regeneration controls
- `applied_apr`, `is_promotional_rate`: Interest audit fields
- `splits`: Optional `TransactionSplit` lines (purchases only)

### 5a. **TransactionSplit** (transaction_splits.py)
Divides one bank `Transaction` or card `CreditCardTransaction` into category lines.
- `family_id`: Household security boundary
- `transaction_id` / `credit_card_transaction_id`: Exactly one parent (check constraint `ck_transaction_splits_one_parent`); lines are deleted with the parent
- `category_id`: Line category
- `amount`: Signed like the parent; all lines sum to the parent amount
- `description`, `assigned_to`, `sort_order`: Per-line note, person and display order
- Plan items link to a line through `plan_items.transaction_split_id` (ON DELETE SET NULL)

The parent keeps its full amount, so balances are unaffected. Its `category_id` is the largest line's category.
Reports use `parent.category_lines` (from `models.transaction_splits.category_lines`), which returns the lines for a split
row and the row itself otherwise. Lines have no `owner_id`; they inherit visibility from their parent.
Transfers, card payments, loan, expense-claim, forecast and other system-managed rows cannot be split.

## Loan & Mortgage Models

### 6. **Loan** (loans.py)
From your LOANS HEADER sheet
- `name`: EE, JN Bank, Loft Loan, Creation, Zopa
- `loan_value`: Original loan amount
- `current_balance`: Current outstanding balance
- `annual_apr`, `monthly_apr`: Interest rates
- `monthly_payment`: Regular payment amount
- `calculated_payment`: Calculated vs actual
- `start_date`, `end_date`: Loan term
- `term_months`: Loan term in months
- `is_active`: Active status

**Relationships:**
- One-to-many with `LoanPayment`
- One-to-many with `Transaction` (for actual payments)

### 7. **LoanPayment** (loan_payments.py)
From your LOAN TRANSACTIONS sheet
- `loan_id`: Which loan
- `date`: Payment date
- `period`: Payment number
- `opening_balance`: Balance at start
- `payment_amount`: Payment made
- `interest_charge`: Interest portion
- `amount_paid_off`: Principal reduction
- `closing_balance`: Balance after payment
- `is_paid`: Payment status

### 8. **Mortgage** (mortgage.py)
Legacy-compatible mortgage record; current property workflows use mortgage products.
- `property_address`: Property address
- `principal`: Original mortgage amount
- `current_balance`: Current balance
- `interest_rate`: Annual interest rate %
- `fixed_payment`: Regular payment
- `optional_payment`: Extra payments
- `property_valuation`: Current property value
- `equity_amount`, `equity_percent`: Equity calculations
- `term_years`: Mortgage term

**Relationships:**
- One-to-many with `MortgagePayment`

### 9. **MortgagePayment** (mortgage_payments.py)
Monthly mortgage payment history
- `mortgage_id`: Which mortgage
- `date`: Payment date
- `mortgage_balance`: Balance
- `fixed_payment`, `optional_payment`: Payments
- `interest_charge`: Interest paid
- `equity_paid`: Principal paid
- `property_valuation`: Property value at time
- `equity_amount`, `equity_percent`: Equity tracking

`MortgageProduct` and `MortgageSnapshot` model product terms over time,
including current and future products, balances, and snapshots. Properties are
modeled separately in `property.py`.

## Vehicle & Fuel Models

### 10. **Vehicle** (vehicles.py)
From your FUEL LOG HEADER sheet
- `family_id`, `owner_id`: Household boundary and optional within-family privacy
- `name`: Vauxhall Zafira, Audi A6
- `make`, `model`, `year`: Vehicle identity
- `registration`: VRN (MV15LZJ, WF60RKA)
- `tank_size`: Fuel tank size in gallons
- `fuel_type`: Diesel, Petrol
- `refuel_threshold_pct`, `starting_mileage`, `fuel_account_id`: Forecasting and transaction settings
- `purchase_date`, `purchase_price`: Vehicle purchase information
- `is_active`: Active status

**Relationships:**
- One-to-many with `FuelRecord`
- One-to-many with `Trip`
- One-to-many with `TripTemplate`
- One-to-many with `TripSchedule`

### 11. **FuelRecord** (fuel.py)
From your FUEL LOG Table
- `family_id`: Household security boundary
- `vehicle_id`: Which vehicle
- `date`: Fill-up date
- `price_per_litre`: Fuel price (pence)
- `mileage`: Odometer reading
- `cost`: Total cost
- `gallons`: Gallons purchased
- `actual_miles`: Miles since last fill
- `actual_cumulative_miles`: Total tracked miles
- `mpg`: Calculated MPG
- `price_per_mile`: Cost per mile
- `last_fill_date`: Previous fill date
- `is_partial_fill`: Whether this record represents a partial fill
- `linked_transaction_id`: Related bank transaction, when present

**Relationships:**
- Many-to-one with `Vehicle`
- One-to-many with `Trip` (trips between fills)

### 12. **Trip** (trips.py)
From your CAR FUEL TRIPS sheet
- `vehicle_id`: Which vehicle
- `trip_status`: `actual`, `planned`, or `skipped`
- `schedule_id`, `scheduled_date`: Recurring routine and occurrence identity, when applicable
- `is_modified`: Routine occurrence changed for that day only; routine edits leave it untouched until reset
- `date`: Trip date
- `personal_miles`: Personal mileage
- `business_miles`: Business mileage
- `total_miles`: Total miles
- `cumulative_total_miles`: Running total
- `journey_description`: Daily Commute, GIRLS DANCING, etc.
- `approx_mpg`: Estimated MPG
- `trip_cost`: Estimated cost
- `fuel_log_entry_id`: Link to fuel fill

**Relationships:**
- Many-to-one with `Vehicle`
- Many-to-one with `FuelRecord` (optional)
- Many-to-one with `TripSchedule` (optional)

### **TripTemplate** (trip_template.py)
Reusable journey details for quickly logging individual trips or generating trips across a selected date range.
- `family_id`: Household security boundary
- `vehicle_id`: Vehicle used by the journey; visibility follows the vehicle
- `name`: Name shown when choosing a saved journey
- `trip_type`, `miles`, `journey_description`: Defaults copied into each newly logged trip

**Relationships:**
- Many-to-one with `Vehicle`

### **TripSchedule** (trip_schedule.py)
Persistent weekly or fortnightly routine. The trip log materializes planned occurrences through the routine's end date (inclusive), or for the next 90 days when no end date is set; completed trips remain actual records and skipped occurrences remain excluded from mileage and fuel forecasts.
- `family_id`, `vehicle_id`: Household boundary and vehicle visibility
- `name`, `trip_type`, `miles`, `journey_description`: Journey defaults
- `weekdays`, `frequency`: Selected days and weekly/fortnightly cadence
- `start_date`, `end_date`, `is_active`: Schedule bounds and pause/resume state
- Generation is bounded by the service-wide `SiteSettings.trip_planning_max_days`
  (default 1,800 days ahead) and `SiteSettings.trip_active_routine_limit` (default
  25 active, unexpired routines per household, including private vehicles).
  Site admins manage both under Service settings; lowering them preserves
  existing trips but blocks further generation until routines meet the limits.

**Relationships:**
- Many-to-one with `Vehicle`
- One-to-many with `Trip`

## Expense & Income Models

### 13. **Expense** (expenses.py)
From your WORK EXPENSES sheet
- `family_id`, `owner_id`: Household boundary and optional private visibility
- `date`: Expense date
- `description`: Tetrad, Garner Hotel, etc.
- `expense_type`: Fuel, Hotel, Food
- `credit_card_id`: Card used (optional)
- `account_id`: Direct-payment account, when applicable
- `credit_card_transaction_id`, `bank_transaction_id`: Linked payment records
- `covered_miles`: Business miles
- `rate_per_mile`: Mileage rate (£0.45)
- `total_cost`: Total expense
- `days`, `cumulative_miles_ytd`, `vehicle_registration`: Mileage claim data
- `claim_group`, `reimbursement_group_id`, `payday_period`: Claim grouping and period
- `income_id`: Payslip receiving a folded reimbursement
- `paid_for`, `submitted`, `reimbursed`: Status tracking

`ExpenseCalendarEntry` stores dated calendar items; `ExpenseReimbursementGroup`
selects whether a claim is paid as a separate transaction or folded into a
linked recurring-income payslip.

### 14. **Income** (income.py)
From your INCOME sheet - comprehensive payslip tracking
- `family_id`, `member_id`, `owner_id`: Household, linked member, and optional private visibility
- `pay_date`: Payment date
- `pay_frequency`, `bonus`, `student_loan`: Pay-period and pay inputs
- `tax_year`: Tax year (2022-2023)
- `gross_annual_income`, `gross_monthly_income`: Gross pay
- `employer_pension_percent`, `employee_pension_percent`: Pension rates
- `employer_pension_amount`, `employee_pension_amount`: Pension amounts
- `total_pension`: Total pension contribution
- `adjusted_monthly_income`, `adjusted_annual_income`: After pensions
- `tax_code`: Tax code
- `income_tax`, `national_insurance`: Deductions
- `avc`: Additional Voluntary Contributions
- `take_home`: Net pay
- `estimated_annual_take_home`: Estimated annual
- `deposit_account_id`, `transaction_id`, `recurring_income_id`: Linked records
- `expense_reimbursement_total`: Expenses folded into this payslip's deposit

`RecurringIncome` stores recurring pay-source schedules and calculation
settings. `IncomeChange` stores effective-dated salary, bonus, tax-code, and
pension changes for future forecasts.

## Childcare Models

### 15. **Childcare** (childcare.py)
The current workflow is based on children, activity types, dated activity
records, and monthly summaries:

- `Child`: Household child and default account/category/vendor settings
- `ChildActivityType`: Cost, provider, and weekly schedule for an activity
- `DailyChildcareActivity`: Whether an activity occurred, with optional cost override
- `MonthlyChildcareSummary`: Monthly total and linked account transaction

`ChildcareRecord` remains as a legacy-compatible record; it is not the primary
model used by the current childcare workflow.

### Legacy `ChildcareRecord`
- `date`: Date
- `child_name`: Michael, Emily, Ivy, Brian
- `service_type`: AM, PM1, PM2, Lunch, Breakfast Club, School Dinner
- `cost`: Cost for service
- `year_group`: Year 4, Nursery, etc.
- `provider`: Childcare provider

The same module also contains the current `Child`, `ChildActivityType`,
`DailyChildcareActivity`, and `MonthlyChildcareSummary` models used by the
childcare workflows.

## Pension & Net Worth Models

### 16. **Pension** (pensions.py)
Pension account header
- `family_id`, `member_id`, `owner_id`: Household, linked member, and optional private visibility
- `provider`: Peoples Pension, Aviva, Aegon, Scottish Widows
- `current_value`: Current value
- `contribution_rate`: Employee contribution %
- `employer_contribution`: Employer contribution %
- `retirement_age`, `monthly_contribution`, `projected_value_at_retirement`: Projection inputs/results
- `is_active`: Active status

**Relationships:**
- One-to-many with `PensionSnapshot`

### 17. **PensionSnapshot** (pension_snapshots.py)
From your PENSIONS sheet - monthly pension values
- `pension_id`: Which pension
- `review_date`: Snapshot date
- `value`: Value at date
- `growth_percent`: % growth since last snapshot
- `is_projection`, `scenario_name`, `growth_rate_used`: Distinguish scenario projections from actual values
- `notes`: Snapshot or projection notes

### 18. **NetWorth** (networth.py)
From your NETWORTH sheet
- `date`: Snapshot date
- `year_month`: Month identifier
- `is_active_month`: Active flag
- **Assets:**
  - `cash`, `savings`, `house_value`, `pensions_value`
  - `total_assets`
- **Liabilities:**
  - `credit_cards`, `loans`, `mortgage`
  - `total_liabilities`
- **Tracking:**
  - `net_worth`: Total net worth
  - `one_month_track`: % change from previous month
  - `three_month_track`: % change from 3 months ago

The current net-worth timeline is calculated by `NetWorthService`; it combines
account balances, pension values, credit-card and loan liabilities, and
property valuations/mortgage products for the selected date. `Property` and
`PropertyValuationSnapshot` hold property details and actual/projected values.

## Supporting Models

### 19. **Budget** (budgets.py)
Budget tracking per category
- `category_id`: Which category
- `amount`: Budget amount
- `period_start`, `period_end`: Budget period

**Relationships:**
- Many-to-one with `Category`

### 20. **PlannedTransaction** (planned.py)
Future planned transactions
- `category_id`: Category
- `amount`: Amount
- `planned_date`: When planned
- `is_recurring`: If recurring
- `frequency`: Frequency if recurring

### 21. **Balance** (balances.py)
Historical account balances
- `account_id`: Which account
- `balance`: Balance amount
- `balance_date`: Date of balance

### 22. **RecurringPayment** (recurring_payments.py)
Managed recurring bank-account or credit-card charges
- `family_id`: Family boundary
- `account_id` or `credit_card_id`: Exactly one charge destination; visibility follows the selected account or card owner
- `amount`, `frequency`, `start_date`, optional `end_date`: Charge rule
- `weekend_adjustment`: `none` (default), `next`, or `previous`; working-day adjustments exclude weekends and England & Wales bank holidays
- `horizon_years`: Per-recurring-payment forecast limit (1–5 years)
- `category_id`, `vendor_id`: Optional classification (category required for bank entries)
- `assigned_to`: Optional person or household label copied to generated bank and credit-card charges
- `payment_type`: Optional payment type copied to generated bank transactions
- `is_active`: Whether pending entries continue to be maintained

Generated pending entries reference the recurring payment from
`transactions.recurring_payment_id` or
`credit_card_transactions.recurring_payment_id`. Paid entries are retained when a
recurring payment changes or is cancelled. Entries are matched to schedule
occurrences by `recurring_occurrence_date`, so moving an entry's date never
causes the original occurrence to be regenerated.

### 23. **RecurringPaymentPriceChange** (recurring_payments.py)
Dated charge amounts for upgrades, downgrades, discounts and price increases
- `family_id`, `recurring_payment_id`: Household scope and parent recurring payment
- `amount`: New charge amount, stored as a negative expense
- `effective_date`: Applies to recurring payment charges on or after this date
- `note`: Optional plan or price-change description

One price change is allowed per recurring payment per effective date. Forecast
charges are previewed before a change is confirmed; paid and manually fixed
entries remain unchanged.

## Current Model and Table Inventory

This inventory is derived from the current SQLAlchemy models. It includes the
primary and supporting tables; model files remain authoritative for exact
columns, indexes, and constraints.

| Model module | Models / tables |
| --- | --- |
| `accounts.py` | `Account` / `accounts` |
| `balances.py` | `Balance` / `balances` |
| `categories.py` | `Category` / `categories` |
| `vendors.py` | `VendorType` / `vendor_types`, `Vendor` / `vendors` |
| `transactions.py` | `Transaction` / `transactions` |
| `credit_cards.py` | `CreditCard` / `credit_cards`, `CreditCardPromotion` / `credit_card_promotions` |
| `credit_card_transactions.py` | `CreditCardTransaction` / `credit_card_transactions` |
| `transaction_splits.py` | `TransactionSplit` / `transaction_splits` |
| `loans.py`, `loan_payments.py`, `loan_term_changes.py` | `Loan` / `loans`, `LoanPayment` / `loan_payments`, `LoanTermChange` / `loan_term_changes` |
| `mortgage.py`, `mortgage_payments.py` | `MortgageProduct` / `mortgage_products`, `Mortgage` / `mortgages`, `MortgageSnapshot` / `mortgage_snapshots`, `MortgagePayment` / `mortgage_payments` |
| `vehicles.py`, `fuel.py`, `trips.py` | `Vehicle` / `vehicles`, `FuelRecord` / `fuel_records`, `Trip` / `trips` |
| `expenses.py`, `expense_calendar.py`, `expense_reimbursement_group.py` | `Expense` / `expenses`, `ExpenseCalendarEntry` / `expense_calendar_entries`, `ExpenseReimbursementGroup` / `expense_reimbursement_groups` |
| `income.py`, `recurring_income.py`, `income_change.py` | `Income` / `income`, `RecurringIncome` / `recurring_income`, `IncomeChange` / `income_changes` |
| `childcare.py` | `Child` / `children`, `ChildActivityType` / `child_activity_types`, `DailyChildcareActivity` / `daily_childcare_activities`, `MonthlyChildcareSummary` / `monthly_childcare_summaries`, legacy `ChildcareRecord` / `childcare_records` |
| `pensions.py`, `pension_snapshots.py` | `Pension` / `pensions`, `PensionSnapshot` / `pension_snapshots` |
| `networth.py` | `NetWorth` / `net_worth` |
| `budgets.py`, `planned.py` | `Budget` / `budgets`, `PlannedTransaction` / `planned_transactions` |
| `recurring_payments.py` | `RecurringPayment` / `recurring_payments`, `RecurringPaymentPriceChange` / `recurring_payment_price_changes` |
| `property.py`, `property_valuation_snapshot.py` | `Property` / `properties`, `PropertyValuationSnapshot` / `property_valuation_snapshots` |
| `monthly_account_balance.py` | `MonthlyAccountBalance` / `monthly_account_balances` |
| `family.py` | `Family` / `families`, `HouseholdMembership` / `household_memberships`, `FamilyInvite` / `family_invites`, `HouseholdInvite` / `household_invites` |
| `users.py` | `User` / `users`, `UserSession` / `user_sessions`, `SecurityEvent` / `security_events`, `UserRecoveryCode` / `user_recovery_codes` |
| `passkeys.py` | `UserPasskey` / `user_passkeys`, `PasskeyChallenge` / `passkey_challenges` |
| `family_assignment_labels.py` | `FamilyAssignmentLabel` / `family_assignment_labels` |
| `plans.py` | `Plan` / `plans`, `PlanItem` / `plan_items` |
| `settings.py`, `tax_settings.py`, `site_settings.py` | `Settings` / `settings`, `TaxSettings` / `tax_settings`, `SiteSettings` / `site_settings` |

## Key Design Decisions

### 1. **Normalized Structure**
- Separate tables for different entity types rather than one large transaction table
- Relationships use foreign keys for referential integrity
- Categories use hierarchical structure (parent/child)

### 2. **Calculated vs Stored Fields**
Some fields like `running_balance`, `mpg`, `equity_percent` are stored rather than calculated on-the-fly for:
- Historical accuracy
- Performance
- Matching your Excel formulas

### 3. **Temporal Fields**
Fields like `year_month`, `week_year`, `day_name` are stored for easy filtering and reporting, matching your Excel structure.

### 4. **Status Tracking**
Boolean fields for status (`is_paid`, `is_active`, `submitted`, `reimbursed`) to track workflow states.

### 5. **Flexibility**
- `assigned_to` field allows tracking per-person expenses
- `description` and `item` fields separate for better categorization
- Optional foreign keys (nullable) for flexibility

## Historical Import Strategy

### Phase 1: Core Data
1. Create accounts
2. Import categories (matching your hierarchy)
3. Import basic transactions

### Phase 2: Credit & Debt
1. Import credit cards
2. Import credit card transactions
3. Import loans and loan payments
4. Import mortgage and payments

### Phase 3: Assets & Tracking
1. Import vehicles and fuel records
2. Import trips
3. Import expenses
4. Import childcare records

### Phase 4: Long-term Tracking
1. Import income history
2. Import pensions and snapshots
3. Import net worth snapshots

## Benefits Over Excel

1. **Data Integrity**: Foreign key constraints prevent orphaned records
2. **Scalability**: Database can handle millions of records
3. **Concurrent Access**: Multiple users can access simultaneously
4. **Advanced Queries**: Complex reporting with SQL/SQLAlchemy
5. **APIs**: Easy to build APIs for mobile apps
6. **Backups**: Automated database backups
7. **Validation**: Model-level validation before saving
8. **Relationships**: Automatic handling of related data

## Maintenance Notes

1. Update the relevant model module when changing a domain entity.
2. Generate and review a Flask-Migrate revision for schema changes.
3. Keep import and maintenance scripts under `scripts/`.
4. Add or update service logic before duplicating domain rules in routes.
5. Update this guide when a new domain or relationship changes the conceptual model.
