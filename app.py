"""
app.py
------
The Streamlit dashboard. This is the file you run:

    streamlit run app.py

It is intentionally the only file with UI code. All math lives in analysis.py
and forecasting.py, and all storage lives in database.py. That separation keeps
the app easy to read and modify.

Pages (left sidebar):
  Dashboard        at-a-glance balance, health, warnings, trends
  Transactions     add / edit / delete, CSV import & export
  Members & Dues    per-member dues tracking and outstanding balances
  Budget           budget vs. actual by category
  Forecast         3-scenario projection to semester end + recommendations
  Recurring        manage repeating income & expenses
  Settings         starting balance, semester dates, default dues
"""

import io
from datetime import date, datetime

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import database as db
import analysis
import forecasting

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
st.set_page_config(page_title="aKDPhi UCF Finance Analyzer", page_icon="\U0001F4B0", layout="wide")
db.init_db()  # safe to call every run; creates tables only if missing


def money(x):
    try:
        return f"${float(x):,.2f}"
    except (TypeError, ValueError):
        return "$0.00"


def md_safe(text):
    """Escape '$' before showing analysis/forecasting text through Streamlit's
    markdown-rendering widgets (warning/error/info/caption). Without this,
    Streamlit treats text between two '$' as LaTeX math and mangles any
    message with two or more dollar amounts (e.g. "spent $75 of $50")."""
    return text.replace("$", "\\$")


def semester():
    return db.get_setting("semester_label", "This Semester")


# ---------------------------------------------------------------------------
# Sidebar navigation
# ---------------------------------------------------------------------------
st.sidebar.title("\U0001F4B0 aKDPhi Finance")
st.sidebar.caption(semester())
page = st.sidebar.radio(
    "Go to",
    ["Dashboard", "Transactions", "Members & Dues", "Budget",
     "Forecast", "Recurring", "Settings"],
)


# ===========================================================================
# DASHBOARD
# ===========================================================================
def page_dashboard():
    st.title("Dashboard")
    df = analysis.load_transactions_df()
    bal = analysis.current_balance(df)
    t = analysis.totals(df)
    health = analysis.health_assessment(df=df)
    dues = analysis.dues_collection_summary(df=df)

    st.caption(f"All totals below are for {semester()} (every transaction currently in the database).")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Current Balance", money(bal))
    c2.metric("Total Income", money(t["income"]))
    c3.metric("Total Expenses", money(t["expenses"]))
    c4.metric("Health", f"{health['label']} ({health['score']}/100)")

    # Warnings
    warnings = analysis.budget_warnings(df=df)
    if warnings or health["issues"]:
        with st.container(border=True):
            st.subheader("\u26A0\uFE0F Warnings & notes")
            for w in warnings:
                st.warning(md_safe(w))
            for i in health["issues"]:
                st.info(md_safe(i))

    st.divider()
    left, right = st.columns(2)

    with left:
        st.subheader("Monthly income vs. expenses")
        monthly = analysis.monthly_summary(df)
        if monthly.empty:
            st.caption("No data yet.")
        else:
            fig = go.Figure()
            fig.add_bar(x=monthly["month"], y=monthly["income"], name="Income")
            fig.add_bar(x=monthly["month"], y=monthly["expenses"], name="Expenses")
            fig.add_scatter(x=monthly["month"], y=monthly["balance"],
                            name="Balance", mode="lines+markers")
            fig.update_layout(barmode="group", height=360, margin=dict(t=10))
            st.plotly_chart(fig, use_container_width=True)

    with right:
        st.subheader("Spending by category")
        cats = analysis.category_summary(df, "expense")
        if cats.empty:
            st.caption("No expenses yet.")
        else:
            fig = px.pie(cats, names="category", values="amount", hole=0.4)
            fig.update_layout(height=360, margin=dict(t=10))
            st.plotly_chart(fig, use_container_width=True)

    st.divider()
    cdues, canom = st.columns(2)
    with cdues:
        st.subheader("Dues collection")
        st.progress(min(dues["pct_collected"] / 100, 1.0),
                    text=f"{dues['pct_collected']:.0f}% collected")
        st.write(md_safe(
            f"Collected {money(dues['collected'])} of {money(dues['expected'])} "
            f"\u2022 {money(dues['outstanding'])} outstanding "
            f"\u2022 {dues['members_paid']}/{dues['members_total']} paid in full"
        ))
    with canom:
        st.subheader("Flagged transactions")
        anomalies = analysis.detect_anomalies(df)
        if anomalies.empty:
            st.caption("Nothing unusual detected.")
        else:
            st.dataframe(anomalies[["date", "category", "amount", "reason"]],
                         hide_index=True, use_container_width=True)

    st.divider()
    st.subheader("Exec board report")
    report = analysis.generate_report(df=df)
    st.code(report, language="text")
    st.download_button("Download report (.txt)", report,
                       file_name=f"akdphi_finance_report_{date.today().isoformat()}.txt")


