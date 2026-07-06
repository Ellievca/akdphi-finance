"""
forecasting.py
--------------
Month-by-month cash-flow projection engine, adapted from the Wealthfront Path
methodology (cash-flow projections under different assumption sets).

We simplify Path for a student org:
- Time horizon: from today to the end of the semester (configurable).
- Inflows each month = recurring income + expected remaining dues collection.
- Outflows each month = recurring expenses + projected discretionary spending
  (based on the chapter's recent average monthly expense).
- Three scenarios adjust the assumptions:
    optimistic  -> more dues collected, lower discretionary spend
    normal      -> expected dues pace, average spend
    conservative-> slower dues, higher spend

The engine also computes 'runway' (how many months current funds last at the
current burn rate) and produces prioritized action recommendations.
"""

from datetime import date, datetime
from dateutil.relativedelta import relativedelta

import pandas as pd

import database as db
import analysis


# Scenario assumption multipliers.
# dues_collect_rate: fraction of remaining outstanding dues collected each month.
# spend_multiplier:  multiplier applied to baseline monthly discretionary spend.
SCENARIOS = {
    "optimistic": {"dues_collect_rate": 0.80, "spend_multiplier": 0.85},
    "normal": {"dues_collect_rate": 0.55, "spend_multiplier": 1.00},
    "conservative": {"dues_collect_rate": 0.30, "spend_multiplier": 1.20},
}


def _parse_date(value, fallback):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return fallback


def months_until_semester_end(today=None):
    """Number of whole months (at least 1) from today to semester end."""
    today = today or date.today()
    end = _parse_date(db.get_setting("semester_end"), today + relativedelta(months=4))
    if end <= today:
        return 1
    months = (end.year - today.year) * 12 + (end.month - today.month)
    return max(months, 1)


def recurring_monthly_totals():
    """Return (income_per_month, expense_per_month) from active recurring items.

    Weekly items are converted to a monthly figure using 4.33 weeks/month.
    """
    income = 0.0
    expense = 0.0
    for r in db.list_recurring(active_only=True):
        amt = float(r["amount"])
        if r["frequency"] == "weekly":
            amt *= 4.33
        if r["type"] == "income":
            income += amt
        else:
            expense += amt
    return income, expense


def baseline_monthly_discretionary(df=None, lookback_months=3):
    """Average monthly NON-recurring expense over the recent past.

    This estimates 'normal' discretionary spending that is not already captured
    by recurring templates, so we don't double-count.
    """
    if df is None:
        df = analysis.load_transactions_df()
    if df.empty:
        return 0.0
    exp = df[(df["type"] == "expense") & (df["source"] != "recurring")].copy()
    if exp.empty:
        return 0.0
    exp = exp.dropna(subset=["date"])
    if exp.empty:
        return 0.0
    cutoff = exp["date"].max() - relativedelta(months=lookback_months)
    recent = exp[exp["date"] >= cutoff]
    if recent.empty:
        recent = exp
    span_months = max(
        (recent["date"].max() - recent["date"].min()).days / 30.0, 1.0
    )
    return float(recent["amount"].sum()) / span_months


