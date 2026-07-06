"""
analysis.py
-----------
The analysis engine. Pure functions that take data from the database and turn
it into useful numbers, summaries, and warnings. No Streamlit code lives here,
so every function can be unit-tested or reused on its own.

What this module does:
- Loads transactions into a pandas DataFrame.
- Computes current balance, income/expense totals, category summaries.
- Builds monthly summaries.
- Tracks dues: who owes what, who has paid, outstanding balances.
- Compares budget vs. actual and raises warnings.
- Auto-categorizes transactions from keyword rules.
- Detects duplicate / unusual (anomalous) spending.
- Generates a plain-text finance report for the exec board.
"""

from datetime import date, datetime

import pandas as pd

import database as db


# ---------------------------------------------------------------------------
# Auto-categorization rules
# ---------------------------------------------------------------------------
# Each category maps to keywords. The first category whose keyword is found in
# the description wins. Edit this dict to fit your chapter's real vendors.
CATEGORY_RULES = {
    "Dues": ["dues", "membership fee", "member payment"],
    "Nationals/HQ": ["nationals", "national hq", "akdphi hq", "headquarters", "insurance"],
    "Events": ["event", "social", "mixer", "formal", "banquet", "retreat", "sisterhood"],
    "Philanthropy": ["philanthropy", "donation", "charity", "fundraiser donation", "api", "breast cancer"],
    "Fundraising": ["fundraiser", "bake sale", "car wash", "sponsor", "sponsorship", "krispy", "boba"],
    "Supplies": ["supplies", "printing", "banner", "decor", "decoration", "shirt", "merch", "apparel"],
    "Food": ["food", "pizza", "catering", "snacks", "drinks", "restaurant"],
    "Recruitment": ["recruitment", "rush", "tabling", "interest"],
    "Venue/Travel": ["venue", "hotel", "travel", "gas", "transportation", "uber", "flight"],
    "Bank/Fees": ["fee", "bank", "venmo", "paypal", "service charge"],
}


def auto_categorize(description, fallback="Uncategorized"):
    """Return the best-guess category for a transaction description."""
    if not description:
        return fallback
    text = description.lower()
    for category, keywords in CATEGORY_RULES.items():
        for kw in keywords:
            if kw in text:
                return category
    return fallback


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------
def load_transactions_df():
    """Return all transactions as a tidy DataFrame (empty-safe)."""
    rows = db.list_transactions()
    columns = ["id", "date", "type", "amount", "category",
               "description", "member_id", "source"]
    if not rows:
        df = pd.DataFrame(columns=columns)
        df["date"] = pd.to_datetime(df["date"])
        return df
    df = pd.DataFrame(rows)[columns]
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
    # signed amount: income positive, expense negative -> handy for math
    df["signed"] = df.apply(
        lambda r: r["amount"] if r["type"] == "income" else -r["amount"], axis=1
    )
    return df


# ---------------------------------------------------------------------------
# Core summaries
# ---------------------------------------------------------------------------
def current_balance(df=None):
    """Starting balance + all income - all expenses."""
    if df is None:
        df = load_transactions_df()
    starting = float(db.get_setting("starting_balance", "0") or 0)
    return starting + float(df["signed"].sum()) if not df.empty else starting


def totals(df=None):
    """Return dict with total income, total expenses, and net."""
    if df is None:
        df = load_transactions_df()
    if df.empty:
        return {"income": 0.0, "expenses": 0.0, "net": 0.0}
    income = float(df.loc[df["type"] == "income", "amount"].sum())
    expenses = float(df.loc[df["type"] == "expense", "amount"].sum())
    return {"income": income, "expenses": expenses, "net": income - expenses}


def category_summary(df=None, type_="expense"):
    """Return a DataFrame of total amount per category for income or expense."""
    if df is None:
        df = load_transactions_df()
    if df.empty:
        return pd.DataFrame(columns=["category", "amount"])
    subset = df[df["type"] == type_]
    if subset.empty:
        return pd.DataFrame(columns=["category", "amount"])
    out = (subset.groupby("category")["amount"].sum()
           .reset_index().sort_values("amount", ascending=False))
    return out.reset_index(drop=True)


def monthly_summary(df=None):
    """Return a DataFrame with income, expenses, net, and running balance by month."""
    if df is None:
        df = load_transactions_df()
    if df.empty:
        return pd.DataFrame(columns=["month", "income", "expenses", "net", "balance"])
    tmp = df.dropna(subset=["date"]).copy()
    tmp["month"] = tmp["date"].dt.to_period("M").dt.to_timestamp()
    grouped = tmp.groupby("month").apply(
        lambda g: pd.Series({
            "income": g.loc[g["type"] == "income", "amount"].sum(),
            "expenses": g.loc[g["type"] == "expense", "amount"].sum(),
        }),
        include_groups=False,
    ).reset_index()
    grouped["net"] = grouped["income"] - grouped["expenses"]
    starting = float(db.get_setting("starting_balance", "0") or 0)
    grouped["balance"] = starting + grouped["net"].cumsum()
    return grouped


