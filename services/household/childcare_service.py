"""
Childcare Service
=================
Daily activity tracking and monthly cost aggregation for childcare expenses.

Data model
----------
  Child              — a child with configured activity types and a transaction day.
  ChildActivityType  — a recurring activity (e.g. "After-school club") with a per-day cost
                       and a weekly schedule (which days it occurs).
  DailyChildcareActivity — one row per (date, child, activity_type), recording whether
                            the activity occurred and the actual cost (defaulting to the
                            activity type's base cost).
  MonthlyChildcareSummary — aggregate for (year_month, child_id) linked to a transaction.

Month population strategies
---------------------------
  apply_templates_to_month() — apply each ChildActivityType's weekly schedule to every
                                day in the month (fast bulk setup).
  copy_previous_month()      — copy the previous month's occurred activities by day offset.
  bulk_update_week()         — set activities for a specific week from a config dict.

Transaction creation
--------------------
``create_monthly_transaction()`` sums all occurred activities for a child in a month and
creates a negative bank Transaction on the child's configured transaction_day.  A
MonthlyChildcareSummary is created or updated to link the two.

Primary entry points
--------------------
  get_monthly_calendar()          — calendar grid data for rendering
  update_daily_activity()         — mark an activity as occurred/not occurred
  create_monthly_transaction()    — generate month-end payment transaction
  apply_templates_to_month()      — populate a month from weekly templates
  copy_previous_month()           — copy previous month's pattern
  get_annual_costs()              — annual totals by child

Daily activity writes validate both parent records against the current family
and require the activity type to belong to the selected child.
"""
from models.childcare import Child, ChildActivityType, DailyChildcareActivity, MonthlyChildcareSummary
from models.transactions import Transaction
from models.categories import Category
from models.accounts import Account
from services.finance.payday_service import PaydayService
from extensions import db
from datetime import datetime, date, timedelta
from decimal import Decimal
from calendar import monthrange
from utils import db_helpers
from utils.db_helpers import family_query, family_get, family_get_or_404


