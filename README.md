<!-- readme-gen:start:hero -->
# AI Payment Investigator

**Follow suspicious money, get the facts, and draft the case. A person makes the decision.**
<!-- readme-gen:end:hero -->

<!-- readme-gen:start:badges -->
![License: MIT](https://img.shields.io/badge/license-MIT-22C55E?style=flat-square)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Works with MCP](https://img.shields.io/badge/works%20with-MCP-6E56CF?style=flat-square)
![Status: learning project](https://img.shields.io/badge/status-learning%20project-F59E0B?style=flat-square)
<!-- readme-gen:end:badges -->

<!-- readme-gen:start:hook -->
When a payment is flagged as possible money laundering, someone has to work out what happened: who paid whom, how fast the money
moved, and whether there is an innocent explanation. This open-source tool does that groundwork on your own payment records. Code
works out the facts, AI drafts the report, and a person decides.
<!-- readme-gen:end:hook -->

![The live demo screen, showing new alerts, a case summary and a map of the money](docs/live-screen.png)

*The live demo, running on IBM's synthetic data. No real people, banks or money. [Watch the 1-minute video](docs/demo-video.mp4).*

## Try it now, with no install

**[Open the Payment investigator](https://an1ru5h.github.io/aml-fraud-detection/)**, then press **Open the example**, or choose your own Excel or CSV
file.

![A 3D map of the money: six senders pay Lakeside Trading, and 27,400 comes back to Sender 1. Taller blocks received more](docs/payment-checker.png)

**Your file never leaves your computer.** There is no server: the checks run inside your browser tab, the page is blocked from sending data
to other sites, and closing the tab deletes everything. The first visit downloads about 20 MB, so it can take up to a minute.

<!-- readme-gen:start:quick-start -->
## Quick start for developers

You need Python 3.10 or newer. No AI key is needed for this part.

```bash
git clone https://github.com/An1ru5h/aml-fraud-detection.git
cd aml-fraud-detection
pip install -r requirements-tool.txt
python aml.py load examples/payments.csv
```

It reads 476 invented payments and raises 3 alerts. The last one, shortened:

```text
ALERT PAY-1301  Northgate Imports -> Sender 1  27,400.00 AUD
 - [suspicious] Money went Sender 1 to Lakeside Trading to Northgate Imports to Sender 1,
   ending where it started, 9 hours 0 minutes later.
 - [suspicious] Northgate Imports received 28,000.00 AUD, then sent 27,400.00 AUD, 98% of it.
```

The same file holds a payroll that pays 18 people in one minute. It is left alone.
<!-- readme-gen:end:quick-start -->

## Use your own payments

| You have | Do this |
|---|---|
| An Excel or CSV file, and no wish to type commands | [Open the website](https://an1ru5h.github.io/aml-fraud-detection/) |
| A CSV or Excel file | `python aml.py load bank.csv` |
| A system that also flags payments | `python aml.py load bank.csv --alerts flagged.csv` |
| A system that keeps saving new files | `python aml.py watch FOLDER` |
| An app that can send each payment | `python aml.py serve --find-alerts` ([the API](#the-api)) |
| Claude, or another AI app | [Connect it](#ask-claude) and ask *"Check my payments"* |

Each payment needs an id, time, sender, receiver, amount and currency. Common column names are recognised. If yours are different,
say which is which:

```bash
python aml.py load bank.csv --columns "id=Txn No,sender=Debit Party" --currency AUD --dates day-first
```

It stops instead of guessing when something is unclear, such as whether 03/04/2026 is in March or April. A personal bank statement
won't load, because it has one account and no separate sender and receiver.

Then look closer at any payment:

```bash
python aml.py checks PAY-1301         # the facts, worked out by code
python aml.py investigate PAY-1301    # a report drafted by AI (needs a key, see below)
```

<!-- readme-gen:start:architecture -->
## How it works

```mermaid
flowchart LR
    A[Your payments] --> B[Checks<br/>code]
    B --> C[Alert and<br/>linked alerts]
    S[Your own<br/>alert system] --> C
    C --> D[Look things up,<br/>draft a report<br/>AI]
    D --> E[Verify ids<br/>and amounts<br/>code]
    E --> F[Look for<br/>mistakes<br/>AI]
    F --> G[Decide<br/>a person]
```

AI is used for two steps only: writing the report, and looking for mistakes in it. Everything that can be exact is code, because
code is free, repeatable and easy to test. Nothing in the tool can approve or close a case.

**The checks** are small Python files in [`checks/`](checks). Each one states a fact and names the payments that show it:

| Check | Looks for |
|---|---|
| `came_back` | Money that returns to where it started |
| `passed_on` | Money that comes in and mostly leaves again within a day |
| `just_under_limit` | Several payments just under a round limit, such as 10,000 |
| `many_accounts` | One account dealing with many others within a day |
| `other_alerts` | Other alerts on the same accounts |
| `usual_payment` | An innocent explanation, such as a payroll or a regular payment |

**Add your own** by writing one file. [CONTRIBUTING.md](CONTRIBUTING.md) shows how in three steps.
<!-- readme-gen:end:architecture -->

## AI reports

Reports use Groq by default. Get a free key from [console.groq.com](https://console.groq.com), save it, and open a new terminal:

```bash
setx GROQ_API_KEY "your key"          # Windows
export GROQ_API_KEY="your key"        # Mac or Linux
```

To use another service, or a model on your own computer, set `AML_AI_URL` and `AML_AI_MODEL` to a server that accepts OpenAI-style chat
requests with tools. This has been tested only with a stand-in server, not a real local model.

**Read every report critically.** In the first real run, the AI rightly said to escalate, but wrote that money moved "within minutes"
when it took over two hours. The checks and the second AI step were added because of that. They make such mistakes less likely, not
impossible.

## Ask Claude

The MCP server lets an AI app look through your records itself. For Claude Code, load your payments, then run this from the project
folder:

```bash
claude mcp add payments -- python aml.py mcp
```

Then ask *"Check my payments. Is there anything I should look at?"* It reads the records fresh each time, so it sees payments that
arrived a moment ago. Its tools can only read. If it doesn't connect, use full paths to Python and to `aml.py`.

## The API

`python aml.py serve` prints a link to a page where you can try every request in your browser. Click **Authorize** there and paste the
key that `python aml.py key` shows.

| Request | What it does |
|---|---|
| `POST /v1/payments` | Add payments. Sending one twice is safe |
| `POST /v1/alerts` | Flag a payment, and get the case it belongs to |
| `GET /v1/alerts` | List the alerts. Add `?newest=true` for the latest first |
| `GET /v1/alerts/{id}/case` | The linked alerts and accounts |
| `GET /v1/alerts/{id}/evidence` | What both accounts did in the 24 hours before and after |
| `GET /v1/payments/{id}/checks` | The facts about any payment |
| `GET /v1/payments/{id}/trail` | Where the money may have gone, or come from |
| `GET /v1/accounts?account=...` | Who an account pays and is paid by |
| `POST /v1/alerts/{id}/investigation` | Ask the AI for a report. Collect it with `GET` |

Only your own computer can reach it by default. Before you change that with `--host`, put it behind HTTPS and set your own
`AML_API_KEY`. There is one key for everyone, no user accounts and no request limits.

## Your data

Payments stay on your computer or server until you use AI. An AI report sends the payments it looks at to the AI service you chose, and
Claude or another connected app receives whatever it reads. Only load records you are allowed to use.

## Try the live demo

The demo shows a second way to find alerts: models trained on IBM's synthetic data, scoring payments as they arrive.

```bash
python run_demo.py
```

The first run installs about 1 GB into its own folder and takes a few minutes. When the page opens, press **Start**, wait about 20
seconds, then press **Open the biggest case**.

## How well it works

Everything here was measured on IBM's synthetic data. It says nothing about how well the tool would work on yours.

**Finding laundering with the trained models (the demo).** Tested on the newest 1,015,751 payments, 1,143 of them laundering:

| Model | PR-AUC | Alerts that were right | Laundering caught | False alarms |
|---|---|---|---|---|
| XGBoost, the starting point | 0.335 | 45% | 34% | 477 |
| **Graph model + LightGBM, used in the demo** | **0.503** | **71%** | **45%** | **206** |

PR-AUC measures how well a model finds rare cases; random guessing would score about 0.001. [All six models are compared
here](docs/DETAILS.md#results-of-the-detection-models).

**Finding laundering with the checks (your own data).** They flagged 4% of laundering payments, and 0.6% of a sample of normal ones. They
catch plain patterns and miss most of the rest. The trained models aren't used on your data, because they have only seen synthetic payments.

**Do lookups make the AI's reports better?** The same AI model wrote reports on 24 alerts, with and without looking things up:

| | Without lookups | With lookups |
|---|---|---|
| Laundering it escalated | 1 of 15 | **6 of 15** |
| False alarms it escalated | 3 of 9 | 3 of 9 |
| Cases it left undecided | 20 of 24 | 15 of 24 |
| Text used per case (tokens) | 3,955 | 26,188 |

Lookups helped it commit to an answer more often, at over 6 times the cost. **This doesn't show that it can tell laundering from false
alarms:** picking 9 of these 24 alerts at random would do as well about half the time. The test was run before the checks and the second
AI step were added.

## What it can't do

- **It can't replace a bank's detection system.** Even the trained models miss 55% of the laundering, and they caught none of the 144
  laundering payments that were not sent by ACH.
- **It can't prove anything.** An alert is a lead, and a score is only an order to look at things in.
- **It doesn't connect to banks.** You bring the payments.
- **It isn't a compliance product.** Real use would need testing on real cases, along with security, privacy and legal checks.

<!-- readme-gen:start:tree -->
## What is where

```text
index.html      the website
web/            its screens (React and Tailwind); npm run build turns them into site/
site/           the built screens, which index.html loads
aml.py          every command for your own payments
checks/         the checks, one small file each
src/            the API, MCP server, AI investigator and model training
app/            the review and live screens
demo/           the small dataset and trained models for the demo
examples/       invented payments to try
notebooks/      training on a free Kaggle GPU
tests/          run them with: python -m pytest
```
<!-- readme-gen:end:tree -->

[How each part works, and how to train the models yourself](docs/DETAILS.md)

## Contributing

The most useful thing to add is a new check, and you don't need to know any AI to write one. Start with
[CONTRIBUTING.md](CONTRIBUTING.md). Never put real payments, names or keys in an issue.

<!-- readme-gen:start:footer -->
## License

The code is under the [MIT licence](LICENSE). The demo data comes from IBM and has [its own licence](demo/README.md).
<!-- readme-gen:end:footer -->