# ---------------------------------------------------------------------------
# Dues tracking
# ---------------------------------------------------------------------------
def dues_status(semester=None, df=None):
    """Return a DataFrame: per member, amount owed, paid, and outstanding.

    A dues payment is any transaction with category 'Dues' linked to a member.
    """
    semester = semester or db.get_setting("semester_label")
    if df is None:
        df = load_transactions_df()

    members = db.list_members()
    owed_map = db.get_member_dues(semester)
    default_dues = float(db.get_setting("default_dues", "0") or 0)

    # sum of dues payments per member
    paid_map = {}
    if not df.empty:
        dues_pay = df[(df["category"] == "Dues") & (df["member_id"].notna())]
        if not dues_pay.empty:
            paid_map = dues_pay.groupby("member_id")["amount"].sum().to_dict()

    records = []
    for m in members:
        owed = owed_map.get(m["id"], default_dues)
        paid = float(paid_map.get(m["id"], 0.0))
        records.append({
            "member_id": m["id"],
            "name": m["name"],
            "status": m["status"],
            "owed": round(owed, 2),
            "paid": round(paid, 2),
            "outstanding": round(max(owed - paid, 0.0), 2),
            "paid_in_full": paid + 1e-9 >= owed,
        })
    cols = ["member_id", "name", "status", "owed", "paid", "outstanding", "paid_in_full"]
    return pd.DataFrame(records, columns=cols)


def dues_collection_summary(semester=None, df=None):
    """Totals for the dues drive: expected, collected, outstanding, % collected."""
    status = dues_status(semester=semester, df=df)
    if status.empty:
        return {"expected": 0.0, "collected": 0.0, "outstanding": 0.0,
                "pct_collected": 0.0, "members_paid": 0, "members_total": 0}
    expected = float(status["owed"].sum())
    collected = float(status["paid"].sum())
    outstanding = float(status["outstanding"].sum())
    pct = (collected / expected * 100) if expected > 0 else 0.0
    return {
        "expected": round(expected, 2),
        "collected": round(collected, 2),
        "outstanding": round(outstanding, 2),
        "pct_collected": round(pct, 1),
        "members_paid": int(status["paid_in_full"].sum()),
        "members_total": int(len(status)),
    }


# ---------------------------------------------------------------------------
# Budget vs. actual
# ---------------------------------------------------------------------------
def budget_vs_actual(semester=None, df=None):
    """Compare planned budget to actual spending per category.

    Returns a DataFrame with budget, actual, remaining, pct_used, and status.
    """
    semester = semester or db.get_setting("semester_label")
    if df is None:
        df = load_transactions_df()
    warn_pct = float(db.get_setting("high_spend_warning_pct", "90") or 90)

    budgets = {b["category"]: b["amount"] for b in db.list_budgets(semester)}
    actuals = {}
    if not df.empty:
        exp = df[df["type"] == "expense"]
        if not exp.empty:
            actuals = exp.groupby("category")["amount"].sum().to_dict()

    categories = sorted(set(budgets) | set(actuals))
    records = []
    for cat in categories:
        budget = float(budgets.get(cat, 0.0))
        actual = float(actuals.get(cat, 0.0))
        remaining = budget - actual
        pct = (actual / budget * 100) if budget > 0 else (100.0 if actual > 0 else 0.0)
        if budget == 0 and actual > 0:
            state = "No budget set"
        elif actual > budget:
            state = "Over budget"
        elif pct >= warn_pct:
            state = "Near limit"
        else:
            state = "On track"
        records.append({
            "category": cat,
            "budget": round(budget, 2),
            "actual": round(actual, 2),
            "remaining": round(remaining, 2),
            "pct_used": round(pct, 1),
            "status": state,
        })
    cols = ["category", "budget", "actual", "remaining", "pct_used", "status"]
    return pd.DataFrame(records, columns=cols)


def budget_warnings(semester=None, df=None):
    """Return a list of human-readable warning strings about spending."""
    bva = budget_vs_actual(semester=semester, df=df)
    warnings = []
    for _, r in bva.iterrows():
        if r["status"] == "Over budget":
            warnings.append(
                f"OVER BUDGET: {r['category']} spent ${r['actual']:.2f} "
                f"of ${r['budget']:.2f} ({r['pct_used']:.0f}%)."
            )
        elif r["status"] == "Near limit":
            warnings.append(
                f"NEAR LIMIT: {r['category']} at {r['pct_used']:.0f}% "
                f"(${r['actual']:.2f} of ${r['budget']:.2f})."
            )
        elif r["status"] == "No budget set":
            warnings.append(
                f"NO BUDGET: {r['category']} has ${r['actual']:.2f} spent but no budget set."
            )
    return warnings


