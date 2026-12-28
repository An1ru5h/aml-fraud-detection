"""One account dealing with many others within a day. It can be laundering, a payroll or a busy shop."""
from datetime import timedelta

from checking import Fact

AT_LEAST = 5


def check(case):
    for account in (case.alert.sender, case.alert.receiver):
        for way, side, payments in (("was paid by", "sender", case.money_in(account)), ("paid", "receiver", case.money_out(account))):
            near = [p for p in payments if abs(p.time - case.alert.time) <= timedelta(days=1)]
            others = {getattr(p, side) for p in near}
            if len(others) >= AT_LEAST:
                same = len({p.time for p in near}) == 1
                yield Fact(f"{account} {way} {len(others)} different accounts within a day of the alert"
                           + (", all in the same minute." if same else "."), [p.id for p in near][:30])