# ===========================================================================
# TRANSACTIONS
# ===========================================================================
def page_transactions():
    st.title("Transactions")
    df = analysis.load_transactions_df()

    with st.expander("\u2795 Add a transaction", expanded=False):
        with st.form("add_txn", clear_on_submit=True):
            col1, col2, col3 = st.columns(3)
            d = col1.date_input("Date", value=date.today())
            ttype = col2.selectbox("Type", ["expense", "income"])
            amount = col3.number_input("Amount", min_value=0.0, step=5.0)
            desc = st.text_input("Description")
            suggested = analysis.auto_categorize(desc) if desc else "Uncategorized"
            cats = sorted(set(list(analysis.CATEGORY_RULES.keys()) + ["Uncategorized"]))
            default_idx = cats.index(suggested) if suggested in cats else cats.index("Uncategorized")
            category = st.selectbox("Category (auto-suggested)", cats, index=default_idx)
            if st.form_submit_button("Add"):
                if amount <= 0:
                    st.error("Amount must be greater than 0.")
                else:
                    db.add_transaction(d.isoformat(), ttype, amount, category, desc)
                    st.success("Transaction added.")
                    st.rerun()

    # CSV import / export
    with st.expander("\U0001F4C2 CSV import / export"):
        st.caption("CSV columns: date, type, amount, category, description "
                   "(type = income or expense). Category is auto-filled if blank.")
        up = st.file_uploader("Import CSV", type=["csv"])
        if up is not None and st.button("Import rows"):
            try:
                imported = pd.read_csv(up)
                count = 0
                for _, r in imported.iterrows():
                    desc = str(r.get("description", "") or "")
                    cat = str(r.get("category", "") or "").strip()
                    if not cat:
                        cat = analysis.auto_categorize(desc)
                    db.add_transaction(
                        str(pd.to_datetime(r["date"]).date()),
                        str(r["type"]).strip().lower(),
                        float(r["amount"]),
                        cat, desc, source="csv",
                    )
                    count += 1
                st.success(f"Imported {count} rows.")
                st.rerun()
            except Exception as e:  # noqa: BLE001 - surface any import error to user
                st.error(f"Import failed: {e}")
        if not df.empty:
            export = df[["date", "type", "amount", "category", "description"]].copy()
            export["date"] = export["date"].dt.date
            st.download_button("Export all transactions (.csv)",
                               export.to_csv(index=False),
                               file_name="akdphi_transactions.csv")

    st.divider()
    st.subheader("All transactions")
    if df.empty:
        st.caption("No transactions yet. Add one above or seed sample data.")
        return

    show = df[["id", "date", "type", "amount", "category", "description", "source"]].copy()
    show["date"] = show["date"].dt.date
    st.dataframe(show, hide_index=True, use_container_width=True)

    # Edit / delete a single transaction
    st.subheader("Edit or delete")
    ids = show["id"].tolist()
    sel = st.selectbox("Pick a transaction id", ids)
    row = df[df["id"] == sel].iloc[0]
    with st.form("edit_txn"):
        col1, col2, col3 = st.columns(3)
        d = col1.date_input("Date", value=row["date"].date())
        ttype = col2.selectbox("Type", ["expense", "income"],
                               index=0 if row["type"] == "expense" else 1)
        amount = col3.number_input("Amount", min_value=0.0, value=float(row["amount"]), step=5.0)
        cats = sorted(set(list(analysis.CATEGORY_RULES.keys()) + ["Uncategorized", row["category"]]))
        category = st.selectbox("Category", cats, index=cats.index(row["category"]))
        desc = st.text_input("Description", value=row["description"] or "")
        c1, c2 = st.columns(2)
        if c1.form_submit_button("Save changes"):
            db.update_transaction(int(sel), date=d.isoformat(), type=ttype,
                                  amount=amount, category=category, description=desc)
            st.success("Saved.")
            st.rerun()
        if c2.form_submit_button("Delete", type="secondary"):
            db.delete_transaction(int(sel))
            st.warning("Deleted.")
            st.rerun()