# ---------------------------------------------------------------------------
# Anomaly / duplicate detection
# ---------------------------------------------------------------------------
def detect_anomalies(df=None, z_threshold=2.0):
    """Flag unusual expenses.

    Two checks:
    1. Duplicates: same amount + same category within 3 days.
    2. Outliers: expense far above the average for its category
       (more than z_threshold standard deviations, or > 3x the category mean).
    Returns a DataFrame of flagged transactions with a 'reason' column.
    """
    if df is None:
        df = load_transactions_df()
    if df.empty:
        return pd.DataFrame(columns=["id", "date", "category", "amount", "description", "reason"])

    expenses = df[df["type"] == "expense"].copy()
    if expenses.empty:
        return pd.DataFrame(columns=["id", "date", "category", "amount", "description", "reason"])

    flagged = {}  # id -> reason

    # 1) duplicates within 3 days
    expenses_sorted = expenses.sort_values(["category", "amount", "date"])
    for (_cat, _amt), group in expenses_sorted.groupby(["category", "amount"]):
        if len(group) < 2:
            continue
        dates = group["date"].tolist()
        ids = group["id"].tolist()
        for i in range(1, len(dates)):
            if pd.notna(dates[i]) and pd.notna(dates[i - 1]):
                if abs((dates[i] - dates[i - 1]).days) <= 3:
                    flagged[ids[i]] = "Possible duplicate (same amount & category within 3 days)"

    # 2) outliers vs category mean
    for cat, group in expenses.groupby("category"):
        if len(group) < 3:
            continue
        mean = group["amount"].mean()
        std = group["amount"].std(ddof=0)
        for _, r in group.iterrows():
            is_outlier = False
            if std > 0 and (r["amount"] - mean) / std >= z_threshold:
                is_outlier = True
            if mean > 0 and r["amount"] >= 3 * mean:
                is_outlier = True
            if is_outlier and r["id"] not in flagged:
                flagged[r["id"]] = (
                    f"Unusually large for {cat} "
                    f"(${r['amount']:.2f} vs avg ${mean:.2f})"
                )

    if not flagged:
        return pd.DataFrame(columns=["id", "date", "category", "amount", "description", "reason"])

    out = expenses[expenses["id"].isin(flagged)].copy()
    out["reason"] = out["id"].map(flagged)
    out = out[["id", "date", "category", "amount", "description", "reason"]]
    return out.sort_values("date", ascending=False).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Financial health & report
# ---------------------------------------------------------------------------
def suggested_dues_per_member(df=None, semester=None):
    """Estimate what dues *should* be, worked backward from the budget.

    suggested = (total budgeted expenses - expected non-dues income) / active members
    This tells the treasurer whether the dues amount they picked is actually
    enough to cover what the chapter plans to spend, given other income
    (fundraisers, sponsorships, etc.) already expected.
    """
    semester = semester or db.get_setting("semester_label")
    if df is None:
        df = load_transactions_df()

    budgets = db.list_budgets(semester)
    budget_total = float(sum(b["amount"] for b in budgets))
    if budget_total <= 0:
        # No budget set yet; fall back to actual expenses so far.
        budget_total = totals(df)["expenses"]

    non_dues_income = 0.0
    if not df.empty:
        non_dues = df[(df["type"] == "income") & (df["category"] != "Dues")]
        non_dues_income = float(non_dues["amount"].sum())

    active_members = len([m for m in db.list_members() if m["status"] == "active"])
    if active_members == 0:
        return {"suggested_per_member": 0.0, "budget_total": round(budget_total, 2),
                "non_dues_income": round(non_dues_income, 2), "active_members": 0}

    needed = max(budget_total - non_dues_income, 0.0)
    return {
        "suggested_per_member": round(needed / active_members, 2),
        "budget_total": round(budget_total, 2),
        "non_dues_income": round(non_dues_income, 2),
        "active_members": active_members,
    }


