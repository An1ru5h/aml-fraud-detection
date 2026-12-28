"""An innocent explanation: the sender has paid the same accounts before, in similar amounts."""
from datetime import timedelta

from checking import Fact, money


def check(case):
    a = case.alert
    out = case.money_out(a.sender)
    alike = [p for p in out if p.receiver == a.receiver and p.time < a.time and p.currency == a.currency and 0.5 <= p.amount / a.amount <= 2]
    if alike:
        yield Fact(f"{a.sender} had already paid {a.receiver} {len(alike)} time(s) in the {case.days} days before, in similar amounts; the last was "
                   f"{money(alike[-1].amount, a.currency)}.", [p.id for p in alike] + [a.id], "ordinary")
    now = {p.receiver: p for p in out if p.time == a.time}
    if len(now) >= 5:
        for shift in (-1, 1):  # was the same group paid at another time too, like a payroll?
            other = {}
            for p in out:
                if (p.time - a.time) * shift > timedelta(hours=12):
                    other.setdefault(p.receiver, p)
            both = now.keys() & other.keys()
            if len(both) >= 0.8 * len(now):
                yield Fact(f"{a.sender} paid {len(now)} accounts in the same minute, and {len(both)} of them were also paid "
                           f"{'earlier' if shift < 0 else 'later'} in the records, as a payroll or other regular run would be.",
                           [now[r].id for r in sorted(both)][:30], "ordinary")
                break
