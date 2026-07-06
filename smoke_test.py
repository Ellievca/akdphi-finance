"""Quick correctness check of the non-UI logic (no Streamlit needed)."""
import sample_data
import analysis
import forecasting
import database as db

sample_data.seed()
df = analysis.load_transactions_df()

print("\n--- CORE ---")
print("rows:", len(df))
print("balance:", analysis.current_balance(df))
print("totals:", analysis.totals(df))

print("\n--- CATEGORY (expense) ---")
print(analysis.category_summary(df, "expense").to_string(index=False))

print("\n--- MONTHLY ---")
print(analysis.monthly_summary(df).to_string(index=False))

print("\n--- DUES ---")
print(analysis.dues_collection_summary(df=df))

print("\n--- BUDGET VS ACTUAL ---")
print(analysis.budget_vs_actual(df=df).to_string(index=False))

print("\n--- WARNINGS ---")
for w in analysis.budget_warnings(df=df):
    print(" -", w)

print("\n--- ANOMALIES ---")
print(analysis.detect_anomalies(df).to_string(index=False))

print("\n--- SUGGESTED DUES PER MEMBER ---")
print(analysis.suggested_dues_per_member(df=df))

print("\n--- RECURRING CANDIDATES ---")
print(analysis.detect_recurring_candidates(df).to_string(index=False))

print("\n--- HEALTH ---")
print(analysis.health_assessment(df=df))

print("\n--- FORECAST (all scenarios) ---")
for name, res in forecasting.all_scenarios(df=df).items():
    print(f"{name:>12}: start {res['start_balance']:>9.2f} -> end {res['ending_balance']:>9.2f} "
          f"({res['months']} mo)")
print("runway:", forecasting.runway_months(df))
print("end-of-month:", forecasting.end_of_month_balance(df=df))

print("\n--- WHAT-IF (normal, +20% expenses, dues delayed 2mo) ---")
whatif = forecasting.project("normal", df=df, expense_increase_pct=20, dues_delay_months=2)
print("ending balance:", whatif["ending_balance"])

print("\n--- RECOMMENDATIONS ---")
for r in forecasting.recommendations(df=df):
    print(" -", r)

print("\n--- REPORT ---")
print(analysis.generate_report(df=df))

print("\nEMPTY-DB SAFETY CHECK")
db.reset_database(); db.init_db()
edf = analysis.load_transactions_df()
print("empty balance:", analysis.current_balance(edf))
print("empty totals:", analysis.totals(edf))
print("empty forecast normal end:", forecasting.project('normal', df=edf)['ending_balance'])
print("empty recommendations:", forecasting.recommendations(df=edf))
print("\nALL CHECKS RAN")