def project(scenario="normal", df=None, semester=None, today=None,
            expense_increase_pct=0.0, dues_delay_months=0):
    """Run a month-by-month projection for one scenario.

    expense_increase_pct and dues_delay_months let the Forecast page run
    interactive "what-if" questions (e.g. "what if expenses jump 20% and
    dues collection is delayed 2 months?") on top of any of the three
    baseline scenarios, instead of only the fixed scenario assumptions.

    Returns a dict with a per-month DataFrame and summary figures.
    """
    assert scenario in SCENARIOS, f"Unknown scenario: {scenario}"
    params = SCENARIOS[scenario]
    today = today or date.today()
    semester = semester or db.get_setting("semester_label")
    if df is None:
        df = analysis.load_transactions_df()

    start_balance = analysis.current_balance(df)
    rec_income, rec_expense = recurring_monthly_totals()
    baseline_spend = baseline_monthly_discretionary(df)

    dues = analysis.dues_collection_summary(semester=semester, df=df)
    outstanding_dues = dues["outstanding"]

    n_months = months_until_semester_end(today)
    collect_rate = params["dues_collect_rate"]
    spend_mult = params["spend_multiplier"] * (1 + expense_increase_pct / 100)

    rows = []
    balance = start_balance
    remaining_dues = outstanding_dues
    cursor = today
    for i in range(n_months):
        cursor = cursor + relativedelta(months=1)
        # dues collected this month = a fraction of what's still outstanding,
        # unless we're still inside the what-if delay window
        if i < dues_delay_months:
            dues_in = 0.0
        else:
            dues_in = remaining_dues * collect_rate
            remaining_dues -= dues_in
        income = rec_income + dues_in
        expense = rec_expense + baseline_spend * spend_mult
        net = income - expense
        balance += net
        rows.append({
            "month": pd.Timestamp(cursor.replace(day=1)),
            "income": round(income, 2),
            "expense": round(expense, 2),
            "net": round(net, 2),
            "balance": round(balance, 2),
        })

    proj_df = pd.DataFrame(rows, columns=["month", "income", "expense", "net", "balance"])
    ending_balance = balance

    return {
        "scenario": scenario,
        "start_balance": round(start_balance, 2),
        "ending_balance": round(ending_balance, 2),
        "months": n_months,
        "monthly_recurring_income": round(rec_income, 2),
        "monthly_recurring_expense": round(rec_expense, 2),
        "baseline_monthly_spend": round(baseline_spend, 2),
        "outstanding_dues": round(outstanding_dues, 2),
        "projection": proj_df,
    }


def all_scenarios(df=None, semester=None, today=None):
    """Run all three scenarios and return a dict keyed by scenario name."""
    if df is None:
        df = analysis.load_transactions_df()
    return {name: project(name, df=df, semester=semester, today=today) for name in SCENARIOS}


def end_of_month_balance(df=None, semester=None, today=None):
    """Predict the balance at the end of the current month (normal scenario)."""
    res = project("normal", df=df, semester=semester, today=today)
    if res["projection"].empty:
        return res["start_balance"]
    return float(res["projection"].iloc[0]["balance"])


def runway_months(df=None):
    """Estimate how many months current funds last at the current burn rate.

    Burn rate = recurring expense + baseline discretionary - recurring income.
    If the chapter is net positive, runway is effectively unlimited.
    """
    if df is None:
        df = analysis.load_transactions_df()
    balance = analysis.current_balance(df)
    rec_income, rec_expense = recurring_monthly_totals()
    baseline_spend = baseline_monthly_discretionary(df)
    monthly_burn = rec_expense + baseline_spend - rec_income
    if monthly_burn <= 0:
        return float("inf")
    return round(balance / monthly_burn, 1)


def recommendations(df=None, semester=None, today=None):
    """Return a prioritized list of action recommendations."""
    if df is None:
        df = analysis.load_transactions_df()
    semester = semester or db.get_setting("semester_label")

    recs = []
    scenarios = all_scenarios(df=df, semester=semester, today=today)
    normal = scenarios["normal"]
    conservative = scenarios["conservative"]
    dues = analysis.dues_collection_summary(semester=semester, df=df)
    runway = runway_months(df)

    # 1) Negative projected balance is the highest priority.
    if conservative["ending_balance"] < 0:
        recs.append(
            "HIGH: In the conservative scenario the chapter runs out of money "
            f"(ends at ${conservative['ending_balance']:,.2f}). Cut discretionary "
            "spending and accelerate dues collection now."
        )
    elif normal["ending_balance"] < 250:
        recs.append(
            "HIGH: Projected end-of-semester balance is low "
            f"(${normal['ending_balance']:,.2f}). Build a buffer before new spending."
        )

    # 2) Dues collection.
    if dues["outstanding"] > 0:
        recs.append(
            f"MEDIUM: ${dues['outstanding']:,.2f} in dues is still outstanding "
            f"({dues['pct_collected']:.0f}% collected). Send reminders before the "
            "deadline to improve cash flow."
        )

    # 3) Runway.
    if runway != float("inf") and runway < normal["months"]:
        recs.append(
            f"MEDIUM: At the current burn rate, funds last about {runway} months, "
            f"less than the {normal['months']} months left this semester."
        )

    # 4) Budget warnings folded in.
    for w in analysis.budget_warnings(semester=semester, df=df):
        recs.append("LOW: " + w)

    if not recs:
        recs.append("On track: all scenarios stay positive and dues are on pace. "
                    "Keep logging transactions to maintain accuracy.")
    return recs
