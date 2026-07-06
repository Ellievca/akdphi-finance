# aKDPhi UCF Finance Analyzer

A local, offline finance tool for the alpha Kappa Delta Phi chapter at UCF.
It runs entirely on your computer — no server, no internet, no accounts. All
data lives in a single file (`finance.db`) next to the app.

Built with **Python + Streamlit** (dashboard), **SQLite** (storage),
**Pandas** (analysis), and **Plotly** (charts).

---

## What it does

- **Dashboard** — current balance, income/expenses, financial health score,
  spending-by-category pie, monthly trend, dues progress, flagged transactions,
  and an auto-generated exec board report you can download.
- **Transactions** — add / edit / delete, with **auto-categorization** from the
  description. CSV import and export.
- **Members & Dues** — per-member dues owed / paid / outstanding, record
  payments, see who still owes, and a **suggested dues amount** worked
  backward from the budget (total budgeted expenses minus expected non-dues
  income, split across active members).
- **Budget vs. Actual** — set a budget per category and get warnings when
  spending nears or passes the limit.
- **Forecast** — month-by-month projection to the end of the semester under
  **optimistic / normal / conservative** scenarios, runway estimate,
  prioritized action recommendations, and an interactive **"What if...?"**
  panel (slide expenses up or delay dues collection to stress-test the plan).
  Adapted from the Wealthfront Path cash-flow methodology.
- **Recurring** — define repeating income (e.g., weekly fundraiser) and
  expenses (e.g., monthly HQ fees) that feed the forecast, plus
  **auto-detected suggestions** for recurring items found in your
  transaction history that you haven't set up yet.
- **Settings** — starting balance, semester dates, default dues, warning level.

---

## Setup (about 5 minutes)

1. **Install Python 3.10 or newer** from https://python.org (check
   "Add Python to PATH" on Windows).
2. Open a terminal in this folder (`akdphi_finance`).
3. (Recommended) create a virtual environment:
   ```bash
   python -m venv venv
   # Windows:
   venv\Scripts\activate
   # Mac/Linux:
   source venv/bin/activate
   ```
4. Install the requirements:
   ```bash
   pip install -r requirements.txt
   ```
5. Load demo data so you can explore immediately:
   ```bash
   python sample_data.py
   ```
6. Run the app:
   ```bash
   streamlit run app.py
   ```
   Your browser opens at http://localhost:8501.

---

## File structure

| File              | What it does                                            |
|-------------------|---------------------------------------------------------|
| `app.py`          | The Streamlit dashboard. **Run this.**                  |
| `database.py`     | SQLite tables and all create/read/update/delete logic.  |
| `analysis.py`     | Analysis engine: summaries, dues, budget, anomalies.    |
| `forecasting.py`  | 3-scenario projections, runway, recommendations.        |
| `sample_data.py`  | Wipes the DB and seeds realistic demo data.             |
| `requirements.txt`| Python packages to install.                             |
| `finance.db`      | Auto-created local database (your real data).           |

The code is split so all the math is testable on its own and the UI stays thin.

---

## Switching from demo data to your real chapter

1. In the app, go to **Settings** and set your real starting balance, semester
   label, semester dates, default dues, and dues deadline. Save.
2. Clear the demo data: the simplest way is to **stop the app, delete
   `finance.db`, and restart** (the app recreates an empty database). Then add
   your real data — *do not* run `sample_data.py` again (it reseeds demo data).
3. Add your members in **Members & Dues** (or import transactions via CSV).
4. Record real transactions, or **import** them from a spreadsheet:
   - Export your spreadsheet as CSV with columns:
     `date, type, amount, category, description`
   - `type` must be `income` or `expense`; `category` can be left blank to
     auto-categorize.
   - Use **Transactions → CSV import**.
5. Set your real budgets in **Budget**, and add **Recurring** items.

### Customizing categories and auto-categorization
Edit `CATEGORY_RULES` at the top of `analysis.py`. Each category lists keywords;
if a keyword appears in a transaction's description, that category is suggested.
Add your real vendors (e.g., a specific venue or fundraiser name).

### Customizing the forecast assumptions
Edit `SCENARIOS` at the top of `forecasting.py` to change how aggressively each
scenario assumes dues are collected (`dues_collect_rate`) and how much is spent
(`spend_multiplier`).

---

## How the forecast works (plain English)

Each month from now to semester end, the model adds expected inflows (recurring
income + a share of outstanding dues) and subtracts expected outflows (recurring
expenses + your recent average discretionary spending). It does this three times
with different assumptions to show a realistic range, estimates how long funds
last (runway), and recommends actions when a scenario looks risky.

---

## Future improvements

- Email dues reminders (e.g., via Gmail) to members with outstanding balances.
- Venmo/PayPal CSV reconciliation.
- Multi-semester comparison and year-over-year trends.
- Optional cloud deployment (Streamlit Community Cloud) for exec-board access.
- National HQ reporting export format.

---

*Built for the aKDPhi UCF treasury. Keep `finance.db` backed up — it holds all
your data.*
