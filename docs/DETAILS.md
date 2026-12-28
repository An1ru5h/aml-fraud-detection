# How it works, in detail

The short version is in [README.md](../README.md). Run every command from the project folder.

Finds suspicious transactions, explains them and drafts a case for a human to approve.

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

## Trying other models

    pip install lightgbm catboost
    python src/try_models.py data/HI-Small_Trans.csv

Tries several models on the same features and time split. The best is picked by its validation score
(PR-AUC, higher is better); the test columns are only for reporting.

| Model | Validation | Test | Alerts right | Laundering caught | False alarms |
|---|---|---|---|---|---|
| Graph model + LightGBM | 0.515 | 0.470 | 72% | 42% | 184 |
| Graph model | 0.480 | 0.435 | 65% | 40% | 242 |
| LightGBM | 0.387 | 0.341 | 52% | 32% | 338 |
| XGBoost | 0.387 | 0.335 | 45% | 34% | 477 |
| LightGBM, laundering x10 | 0.366 | 0.318 | 51% | 31% | 348 |
| CatBoost | 0.364 | 0.317 | 56% | 28% | 245 |
| CatBoost, laundering x10 | 0.356 | 0.306 | 45% | 32% | 452 |
| Random forest | 0.328 | 0.294 | 47% | 30% | 391 |
| Logistic regression | 0.035 | 0.025 | 6% | 5% | 871 |

The winner is the graph model and LightGBM giving their opinions together. Their mix was also chosen on the
validation period. Each model was trained with one seed. The live engine uses this pair (see "Live scoring"). The saved
alerts and the reports under test still come from the graph model alone.

## Results of the detection models

These are for the demo's models on IBM's synthetic data. They say nothing about how well it works on yours.

Tested on the newest 20% of the data: 1,015,751 payments, 1,143 of them laundering. From this file, models learned only from older payments,
and the best one was picked on a separate validation period.

| Model | PR-AUC | Alerts that were right | Laundering caught | False alarms |
|---|---|---|---|---|
| **New graph model + LightGBM (used here)** | **0.503** | **71%** | **45%** | **206** |
| New graph model alone | 0.496 | 74% | 43% | 175 |
| First graph model + LightGBM | 0.470 | 72% | 42% | 184 |
| First graph model alone | 0.435 | 65% | 40% | 242 |
| LightGBM alone | 0.341 | 52% | 32% | 338 |
| XGBoost, the starting point | 0.335 | 45% | 34% | 477 |

The new graph model first learned from IBM's bigger file, 32 million payments from a separate simulated world, and then from
this one. After the bigger file alone it already scored 0.487 on this file's validation period, against 0.480 for the first
model, which had learned from this file.

PR-AUC measures how well a model finds rare cases; random guessing would score about 0.001. Replaying the whole test
period one payment at a time raises exactly the same 716 alerts as scoring it all at once.

Each model was trained with one random seed, so small differences could change if they were trained again.

## Learning from the bigger file

`notebooks/train_on_kaggle.ipynb` runs `src/train_big.py` on a free Kaggle GPU. It learns from HI-Medium (31.9 million payments), then
from HI-Small's training period, and is tested on the same period as every other model. No payment is in both files.

| Model | Validation | Test | Alerts right | Laundering caught | False alarms |
|---|---|---|---|---|---|
| Graph model, HI-Small only | 0.480 | 0.435 | 65% | 40% | 242 |
| Graph model, HI-Medium then HI-Small | 0.547 | 0.496 | 74% | 43% | 175 |
| The same, with LightGBM | 0.555 | 0.503 | 71% | 45% | 206 |

It took 42 minutes. To use the result, put the files from `results.zip` in `reports/` and run
`python src/team.py data/HI-Small_Trans.csv --graph gnn_big`. This was one run with one seed.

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

Result on 24 alerts (15 laundering, 9 false alarms), both with `openai/gpt-oss-120b`:

| | A | B |
|---|---|---|
| Laundering: escalate / needs more information | 1 / 14 | 6 / 9 |
| False alarm: escalate / needs more information | 3 / 6 | 3 / 6 |
| Reports with an id or amount not in the evidence | 2 | 1 |
| Tokens per case | 3,955 | 26,188 |

Neither version closed a case. Version B gives a clear answer more often, but its 9 escalations were right 6 times, and picking 9 of these
alerts at random would be right at least 6 times in about 55% of tries. So this is not evidence that it can tell the two apart.

## Live scoring (a real-time simulation)

`src/live.py` scores payments one at a time as they arrive, using only earlier payments. There is no
real bank feed: it replays the test period of IBM's synthetic data as if it were happening now.

```
python src/team.py data/HI-Small_Trans.csv
python src/live.py replay
```

`team.py` is needed once, after training: it sets up the graph model and LightGBM to decide together. To use
the graph model alone, run `live.py prepare data/HI-Small_Trans.csv` once and add `--name gnn` to `replay`. `replay` runs 5 minutes of payments every second; change that with
`--speed` (60 = one minute a second, 0 = as fast as possible). Press Ctrl+C to stop. It writes to `reports/live/`
only, so it doesn't touch the alerts or reports under review.

**On screen:** run `streamlit run app/review.py`, open **Live** in the menu and press **Start**. It shows payments
arriving, the cases they form and a money map that grows. You can record a decision (saved to
`reports/live/decisions.jsonl`) and type in your own payment to see its score. **Investigate with AI** runs version B on the open case, using only what had happened by the replay's time. It needs
`GROQ_API_KEY`, and progress is saved if the free limit runs out.

Check: replaying the whole test period (1,015,751 payments) raised the same alerts as scoring the whole file at
once: 716 alerts for the pair used now, and 697 for the first graph model alone.

## Results and Power BI

The review screen has a second page, **Model performance**, which compares the two models and,
once version B has done every test case, the two AI investigators. It uses the true answers, so
finish reviewing before you open it.

    python src/results.py

writes the same results to `reports/powerbi/` as CSV files for Power BI: `models`,
`review_budget`, `payment_types` and `alerts` (one row per alert, with its case and outcome).
Amounts are in different currencies, so don't add them together.

## The demo data

`python src/make_demo.py` cuts the small demo out of the full data after a full replay (`python src/live.py replay --speed 0`).
What it keeps, and the data licence, are in [demo/README.md](../demo/README.md).