# ===========================================================================
# MEMBERS & DUES
# ===========================================================================
def page_members():
    st.title("Members & Dues")
    sem = semester()
    df = analysis.load_transactions_df()

    summary = analysis.dues_collection_summary(df=df)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Expected", money(summary["expected"]))
    c2.metric("Collected", money(summary["collected"]))
    c3.metric("Outstanding", money(summary["outstanding"]))
    c4.metric("Paid in full", f"{summary['members_paid']}/{summary['members_total']}")

    suggestion = analysis.suggested_dues_per_member(df=df)
    if suggestion["active_members"] > 0:
        current_dues = float(db.get_setting("default_dues", "0") or 0)
        with st.container(border=True):
            st.markdown("Suggested dues per member (to cover the budget)")
            sc1, sc2 = st.columns(2)
            sc1.metric("Suggested per member", money(suggestion["suggested_per_member"]))
            sc2.metric("Current default dues", money(current_dues))
            st.caption(md_safe(
                f"Based on {money(suggestion['budget_total'])} budgeted expenses "
                f"minus {money(suggestion['non_dues_income'])} expected from other "
                f"income, split across {suggestion['active_members']} active members."
            ))

    with st.expander("\u2795 Add a member"):
        with st.form("add_member", clear_on_submit=True):
            name = st.text_input("Name")
            email = st.text_input("Email")
            owed = st.number_input("Dues owed this semester", min_value=0.0,
                                   value=float(db.get_setting("default_dues", "120") or 120))
            if st.form_submit_button("Add member") and name:
                mid = db.add_member(name, email)
                db.set_member_dues(mid, sem, owed)
                st.success(f"Added {name}.")
                st.rerun()

    status = analysis.dues_status(df=df)
    if status.empty:
        st.caption("No members yet.")
        return

    st.subheader("Dues status")
    st.dataframe(
        status[["name", "status", "owed", "paid", "outstanding", "paid_in_full"]],
        hide_index=True, use_container_width=True,
    )

    st.subheader("Record a dues payment")
    members = db.list_members()
    name_to_id = {m["name"]: m["id"] for m in members}
    with st.form("record_dues", clear_on_submit=True):
        who = st.selectbox("Member", list(name_to_id.keys()))
        amt = st.number_input("Payment amount", min_value=0.0, step=10.0)
        when = st.date_input("Date", value=date.today())
        if st.form_submit_button("Record payment") and amt > 0:
            db.add_transaction(when.isoformat(), "income", amt, "Dues",
                               f"Dues payment - {who}", member_id=name_to_id[who])
            st.success("Payment recorded.")
            st.rerun()

    st.subheader("Outstanding balances")
    owing = status[status["outstanding"] > 0]
    if owing.empty:
        st.success("Everyone is paid in full!")
    else:
        st.dataframe(owing[["name", "owed", "paid", "outstanding"]],
                     hide_index=True, use_container_width=True)


# ===========================================================================
# BUDGET
# ===========================================================================
def page_budget():
    st.title("Budget vs. Actual")
    sem = semester()
    df = analysis.load_transactions_df()
    bva = analysis.budget_vs_actual(df=df)

    if not bva.empty:
        fig = go.Figure()
        fig.add_bar(x=bva["category"], y=bva["budget"], name="Budget")
        fig.add_bar(x=bva["category"], y=bva["actual"], name="Actual")
        fig.update_layout(barmode="group", height=380, margin=dict(t=10))
        st.plotly_chart(fig, use_container_width=True)
        st.dataframe(bva, hide_index=True, use_container_width=True)
    else:
        st.caption("No budget or spending data yet.")

    for w in analysis.budget_warnings(df=df):
        st.warning(md_safe(w))

    st.subheader("Set or update a budget")
    cats = sorted(set(list(analysis.CATEGORY_RULES.keys()) + ["Uncategorized"]))
    with st.form("set_budget", clear_on_submit=True):
        cat = st.selectbox("Category", cats)
        amt = st.number_input("Budget amount for the semester", min_value=0.0, step=25.0)
        if st.form_submit_button("Save budget"):
            db.set_budget(cat, sem, amt)
            st.success(f"Budget for {cat} set to {money(amt)}.")
            st.rerun()