class ChildcareService:
    """
    Daily childcare activity tracking and monthly cost aggregation.

    Activity costs: the actual_cost property on DailyChildcareActivity returns
    cost_override if set, otherwise falls back to the activity_type's base cost.
    """

    @staticmethod
    def create_child(data):
        name = data.get('name')
        if family_query(Child).filter_by(name=name).first():
            return None
        category_id = int(data['category_id']) if data.get('category_id') else None
        vendor_id = int(data['vendor_id']) if data.get('vendor_id') else None
        if category_id is not None and not family_get(Category, category_id):
            raise ValueError('Invalid category selected')
        if vendor_id is not None:
            from models.vendors import Vendor
            if not family_get(Vendor, vendor_id):
                raise ValueError('Invalid vendor selected')
        transaction_day = int(data.get('transaction_day') or 28)
        if not 1 <= transaction_day <= 28:
            transaction_day = 28
        child = Child(
            family_id=db_helpers.get_family_id(),
            name=name,
            year_group=data.get('year_group'),
            transaction_day=transaction_day,
            category_id=category_id,
            vendor_id=vendor_id,
        )
        db.session.add(child)
        db.session.commit()
        return child

    @staticmethod
    def update_child(child_id, data):
        child = family_get_or_404(Child, child_id)
        category_id = int(data['category_id']) if data.get('category_id') else None
        vendor_id = int(data['vendor_id']) if data.get('vendor_id') else None
        if category_id is not None and not family_get(Category, category_id):
            raise ValueError('Invalid category selected')
        if vendor_id is not None:
            from models.vendors import Vendor
            if not family_get(Vendor, vendor_id):
                raise ValueError('Invalid vendor selected')
        child.name = data.get('name', child.name)
        child.year_group = data.get('year_group', child.year_group)
        child.is_active = data.get('is_active') == 'on'
        if data.get('transaction_day'):
            transaction_day = int(data['transaction_day'])
            if 1 <= transaction_day <= 28:
                child.transaction_day = transaction_day
        child.category_id = category_id
        child.vendor_id = vendor_id
        db.session.commit()
        return child

    @staticmethod
    def delete_child(child_id):
        child = family_get_or_404(Child, child_id)
        name = child.name
        db.session.delete(child)
        db.session.commit()
        return name

    @staticmethod
    def create_activity_type(child_id, data):
        activity_type = ChildActivityType(
            family_id=db_helpers.get_family_id(),
            child_id=child_id,
            name=data.get('name'),
            cost=Decimal(data.get('cost')),
            provider=data.get('provider'),
            occurs_monday=data.get('occurs_monday') == 'on',
            occurs_tuesday=data.get('occurs_tuesday') == 'on',
            occurs_wednesday=data.get('occurs_wednesday') == 'on',
            occurs_thursday=data.get('occurs_thursday') == 'on',
            occurs_friday=data.get('occurs_friday') == 'on',
            occurs_saturday=data.get('occurs_saturday') == 'on',
            occurs_sunday=data.get('occurs_sunday') == 'on',
        )
        db.session.add(activity_type)
        db.session.commit()
        return activity_type

    @staticmethod
    def update_activity_type(activity_type_id, data):
        activity_type = family_get_or_404(ChildActivityType, activity_type_id)
        activity_type.name = data.get('name', activity_type.name)
        if data.get('cost') is not None:
            activity_type.cost = Decimal(data['cost'])
        activity_type.provider = data.get('provider', activity_type.provider)
        activity_type.is_active = data.get('is_active') == 'on'
        for weekday in (
            'monday', 'tuesday', 'wednesday', 'thursday',
            'friday', 'saturday', 'sunday'
        ):
            setattr(activity_type, f'occurs_{weekday}', data.get(f'occurs_{weekday}') == 'on')
        db.session.commit()
        return activity_type

    @staticmethod
    def delete_activity_type(activity_type_id):
        activity_type = family_get_or_404(ChildActivityType, activity_type_id)
        name = activity_type.name
        db.session.delete(activity_type)
        db.session.commit()
        return name

    @staticmethod
    def update_monthly_transaction(transaction_id, child_id, new_amount):
        transaction = family_get(Transaction, transaction_id)
        if not transaction:
            return None
        transaction.amount = -new_amount
        summary = family_query(MonthlyChildcareSummary).filter_by(
            transaction_id=transaction_id,
            child_id=child_id,
        ).first()
        if summary:
            summary.total_cost = new_amount
            year, month = (int(part) for part in summary.year_month.split('-'))
            ChildcareService._sync_activity_splits(transaction, summary.child, year, month)
        db.session.commit()
        return new_amount

    @staticmethod
    def _occurred_activities(year, month, child_id):
        return family_query(DailyChildcareActivity).filter(
            DailyChildcareActivity.date >= date(year, month, 1),
            DailyChildcareActivity.date <= date(year, month, monthrange(year, month)[1]),
            DailyChildcareActivity.child_id == child_id,
            DailyChildcareActivity.occurred == True
        ).all()

    @staticmethod
    def _sync_activity_splits(transaction, child, year, month):
        """Split a child's monthly transaction into one line per club/activity.

        A month with a single activity, or a total that no longer matches the
        activities, stays as one unsplit line.
        """
        from services.finance.transaction_split_service import TransactionSplitService

        groups = {}
        for activity in ChildcareService._occurred_activities(year, month, child.id):
            activity_type = activity.activity_type
            group = groups.setdefault(activity.activity_type_id, {
                'type': activity_type, 'days': 0, 'total': Decimal('0'),
            })
            group['days'] += 1
            group['total'] += Decimal(str(activity.actual_cost))
        ordered = sorted(groups.values(), key=lambda group: (
            group['type'].sort_order or 0, group['type'].name or '',
        ))
        lines = []
        for group in ordered:
            label = group['type'].name or 'Childcare'
            if group['type'].provider:
                label = f"{label} - {group['type'].provider}"
            days = group['days']
            lines.append((
                transaction.category_id, group['total'],
                f"{label} ({days} day{'s' if days != 1 else ''})", child.name,
            ))
        TransactionSplitService.set_system_splits(transaction, lines)

    @staticmethod
    def set_default_account(child_id, account_id):
        child = family_get(Child, child_id)
        account = family_get(Account, account_id) if account_id is not None else None
        if not child or not account:
            return False
        child.default_account_id = account_id
        db.session.commit()
        return True

    @staticmethod
    def bulk_create_monthly_transactions(year, month, transactions_data):
        year_month = f'{year}-{month:02d}'
        created = []
        for transaction_data in transactions_data:
            child_id = transaction_data['child_id']
            account_id = transaction_data['account_id']
            existing_summary = family_query(MonthlyChildcareSummary).filter_by(
                year_month=year_month,
                child_id=child_id,
            ).first()
            if not existing_summary or not existing_summary.transaction_id:
                transaction = ChildcareService.create_monthly_transaction(
                    year, month, child_id, account_id
                )
                if transaction:
                    created.append(transaction)
        db.session.commit()
        return created
    
    @staticmethod
    def add_activity_type(child_id, name, cost, provider=None):
        """Add an activity type for a child"""
        activity_type = ChildActivityType(
            child_id=child_id,
            name=name,
            cost=cost,
            provider=provider
        )
        db.session.add(activity_type)
        db.session.commit()
        return activity_type
    
    @staticmethod
    def get_monthly_calendar(year, month):
        """
        Get calendar data for a month with all childcare activities.
        Returns a structure suitable for rendering a calendar view.
        """
        # Get all active children
        children = family_query(Child).filter_by(is_active=True).order_by(Child.sort_order, Child.name).all()
        
        # Get first and last day of month
        first_day = date(year, month, 1)
        last_day = date(year, month, monthrange(year, month)[1])
        
        # Get all activities for this month (eager load relationships)
        activities = family_query(DailyChildcareActivity).options(
            db.joinedload(DailyChildcareActivity.activity_type)
        ).filter(
            DailyChildcareActivity.date >= first_day,
            DailyChildcareActivity.date <= last_day
        ).all()
        
        # Pre-index activities by (date, child_id) for O(1) lookup instead of O(n) per day/child
        from collections import defaultdict
        activity_index = defaultdict(list)
        for a in activities:
            activity_index[(a.date, a.child_id)].append(a)

        # Organize activities by date and child
        calendar_data = {}
        current_date = first_day
        while current_date <= last_day:
            day_data = {
                'date': current_date,
                'day_name': current_date.strftime('%A'),
                'children': {}
            }
            
            for child in children:
                child_activities = activity_index[(current_date, child.id)]  # O(1) lookup
                day_data['children'][child.id] = {
                    'child': child,
                    'activities': child_activities,
                    'total': sum([a.actual_cost for a in child_activities if a.occurred], Decimal('0'))
                }
            
            day_data['total'] = sum([child_data['total'] for child_data in day_data['children'].values()], Decimal('0'))
            calendar_data[current_date] = day_data
            current_date += timedelta(days=1)
        
        return calendar_data, children
    
    @staticmethod
    def update_daily_activity(date, child_id, activity_type_id, occurred, cost_override=None):
        """Update or create a daily activity record"""
        child = family_get(Child, child_id)
        activity_type = family_get(ChildActivityType, activity_type_id)
        if child is None or activity_type is None or activity_type.child_id != child.id:
            raise ValueError('Invalid child or activity type selected.')

        activity = family_query(DailyChildcareActivity).filter_by(
            date=date,
            child_id=child_id,
            activity_type_id=activity_type_id
        ).first()
        
        if not activity:
            activity = DailyChildcareActivity(
                family_id=child.family_id,
                date=date,
                child_id=child_id,
                activity_type_id=activity_type_id,
                occurred=occurred
            )
            db.session.add(activity)
        else:
            activity.occurred = occurred
        
        if cost_override is not None:
            activity.cost_override = cost_override
        
        db.session.commit()
        db.session.refresh(activity)  # Ensure we have the latest state
        return activity
    
    @staticmethod
    def get_monthly_totals(year, month):
        """Calculate monthly totals for each child"""
        first_day = date(year, month, 1)
        last_day = date(year, month, monthrange(year, month)[1])
        
        activities = family_query(DailyChildcareActivity).filter(
            DailyChildcareActivity.date >= first_day,
            DailyChildcareActivity.date <= last_day,
            DailyChildcareActivity.occurred == True
        ).all()
        
        # Group by child
        totals = {}
        for activity in activities:
            child_id = activity.child_id
            if child_id not in totals:
                totals[child_id] = {
                    'child': activity.child,
                    'total': Decimal('0'),
                    'activities': []
                }
            totals[child_id]['total'] += activity.actual_cost
            totals[child_id]['activities'].append(activity)
        
        return totals
    
    @staticmethod
    def create_monthly_transaction(year, month, child_id, account_id):
        """
        Create a bank Transaction for a child's total occurred activities in a month.

        Transaction date: child.transaction_day (default 28), clamped to last day of month.
        Category: child.category_id if set, otherwise finds/creates 'Childcare' expense.
        Vendor: child.vendor_id.

        Also creates or updates a MonthlyChildcareSummary linking the child, month, and
        transaction.

        Args:
            year:       Year of the childcare month.
            month:      Month (1-12).
            child_id:   ID of the Child.
            account_id: ID of the bank account to debit.

        Returns:
            Transaction — the created transaction.
            None if total cost is £0 (nothing occurred that month).
        """
        year_month = f"{year}-{month:02d}"
        
        # Calculate total for this child this month
        first_day = date(year, month, 1)
        last_day = date(year, month, monthrange(year, month)[1])
        
        activities = family_query(DailyChildcareActivity).filter(
            DailyChildcareActivity.date >= first_day,
            DailyChildcareActivity.date <= last_day,
            DailyChildcareActivity.child_id == child_id,
            DailyChildcareActivity.occurred == True
        ).all()
        
        total_cost = sum([a.actual_cost for a in activities], Decimal('0'))
        
        if total_cost <= 0:
            return None

        child = family_get_or_404(Child, child_id)
        account = family_get_or_404(Account, account_id)
        
        # Use configured category or create default Childcare category
        if child.category_id:
            category_id = child.category_id
        else:
            # Get or create Childcare category
            category = family_query(Category).filter_by(
                name='Childcare',
                category_type='Expense'
            ).first()
            
            if not category:
                category = Category(
                    family_id=db_helpers.get_family_id(),
                    name='Childcare',
                    category_type='Expense',
                    head_budget='Childcare',
                    sub_budget='Childcare'
                )
                db.session.add(category)
                db.session.commit()
            
            category_id = category.id
        
        # Use configured transaction day (default 28th)
        transaction_day = min(child.transaction_day or 28, monthrange(year, month)[1])
        transaction_date = date(year, month, transaction_day)
        
        # Calculate computed fields
        payday_period = PaydayService.get_period_for_date(transaction_date)
        year_month = transaction_date.strftime('%Y-%m')
        week_year = f"{transaction_date.isocalendar()[1]:02d}-{transaction_date.year}"
        day_name = transaction_date.strftime('%a')
        
        # Create transaction (negative amount = expense in new convention)
        transaction = Transaction(
            family_id=db_helpers.get_family_id(),
            transaction_date=transaction_date,
            account_id=account_id,
            category_id=category_id,
            vendor_id=child.vendor_id,  # Use configured vendor
            amount=-total_cost,  # Negative for expense
            description=f"Childcare - {child.name} - {year_month}",
            item=f"{child.name} Childcare",
            is_paid=False,
            payment_type='Direct Debit',
            year_month=year_month,
            week_year=week_year,
            day_name=day_name,
            payday_period=payday_period
        )
        db.session.add(transaction)
        db.session.commit()
        
        # Create or update monthly summary
        summary = family_query(MonthlyChildcareSummary).filter_by(
            year_month=year_month,
            child_id=child_id
        ).first()
        
        if not summary:
            summary = MonthlyChildcareSummary(
                family_id=db_helpers.get_family_id(),
                year_month=year_month,
                child_id=child_id,
                total_cost=total_cost,
                transaction_id=transaction.id,
                account_id=account_id
            )
            db.session.add(summary)
        else:
            summary.total_cost = total_cost
            summary.transaction_id = transaction.id
            summary.account_id = account_id

        ChildcareService._sync_activity_splits(transaction, child, year, month)
        db.session.commit()
        return transaction
    
    @staticmethod
    def get_annual_costs(year, child_id=None):
        """Get annual childcare costs for a specific year"""
        query = family_query(MonthlyChildcareSummary).filter(
            MonthlyChildcareSummary.year_month.like(f'{year}%')
        )
        
        if child_id:
            query = query.filter_by(child_id=child_id)
        
        summaries = query.all()
        
        total = sum([s.total_cost for s in summaries], Decimal('0'))
        
        return {
            'year': year,
            'total': total,
            'summaries': summaries,
            'by_child': ChildcareService._group_by_child(summaries)
        }
    
    @staticmethod
    def _group_by_child(summaries):
        """Group summaries by child"""
        grouped = {}
        for summary in summaries:
            child_id = summary.child_id
            if child_id not in grouped:
                grouped[child_id] = {
                    'child': summary.child,
                    'total': Decimal('0'),
                    'months': []
                }
            grouped[child_id]['total'] += summary.total_cost
            grouped[child_id]['months'].append(summary)
        return grouped
    
    @staticmethod
    def bulk_update_week(start_date, child_id, activity_configs):
        """
        Bulk update activities for a week.
        activity_configs = {
            'Monday': [activity_type_id1, activity_type_id2],
            'Tuesday': [activity_type_id1],
            ...
        }
        """
        current_date = start_date
        for i in range(7):
            day_name = current_date.strftime('%A')
            if day_name in activity_configs:
                for activity_type_id in activity_configs[day_name]:
                    ChildcareService.update_daily_activity(
                        current_date,
                        child_id,
                        activity_type_id,
                        occurred=True
                    )
            current_date += timedelta(days=1)
    
    @staticmethod
    def apply_templates_to_month(year, month):
        """
        Bulk-populate a month's activities from each ChildActivityType's weekly schedule.

        For every day in the month, checks whether each active activity type is
        scheduled for that weekday (via activity_type.occurs_on_weekday()) and calls
        update_daily_activity() with occurred=True.  Existing activities are updated;
        days where an activity is not scheduled are left unchanged (not cleared).

        Returns:
            int — number of DailyChildcareActivity records created or updated.
        """
        first_day = date(year, month, 1)
        last_day = date(year, month, monthrange(year, month)[1])
        
        # Get all active children and their activity types
        children = family_query(Child).filter_by(is_active=True).all()
        
        current_date = first_day
        count = 0
        
        while current_date <= last_day:
            weekday = current_date.weekday()  # 0=Monday, 6=Sunday
            
            for child in children:
                for activity_type in child.activity_types:
                    if activity_type.is_active and activity_type.occurs_on_weekday(weekday):
                        ChildcareService.update_daily_activity(
                            current_date,
                            child.id,
                            activity_type.id,
                            occurred=True
                        )
                        count += 1
            
            current_date += timedelta(days=1)
        
        return count
    
    @staticmethod
    def copy_previous_month(year, month):
        """
        Copy all activities from previous month to current month.
        Matches dates by day of week and position in month.
        """
        # Calculate previous month
        if month == 1:
            prev_year = year - 1
            prev_month = 12
        else:
            prev_year = year
            prev_month = month - 1
        
        # Get previous month's activities
        prev_first_day = date(prev_year, prev_month, 1)
        prev_last_day = date(prev_year, prev_month, monthrange(prev_year, prev_month)[1])
        
        prev_activities = family_query(DailyChildcareActivity).filter(
            DailyChildcareActivity.date >= prev_first_day,
            DailyChildcareActivity.date <= prev_last_day,
            DailyChildcareActivity.occurred == True
        ).all()
        
        # Copy to current month
        first_day = date(year, month, 1)
        last_day = date(year, month, monthrange(year, month)[1])
        
        count = 0
        for prev_activity in prev_activities:
            # Calculate the corresponding date in current month
            day_offset = (prev_activity.date - prev_first_day).days
            new_date = first_day + timedelta(days=day_offset)
            
            # Only copy if new date is within the current month
            if new_date <= last_day:
                ChildcareService.update_daily_activity(
                    new_date,
                    prev_activity.child_id,
                    prev_activity.activity_type_id,
                    occurred=True,
                    cost_override=prev_activity.cost_override
                )
                count += 1
        
        return count
    
    @staticmethod
    def clear_month(year, month):
        """Clear all activities for a month"""
        first_day = date(year, month, 1)
        last_day = date(year, month, monthrange(year, month)[1])
        
        deleted = family_query(DailyChildcareActivity).filter(
            DailyChildcareActivity.date >= first_day,
            DailyChildcareActivity.date <= last_day
        ).delete()
        
        db.session.commit()
        return deleted
