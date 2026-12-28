"""Several payments just under a round limit, which can be a way to avoid being noticed.

Limits differ by country and payment type, so change LIMITS to fit yours. 10,000 is a common one for cash."""
from datetime import timedelta

from checking import Fact, money

LIMITS = {"default": 10_000}
CLOSE = 0.90   # from 90% of the limit up to just below it
AT_LEAST = 3


def check(case):
    for account in (case.alert.sender, case.alert.receiver):
        for way, payments in (("received", case.money_in(account)), ("sent", case.money_out(account))):
            near = [p for p in payments if abs(p.time - case.alert.time) <= timedelta(days=1)
                    and CLOSE * LIMITS.get(p.currency, LIMITS["default"]) <= p.amount < LIMITS.get(p.currency, LIMITS["default"])]
            for currency in sorted({p.currency for p in near}):
                some = [p for p in near if p.currency == currency]
                if len(some) >= AT_LEAST:
                    low, high = min(p.amount for p in some), max(p.amount for p in some)
                    yield Fact(f"{account} {way} {len(some)} payments between {money(low, currency)} and {money(high, currency)}, all just under "
                               f"{LIMITS.get(currency, LIMITS['default']):,}, within a day of the alert.", [p.id for p in some], "suspicious")
