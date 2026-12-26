# AI Financial Crime Investigator

Finds suspicious transactions, explains them and drafts a case for a human to approve.

**Status:** step 2 of 5, the graph neural network.

## Setup (Windows)

    python -m venv .venv
    .venv\Scripts\activate
    pip install torch --index-url https://download.pytorch.org/whl/cu128
    pip install -r requirements.txt

The first `pip` line installs PyTorch with NVIDIA GPU support. Without an NVIDIA GPU,
skip it; the second line installs the CPU version, which works but trains slowly.

## Check that it runs, using fake data

    python -m pytest
    python src/make_sample.py
    python src/train_baseline.py data/sample_fake.csv
    python src/train_gnn.py data/sample_fake.csv

Scores on the fake data mean nothing. It only tests the code.

## Run on the real data

1. On Kaggle, find "IBM Transactions for Anti Money Laundering (AML)".
2. Download only `HI-Small_Trans.csv` and put it in `data/`.
3. Run `python src/train_baseline.py data/HI-Small_Trans.csv`
4. Run `python src/train_gnn.py data/HI-Small_Trans.csv`

Results go to `reports/baseline.json` and `reports/gnn.json`. Run the baseline first:
`gnn.json` then includes its XGBoost scores, for comparison.

## Design choices

- **Split by time:** train on the oldest 60%, tune on the next 20%, test on the newest 20%.
- **No looking ahead:** features use only the 24 hours before each transaction.
- **Thin final days are dropped:** they can be nearly all laundering, which inflates scores.
- **No plain accuracy:** laundering is rare, so PR-AUC, precision and recall are reported.

## The graph neural network

Accounts are nodes and transactions are edges; the model scores each transaction.

- **Neighbourhood:** for a transaction from A to B, the newest 16 transactions in the
  24 hours before it of each kind: A sending, A receiving, B sending, B receiving.
  Same-minute transactions are left out, as with the baseline features.
- **Message passing:** each neighbour is encoded from its baseline features, tagged with
  how long ago it was and whether it involves the other account, then pooled with
  attention. Labels of earlier transactions are never used.
- **Same rules as the baseline:** same split, same threshold rule and same scores, so the
  two can be compared directly.

Test whether it relies on payment format, which may be a quirk of the synthetic data:

    python src/analyze_baseline.py data/HI-Small_Trans.csv
    python src/train_gnn.py data/HI-Small_Trans.csv --drop payment_format --name gnn_no_format

## Looking further back

The graph model looks at the 24 hours before each transaction. To try 7 days:

    python src/train_gnn.py data/HI-Small_Trans.csv --window-hours 168 --name gnn_7d
    python src/compare_models.py

Choose between models by their validation score, not their test score.

## The AI investigator

For each alert, Claude explains why it looks suspicious and drafts a case report for a
person to approve or reject.

1. `python src/alerts.py data/HI-Small_Trans.csv` scores every transaction with the graph
   model and writes an evidence pack per alert to `reports/alerts.json`: the transaction,
   its score, the features, and the sender's and receiver's transactions in the 24 hours
   before and after it. True labels go to a separate file the investigator never sees.
2. Sign in to the Claude API: `ant auth login`, or set `ANTHROPIC_API_KEY`.
3. `python src/investigator.py --limit 5` drafts reports for the 5 highest-scoring alerts
   into `reports/cases/`. Each call costs money, so start small; alerts that already have
   a report are skipped.

Each report gives a summary, risk level, recommendation (escalate, close or needs more
information), the patterns seen, findings with the transaction ids behind them, mitigating
factors, next steps and a draft narrative. Cited ids that are not in the evidence are
flagged. The data is synthetic; real customer data would need a data agreement before
being sent to any outside service.

## The review screen

    streamlit run app/review.py

A person reads each drafted case and approves or rejects it. The screen shows the AI's
report next to the evidence, with the transactions it cites highlighted, so every claim
can be checked. A decision needs the reviewer's name and a reason, approving needs two checks ticked, and the narrative can
be edited first. Every decision is kept, in the case's history and in
`reports/cases/_decisions.jsonl`, so changing one later never erases the earlier one.
The true labels are never shown: reviewers judge the evidence, not the answer key.

Alerts that share an account within 24 hours are shown as one case per ring, with a picture of
how the money moved. A decision covers the report being read plus any linked alerts the reviewer
picks, and each of those gets its own entry in the decision log.

## The MCP server

Lets Claude, or any other app that supports MCP, investigate the alerts itself.

1. `pip install -r requirements.txt`
2. `python src/ledger.py data/HI-Small_Trans.csv` builds `data/ledger.db` once (about 500 MB,
   under a minute or two). The laundering labels are never copied into it.
3. Connect it to Claude Code, from the project folder:

       claude mcp add aml -- .venv\Scripts\python.exe src\mcp_server.py

| Tool | What it does |
|---|---|
| `list_alerts` | Lists the model's alerts, highest score first |
| `get_evidence` | Gets one alert's evidence pack |
| `related_alerts` | Finds alerts that share an account within 24 hours |
| `account_activity` | Lists an account's transactions |
| `account_summary` | Shows who an account pays and is paid by, and the largest payments |
| `trace_money` | Follows money forward or backward, up to 5 steps |
| `check_report` | Checks that every transaction id and amount in a report is real |

Every tool only reads. There is no tool to approve or close a case, because a person does
that. `trace_money` links payments by timing and amount, which is a lead, not proof.

## Version B: the AI looks things up

`investigator.py` (version A) reads one evidence pack and writes one report. `agent.py`
(version B) starts from the same pack, instructions and AI model, then chooses up to 6 lookups
in the ledger, writes the report, and gets one chance to fix any id or amount it was never shown.

    python src/agent.py --ids reports/eval_ids.txt --limit 1
    python src/compare_versions.py

Reports go to `reports/cases_b/`. Progress is saved after every step, so when the free daily
quota runs out, run the same command again later. `compare_versions.py` scores both versions on
the alerts they have both done.

## Results and Power BI

The review screen has a second page, **Model performance**, which compares the two models and,
once version B has done every test case, the two AI investigators. It uses the true answers, so
finish reviewing before you open it.

    python src/results.py

writes the same results to `reports/powerbi/` as CSV files for Power BI: `models`,
`review_budget`, `payment_types` and `alerts` (one row per alert, with its case and outcome).
Amounts are in different currencies, so don't add them together.

## Roadmap

1. XGBoost baseline
2. Graph neural network
3. Investigator agent, then a small review screen
4. Test the agent's reports
5. Federated learning across banks
