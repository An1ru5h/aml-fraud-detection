"""Money that comes into an account and mostly leaves again within a day."""
from datetime import timedelta

from checking import Fact, gap, money


def check(case):
    for account in (case.alert.sender, case.alert.receiver):
        for currency in sorted({p.currency for p in case.money_out(account)}):
            out = [p for p in case.money_out(account) if p.currency == currency and abs(p.time - case.alert.time) <= timedelta(days=1)]
            if not out:
                continue
            first = out[0].time
            came = [p for p in case.money_in(account) if p.received_currency == currency and first - timedelta(days=1) <= p.time <= first]
            total_in, total_out = sum(p.received for p in came), sum(p.amount for p in out)
            if not came or not 0.8 * total_in <= total_out <= 1.05 * total_in:
                continue
            last = came[-1].time
            order = ("They started in the same minute, so which came first is unknown." if last == first
                     else f"The first went out {gap(last, first).replace('later', 'after the last came in')}.")
            yield Fact(f"{account} received {money(total_in, currency)} in {len(came)} payment(s), then sent {money(total_out, currency)} in "
                       f"{len(out)} payment(s), {total_out / total_in:.0%} of it. {order}", [p.id for p in came + out], "suspicious")