# ===========================================================================
# FORECAST
# ===========================================================================
def page_forecast():
    st.title("Forecast to End of Semester")
    df = analysis.load_transactions_df()
    scenarios = forecasting.all_scenarios(df=df)

    eom = forecasting.end_of_month_balance(df=df)
    runway = forecasting.runway_months(df)
    runway_txt = "unlimited (net positive)" if runway == float("inf") else f"{runway} months"

    c1, c2, c3 = st.columns(3)
    c1.metric("Predicted end-of-month balance", money(eom))
    c2.metric("Normal end-of-semester", money(scenarios["normal"]["ending_balance"]))
    c3.metric("Runway at current burn", runway_txt)

    # Combined balance projection chart
    fig = go.Figure()
    for name, res in scenarios.items():
        proj = res["projection"]
        if not proj.empty:
            fig.add_scatter(x=proj["month"], y=proj["balance"],
                            mode="lines+markers", name=name.capitalize())
    fig.update_layout(height=400, margin=dict(t=10), yaxis_title="Projected balance ($)")
    fig.update_xaxes(dtick="M1", tickformat="%b %Y")
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("Scenario comparison")
    comp = pd.DataFrame([
        {"Scenario": n.capitalize(),
         "Start": res["start_balance"],
         "End of semester": res["ending_balance"],
         "Months": res["months"]}
        for n, res in scenarios.items()
    ])
    st.dataframe(comp, hide_index=True, use_container_width=True)
    st.caption("Optimistic: faster dues, leaner spending. "
               "Conservative: slower dues, higher spending. "
               "Edit assumptions in forecasting.py (SCENARIOS).")

    st.subheader("Recommended actions")
    for r in forecasting.recommendations(df=df):
        if r.startswith("HIGH"):
            st.error(md_safe(r))
        elif r.startswith("MEDIUM"):
            st.warning(md_safe(r))
        else:
            st.info(md_safe(r))

    st.divider()
    st.subheader("What if...?")
    st.caption("Stress-test the normal scenario against a specific risk.")
    c1, c2 = st.columns(2)
    exp_pct = c1.slider("Expenses increase by (%)", 0, 100, 0, step=5)
    delay_mo = c2.slider("Dues collection delayed by (months)", 0, 4, 0)
    whatif = forecasting.project("normal", df=df, expense_increase_pct=exp_pct,
                                 dues_delay_months=delay_mo)
    wc1, wc2 = st.columns(2)
    wc1.metric("End-of-semester balance (what-if)", money(whatif["ending_balance"]),
              delta=money(whatif["ending_balance"] - scenarios["normal"]["ending_balance"]))
    if not whatif["projection"].empty:
        fig = go.Figure()
        fig.add_scatter(x=scenarios["normal"]["projection"]["month"],
                        y=scenarios["normal"]["projection"]["balance"],
                        mode="lines+markers", name="Normal (baseline)")
        fig.add_scatter(x=whatif["projection"]["month"], y=whatif["projection"]["balance"],
                        mode="lines+markers", name="What-if")
        fig.update_layout(height=320, margin=dict(t=10), yaxis_title="Projected balance ($)")
        fig.update_xaxes(dtick="M1", tickformat="%b %Y")
        wc2.plotly_chart(fig, use_container_width=True)
    if whatif["ending_balance"] < 0:
        st.error("Under this what-if, the chapter would run out of money before "
                 "the end of the semester.")


