# AI Payment Investigator

**An open-source investigator for suspicious payments.** Bring your own payments and alerts. It follows the money, writes a
report with evidence, and checks the AI's payment ids and amounts. A person makes the decision.

![The live screen](docs/live-screen.png)

[Watch the 1-minute demo](docs/demo-video.mp4) of the live screen. It uses IBM's synthetic data: no real people, banks or
money are involved.

| You want to | Use |
|---|---|
| Investigate alerts from your own system | [Your own data](#use-it-on-your-own-data) |
| Check payments as they arrive | [Live use](#live-use) |
| Build it into your app | [The API](#the-api) |
| Ask Claude or another AI app about your alerts | [The MCP server](#the-mcp-server) |
| See it working in a few minutes | [The live demo](#try-the-live-demo) |

## Use it on your own data

You need Python 3.10 or newer, a CSV of payments, and, if you have one, a CSV of the ones your system flagged. To try it
first, use the invented files in `examples/`:

    git clone https://github.com/An1ru5h/aml-fraud-detection.git
    cd aml-fraud-detection
    pip install -r requirements-tool.txt
    python aml.py load examples/payments.csv --alerts examples/alerts.csv
    python aml.py serve

Payments need an id, time, sender, receiver, amount and currency. Common column names are recognised, and it prints which
column it used for what. If yours are different, say so:

    python aml.py load bank.csv --alerts flagged.csv --columns "id=Txn No,sender=Debit Party" --currency AUD --dates day-first

It stops instead of guessing when something is unclear, such as whether 03/04/2026 is in March or April. Times are kept
to the minute.

See the facts about one payment, or ask the AI for a report:

    python aml.py checks PAY-1292
    python aml.py investigate PAY-1292

## Live use

**From files.** Watch a folder, and let your system save its payment exports there. New files, and files that grow, are read
within seconds:

    python aml.py watch C:\bank-exports --currency AUD --dates day-first

**From your app.** Send each payment to the API as it happens:

    python aml.py serve --find-alerts

Either way, every new payment goes through the checks, and an alert is raised when one completes a suspicious pattern. The AI
is not asked until you ask it.

**Alerts found this way are simple leads.** In a test on 1.5 million of IBM's synthetic payments, the checks flagged only 4%
of the laundering payments, and 0.6% of a sample of normal ones. They find plain patterns, such as money going in a circle within a day. They don't replace a bank's own detection
system. If you have one, send its alerts too. The trained model in this project does better on IBM's data, but it isn't used here,
because it has only ever seen synthetic payments.

**What it can't read:** each payment needs a sender and a receiver, so a personal bank statement, with one account and plus or minus
amounts, won't load. It doesn't connect to banks by itself. Only load records you are allowed to use, and remember that asking an AI
sends the payments it looks at to that AI's company.

## How an investigation works

An alert needs seven jobs done. Only two of them use AI, because code is exact, free and easy to test.

| Job | Done by |
|---|---|
| Link the alert to related ones | Code |
| Examine the payments: time gaps, totals, amounts just under a limit | Code, in [`checks/`](checks) |
| Follow the money, and spot it coming back | Code, in [`checks/`](checks) |
| Look for innocent explanations, such as a payroll | Code, in [`checks/`](checks) |
| Look things up and write the report | **AI** |
| Look for mistakes in the report | Code for ids and amounts, then a **second AI step** for the claims |
| Decide | A person |

**Add your own check.** Each one is a small Python file that states a fact and the payments that show it. Copy one, change it, and the
AI, the API and the MCP server all use it. [CONTRIBUTING.md](CONTRIBUTING.md) shows how.

## The API

`python aml.py serve` prints a link to a page where you can try every request in your browser. Click **Authorize** there and
paste your key, which `python aml.py key` shows. It is made once and kept in `data/mine/`, which Git ignores.

| Request | What it does |
|---|---|
| `POST /v1/payments` | Add payments. Sending one twice is safe |
| `POST /v1/alerts` | Flag a payment, and get the case it belongs to |
| `GET /v1/alerts/{id}/case` | The linked alerts and accounts |
| `GET /v1/payments/{id}/checks` | Exact facts about any payment, worked out by code |
| `GET /v1/alerts/{id}/evidence` | What both accounts did in the 24 hours before and after |
| `GET /v1/payments/{id}/trail` | Where the money may have gone, or come from |
| `GET /v1/accounts?account=...` | Who an account pays and is paid by |
| `POST /v1/alerts/{id}/investigation` | Ask the AI for a report. Collect it with `GET` |

    curl -X POST http://127.0.0.1:8000/v1/alerts/PAY-1292/investigation -H "X-API-Key: YOUR KEY"

No request approves or closes a case.

**Read every report critically.** In the first real run on the example files, the AI rightly recommended escalating the case, but it
said money moved on "within minutes" when it took over two hours, and missed that six incoming payments were all just under 10,000.
The checks and the second AI step were added because of that. They make such mistakes less likely, not impossible.

**Where your data goes.** Your payments stay on your computer or server, except when you ask for an AI report: then the
payments around that alert are sent to the AI service. That is Groq by default (save a free key as `GROQ_API_KEY`). To keep
everything on your own machine, set `AML_AI_URL` and `AML_AI_MODEL` to a local server that accepts OpenAI-style chat
requests with tools. That route has been tested only with a stand-in server, not a real local model.

**Before others can reach it:** only your own computer can by default. If you change that with `--host`, put it behind
HTTPS and set your own `AML_API_KEY`. There is one key for everyone, no user accounts and no request limits.

## The MCP server

It lets an AI app look through your alerts itself. For Claude Code, from the project folder, after loading your data:

    claude mcp add payments -- python aml.py mcp

Then ask *"Check my payments. Is there anything I should look at?"*, or pick `check_my_payments` from the `/` menu. It reads your
records fresh each time, so it also sees payments that arrived a moment ago. If it can't connect, use full paths to Python and to `aml.py`. Every tool only reads, and what it reads is sent to the AI
app you use.

## Try the live demo

This shows the whole flow on synthetic data, with models that find the alerts. There is no data to download and no training.

    python run_demo.py

The first run installs what it needs into its own folder, which takes a few minutes. Then the live screen opens in
your browser: press **Start**, wait about 20 seconds, and press **Open the biggest case**.

**To use the AI investigator** (optional), get a free key from [console.groq.com](https://console.groq.com), save it, and
start the demo again from a new window:

    setx GROQ_API_KEY "your key"          (Windows)
    export GROQ_API_KEY="your key"        (Mac or Linux)

Never put the key in a file that you share.

## How the live demo works

1. **Score.** Two models rate each payment using only what happened before it: a graph neural network that looks at who
   paid whom, and LightGBM, which looks at the payment's own details.
2. **Link.** Alerts that share an account within 24 hours become one case, with a map of the money.
3. **Investigate.** An AI chooses up to 6 lookups in the payment records and drafts a report. Code then checks
   that every payment id and amount in the report was in the evidence.
4. **Decide.** A person escalates, asks for more information or closes the case, with a reason. The AI can't decide.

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

A test of whether the AI's lookups make its reports better is still running, so there is no result to report yet.

## What it can't do

- **It misses 55% of the laundering.** It caught none of the 144 laundering payments that were not sent by ACH.
- **It learned from synthetic data.** It would need training on a bank's own data before any real use, along with
  security, privacy and legal checks.
- **An alert is a lead, not proof,** and the score is a ranking, not a probability.
- Each model was trained with one random seed, so small differences could change if they were trained again.

## More

- [How each part works, and how to train it yourself](docs/DETAILS.md)
- [The MCP server for the IBM data](docs/DETAILS.md#the-mcp-server)
- [Where the demo data comes from, and its licence](demo/README.md)

This is a learning project, not a compliance product. The code is under the [MIT licence](LICENSE); the demo data has
[its own](demo/README.md).