def detect_recurring_candidates(df=None, min_occurrences=3):
    """Find transactions that look like they repeat, but aren't set up as
    a recurring template yet. Groups by (type, category, description) and
    checks whether the gaps between dates and the amounts are consistent
    with a weekly or monthly pattern.

    Returns a DataFrame: type, category, description, avg_amount, frequency,
    occurrences - ready to hand to db.add_recurring().
    """
    cols = ["type", "category", "description", "avg_amount", "frequency", "occurrences"]
    if df is None:
        df = load_transactions_df()
    if df.empty:
        return pd.DataFrame(columns=cols)

    existing = {
        (r["type"], r["category"], (r["description"] or "").strip().lower())
        for r in db.list_recurring()
    }

    candidates = []
    grouped = df.dropna(subset=["date"]).groupby(
        ["type", "category", df["description"].fillna("").str.strip().str.lower()]
    )
    for (ttype, cat, desc_key), group in grouped:
        if len(group) < min_occurrences:
            continue
        if (ttype, cat, desc_key) in existing:
            continue
        dates = sorted(group["date"].tolist())
        gaps = [(dates[i] - dates[i - 1]).days for i in range(1, len(dates))]
        avg_gap = sum(gaps) / len(gaps)
        amounts = group["amount"]
        mean_amt = amounts.mean()
        consistent_amount = mean_amt > 0 and (amounts.std(ddof=0) / mean_amt) < 0.25

        frequency = None
        if consistent_amount and 5 <= avg_gap <= 10:
            frequency = "weekly"
        elif consistent_amount and 24 <= avg_gap <= 36:
            frequency = "monthly"
        if frequency:
            candidates.append({
                "type": ttype,
                "category": cat,
                "description": group["description"].iloc[-1] or "",
                "avg_amount": round(mean_amt, 2),
                "frequency": frequency,
                "occurrences": len(group),
            })

    if not candidates:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame(candidates, columns=cols).sort_values("occurrences", ascending=False).reset_index(drop=True)


def health_assessment(df=None, semester=None):
    """Return a simple, explainable health verdict for the chapter."""
    if df is None:
        df = load_transactions_df()
    balance = current_balance(df)
    t = totals(df)
    dues = dues_collection_summary(semester=semester, df=df)

    issues = []
    score = 100
    if balance < 0:
        score -= 50
        issues.append("Balance is negative.")
    elif balance < 250:
        score -= 20
        issues.append("Balance is low (under $250).")
    if t["expenses"] > t["income"] + float(db.get_setting("starting_balance", "0") or 0):
        score -= 15
        issues.append("Expenses have outpaced income + starting balance.")
    if dues["expected"] > 0 and dues["pct_collected"] < 60:
        score -= 15
        issues.append(f"Only {dues['pct_collected']:.0f}% of dues collected.")

    score = max(score, 0)
    if score >= 80:
        label = "Healthy"
    elif score >= 55:
        label = "Caution"
    else:
        label = "At risk"
    return {"score": score, "label": label, "issues": issues, "balance": balance}


def generate_report(semester=None, df=None):
    """Build a shareable plain-text finance report for the exec board."""
    semester = semester or db.get_setting("semester_label")
    if df is None:
        df = load_transactions_df()

    bal = current_balance(df)
    t = totals(df)
    dues = dues_collection_summary(semester=semester, df=df)
    health = health_assessment(df=df, semester=semester)
    warnings = budget_warnings(semester=semester, df=df)
    cats = category_summary(df, "expense")

    lines = []
    lines.append(f"aKDPhi UCF Finance Report - {semester}")
    lines.append(f"Generated {date.today().isoformat()}")
    lines.append("=" * 48)
    lines.append("")
    lines.append(f"Current balance:     ${bal:,.2f}")
    lines.append(f"Total income:        ${t['income']:,.2f}")
    lines.append(f"Total expenses:      ${t['expenses']:,.2f}")
    lines.append(f"Net this period:     ${t['net']:,.2f}")
    lines.append(f"Financial health:    {health['label']} ({health['score']}/100)")
    lines.append("")
    lines.append("DUES")
    lines.append(f"  Expected:    ${dues['expected']:,.2f}")
    lines.append(f"  Collected:   ${dues['collected']:,.2f} ({dues['pct_collected']:.0f}%)")
    lines.append(f"  Outstanding: ${dues['outstanding']:,.2f}")
    lines.append(f"  Members paid in full: {dues['members_paid']}/{dues['members_total']}")
    lines.append("")
    if not cats.empty:
        lines.append("TOP EXPENSE CATEGORIES")
        for _, r in cats.head(5).iterrows():
            lines.append(f"  {r['category']:<18} ${r['amount']:,.2f}")
        lines.append("")
    if warnings:
        lines.append("WARNINGS")
        for w in warnings:
            lines.append(f"  - {w}")
        lines.append("")
    if health["issues"]:
        lines.append("NOTES")
        for i in health["issues"]:
            lines.append(f"  - {i}")
        lines.append("")
    return "\n".join(lines)