# ===========================================================================
# RECURRING
# ===========================================================================
def page_recurring():
    st.title("Recurring Income & Expenses")
    st.caption("These templates feed the forecast as predictable monthly cash flow.")

    with st.expander("\u2795 Add a recurring item", expanded=False):
        with st.form("add_rec", clear_on_submit=True):
            col1, col2, col3 = st.columns(3)
            ttype = col1.selectbox("Type", ["expense", "income"])
            amount = col2.number_input("Amount", min_value=0.0, step=5.0)
            freq = col3.selectbox("Frequency", ["monthly", "weekly"])
            cats = sorted(set(list(analysis.CATEGORY_RULES.keys()) + ["Uncategorized"]))
            category = st.selectbox("Category", cats)
            desc = st.text_input("Description")
            if st.form_submit_button("Add") and amount > 0:
                db.add_recurring(ttype, amount, category, desc, frequency=freq)
                st.success("Recurring item added.")
                st.rerun()

    items = db.list_recurring()
    if items:
        st.dataframe(pd.DataFrame(items)[["id", "type", "amount", "category",
                                         "description", "frequency", "active"]],
                     hide_index=True, use_container_width=True)
        rid = st.selectbox("Select id to remove", [i["id"] for i in items])
        if st.button("Delete recurring item"):
            db.delete_recurring(int(rid))
            st.warning("Deleted.")
            st.rerun()
    else:
        st.caption("No recurring items yet.")

    st.divider()
    st.subheader("Suggested recurring items")
    st.caption("Detected from transactions that repeat with a similar amount "
              "roughly every week or month, but aren't set up above yet.")
    df = analysis.load_transactions_df()
    candidates = analysis.detect_recurring_candidates(df)
    if candidates.empty:
        st.caption("Nothing detected yet. Add a few more matching transactions "
                  "for this to kick in.")
    else:
        for i, r in candidates.iterrows():
            with st.container(border=True):
                cols = st.columns([3, 1])
                cols[0].write(
                    f"**{r['description'] or r['category']}** — {r['type']}, "
                    f"{money(r['avg_amount'])} {r['frequency']} "
                    f"({r['occurrences']} times seen)"
                )
                if cols[1].button("Add as recurring", key=f"add_rec_{i}"):
                    db.add_recurring(r["type"], r["avg_amount"], r["category"],
                                     r["description"], frequency=r["frequency"])
                    st.success("Added.")
                    st.rerun()


# ===========================================================================
# SETTINGS
# ===========================================================================
def page_settings():
    st.title("Settings")
    s = db.get_all_settings()
    with st.form("settings"):
        label = st.text_input("Semester label", value=s.get("semester_label", ""))
        col1, col2 = st.columns(2)
        start_bal = col1.number_input("Starting balance", value=float(s.get("starting_balance", "0") or 0))
        default_dues = col2.number_input("Default dues per member",
                                         value=float(s.get("default_dues", "120") or 120))
        col3, col4 = st.columns(2)
        sem_start = col3.date_input("Semester start",
                                    value=_safe_date(s.get("semester_start")))
        sem_end = col4.date_input("Semester end",
                                  value=_safe_date(s.get("semester_end")))
        deadline = st.date_input("Dues deadline", value=_safe_date(s.get("dues_deadline")))
        warn_pct = st.slider("Warn when a category reaches this % of budget",
                             50, 100, int(float(s.get("high_spend_warning_pct", "90") or 90)))
        if st.form_submit_button("Save settings"):
            db.set_setting("semester_label", label)
            db.set_setting("starting_balance", start_bal)
            db.set_setting("default_dues", default_dues)
            db.set_setting("semester_start", sem_start.isoformat())
            db.set_setting("semester_end", sem_end.isoformat())
            db.set_setting("dues_deadline", deadline.isoformat())
            db.set_setting("high_spend_warning_pct", warn_pct)
            st.success("Settings saved.")
            st.rerun()

    st.divider()
    st.subheader("Danger zone")
    st.caption("This permanently deletes ALL data and reseeds demo data.")
    if st.button("Reset & reseed sample data"):
        import sample_data
        sample_data.seed()
        st.success("Database reset with sample data.")
        st.rerun()


def _safe_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return date.today()


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------
PAGES = {
    "Dashboard": page_dashboard,
    "Transactions": page_transactions,
    "Members & Dues": page_members,
    "Budget": page_budget,
    "Forecast": page_forecast,
    "Recurring": page_recurring,
    "Settings": page_settings,
}
PAGES[page]()
