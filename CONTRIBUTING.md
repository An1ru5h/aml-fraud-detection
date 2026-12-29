# Adding to this project

The most useful thing to add is a **check**: one small file that looks for one thing in a case. No AI knowledge is needed.

## Write a check in three steps

**1. Add a file to `checks/`**, for example `checks/night_payment.py`:

```python
"""A payment made in the middle of the night."""
from checking import Fact


def check(case):
    if case.alert.time.hour < 5:
        yield Fact(f"The payment was made at {case.alert.time:%H:%M}.", [case.alert.id], "neutral")
```

**2. Try it:**

    python aml.py load examples/payments.csv --alerts examples/alerts.csv
    python aml.py checks PAY-1292

**3. Add a test** to `tests/test_checks.py`: one case where it should speak up, and one where it should stay quiet. Then run
`python -m pytest tests/test_checks.py`.

The AI, the API and the MCP server pick it up by themselves. For the website, also add the file's name to `FILES` in `src/browser.js`; a test
reminds you.

## What a check can use

| | |
|---|---|
| `case.alert` | The flagged payment: `id`, `time`, `sender`, `receiver`, `amount`, `currency`, `type`, `has_alert` |
| `case.payments(account)` | An account's payments up to 7 days before and after the alert, oldest first |
| `case.money_in(account)`, `case.money_out(account)` | The same, one direction only |

## Rules for a good check

- **State a fact, not a verdict.** "Received six payments just under 10,000", not "is structuring".
- **Name the payments that show it.** A fact without payments is refused.
- **Say what it points to:** `"suspicious"`, `"ordinary"` for an innocent explanation, or `"neutral"`. Checks that find innocent
  explanations are as welcome as the others.
- **Never claim an order inside one minute.** Times are only kept to the minute.
- **Don't send data anywhere.** Checks run on the user's own computer, on their real payments.

To keep a check private, put it in your own folder and set `AML_CHECKS` to that folder.

## Reporting a problem

Open an issue with the command you ran and the message you got. **Never include real payments, names, account numbers or keys.**
Change them first, or show it with the files in `examples/`.

## Changing the website's screens

They are in `web/`, written with React and Tailwind. You need [Node.js](https://nodejs.org) 22 or newer.

```
npm install
npm start        # builds, then shows the website at http://127.0.0.1:8080
npm test
```

`npm start` builds once, so run it again after a change. Browsers can't read JSX, so esbuild turns it into normal JavaScript.
The built files in `site/` are part of the repository, because GitHub Pages serves them as they are: run `npm run build` and commit them too.
