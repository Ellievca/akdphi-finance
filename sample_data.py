"""
sample_data.py
--------------
Wipes the database and seeds realistic demo data so you can open the app and
immediately see every feature working. Run this once to explore, then clear it
and enter your real chapter data (see README).

Usage:
    python sample_data.py
"""

import random
from datetime import date, timedelta

import database as db
import analysis


MEMBER_NAMES = [
    "Ava Nguyen", "Mia Patel", "Sofia Kim", "Isabella Tran", "Olivia Chen",
    "Emma Rodriguez", "Harper Lee", "Grace Wong", "Lily Garcia", "Chloe Park",
    "Zoe Martinez", "Maya Singh", "Ella Pham", "Nora Lopez", "Aria Das",
    "Riley Cho", "Hana Yamamoto", "Layla Ahmed", "Camila Reyes", "Ivy Nakamura",
]

SEMESTER = "Spring 2026"


def seed():
    db.reset_database()
    db.init_db()

    # --- Settings -------------------------------------------------------
    db.set_setting("semester_label", SEMESTER)
    db.set_setting("starting_balance", "1500")
    db.set_setting("semester_start", "2026-01-12")
    db.set_setting("semester_end", "2026-05-01")
    db.set_setting("default_dues", "120")
    db.set_setting("dues_deadline", "2026-02-20")
    db.set_setting("high_spend_warning_pct", "90")

    # --- Members + dues -------------------------------------------------
    member_ids = []
    for name in MEMBER_NAMES:
        mid = db.add_member(name, email=name.lower().replace(" ", ".") + "@knights.ucf.edu")
        db.set_member_dues(mid, SEMESTER, 120)
        member_ids.append(mid)

    # --- Dues payments (simulate a realistic collection pace) ----------
    # ~70% paid in full, ~15% partial, ~15% unpaid.
    random.seed(7)
    for mid in member_ids:
        roll = random.random()
        pay_date = (date(2026, 2, 1) + timedelta(days=random.randint(0, 25))).isoformat()
        if roll < 0.70:
            db.add_transaction(pay_date, "income", 120, "Dues",
                               "Dues payment", member_id=mid, source="manual")
        elif roll < 0.85:
            db.add_transaction(pay_date, "income", 60, "Dues",
                               "Partial dues payment", member_id=mid, source="manual")
        # else: unpaid

    # --- Recurring templates -------------------------------------------
    db.add_recurring("income", 50, "Fundraising", "Weekly boba fundraiser",
                     frequency="weekly")
    db.add_recurring("expense", 75, "Nationals/HQ", "Monthly HQ insurance/fees",
                     frequency="monthly", day_of_month=1)
    db.add_recurring("expense", 40, "Supplies", "Monthly printing & supplies",
                     frequency="monthly", day_of_month=5)

    # --- One-off income -------------------------------------------------
    one_off_income = [
        ("2026-01-20", 300, "Fundraising", "Krispy Kreme fundraiser"),
        ("2026-02-14", 450, "Fundraising", "Valentine's gram sale"),
        ("2026-03-10", 200, "Fundraising", "Car wash fundraiser"),
        ("2026-01-15", 250, "Fundraising", "Alumni sponsorship"),
    ]
    for d, amt, cat, desc in one_off_income:
        db.add_transaction(d, "income", amt, cat, desc, source="manual")

    # --- Expenses across categories ------------------------------------
    expenses = [
        ("2026-01-18", 220, "Events", "Sisterhood retreat venue deposit"),
        ("2026-01-25", 95, "Food", "Pizza for general body meeting"),
        ("2026-02-02", 180, "Philanthropy", "API breast cancer donation"),
        ("2026-02-08", 130, "Supplies", "Recruitment banner printing"),
        ("2026-02-12", 60, "Food", "Snacks for tabling"),
        ("2026-02-19", 540, "Events", "Formal venue deposit"),
        ("2026-02-20", 540, "Events", "Formal venue deposit"),  # duplicate (for anomaly demo)
        ("2026-03-01", 75, "Bank/Fees", "Venmo business fee"),
        ("2026-03-05", 210, "Recruitment", "Rush week tabling supplies"),
        ("2026-03-09", 1300, "Events", "Spring formal final payment"),  # large outlier
        ("2026-03-15", 88, "Food", "Catering for sisterhood event"),
        ("2026-03-22", 150, "Venue/Travel", "Gas & transport for service event"),
        ("2026-01-30", 110, "Supplies", "Chapter t-shirt deposit"),
        ("2026-02-27", 95, "Philanthropy", "Philanthropy event materials"),
        # Recurring-looking pattern that hasn't been set up as a recurring
        # template yet, so the "Suggested recurring items" detector has
        # something to find in the demo data.
        ("2026-01-08", 25, "Supplies", "Chapter room cleaning supplies"),
        ("2026-02-05", 27, "Supplies", "Chapter room cleaning supplies"),
        ("2026-03-04", 24, "Supplies", "Chapter room cleaning supplies"),
    ]
    for d, amt, cat, desc in expenses:
        db.add_transaction(d, "expense", amt, cat, desc, source="manual")

    # --- Budgets per category ------------------------------------------
    budgets = {
        "Events": 1800,
        "Food": 300,
        "Supplies": 350,
        "Philanthropy": 300,
        "Recruitment": 250,
        "Nationals/HQ": 400,
        "Venue/Travel": 200,
        "Bank/Fees": 50,   # will be exceeded -> demonstrates a warning
    }
    for cat, amt in budgets.items():
        db.set_budget(cat, SEMESTER, amt)

    print("Sample data seeded.")
    df = analysis.load_transactions_df()
    print(f"  Members: {len(db.list_members())}")
    print(f"  Transactions: {len(df)}")
    print(f"  Current balance: ${analysis.current_balance(df):,.2f}")


if __name__ == "__main__":
    seed()
