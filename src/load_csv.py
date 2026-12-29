"""Read other people's CSV and Excel files: work out which column is which, and refuse to guess where a guess could be wrong."""
import hashlib
import importlib.util
import re

import pandas as pd

NAMES = {
    "id": "id transactionid paymentid txnid txid transactionref transactionreference paymentref reference ref",
    "time": "time timestamp datetime date transactiondate transactiontime paymentdate bookingdate valuedate createdat",
    "sender": "sender from fromaccount senderaccount sourceaccount source payer payeraccount debitaccount debitparty paidby fromname sendername payername originator nameorig",
    "receiver": "receiver to toaccount receiveraccount destinationaccount destination payee payeeaccount creditaccount creditparty paidto toname receivername payeename beneficiary beneficiaryaccount namedest recipient",
    "amount": "amount amountpaid paid paidamount value transactionamount paymentamount",
    "currency": "currency ccy paymentcurrency paidcurrency currencycode",
    "received_amount": "receivedamount amountreceived", "received_currency": "receivedcurrency receivingcurrency",
    "type": "type transactiontype paymenttype paymentformat format channel method",
}
ALERT_NAMES = {"payment_id": "paymentid transactionid txnid txid id reference ref transactionref alertedtransaction",
               "score": "score riskscore modelscore alertscore", "reason": "reason rule rulename alerttype description alertreason"}
NEEDED = ("id", "time", "sender", "receiver", "amount")


def match(columns, names, chosen):
    """Your choices first, then well-known names. Two columns for one field is an error, not a guess."""
    unknown = [k for k in chosen if k not in names]
    if unknown:
        raise ValueError(f"'{unknown[0]}' is not a field. Fields: {', '.join(names)}")
    out = {}
    plain = {c: re.sub(r"[^a-z0-9]", "", str(c).lower()) for c in columns}
    for field, words in names.items():
        if field in chosen:
            if chosen[field] not in columns:
                raise ValueError(f"there is no column called '{chosen[field]}'. Columns: {', '.join(map(str, columns))}")
            out[field] = chosen[field]
            continue
        free = [c for c in columns if plain[c] in words.split() and c not in chosen.values()]
        if len(free) > 1:
            raise ValueError(f"{' and '.join(repr(c) for c in free)} could both be the {field}. Say which: --columns \"{field}={free[0]}\"")
        if free:
            out[field] = free[0]
    return out


def times(col, dates=None):
    """Dates like 03/04/2026 mean different days in different countries, so an unclear file is refused."""
    text = col.astype(str).str.strip()
    parts = text.str.extract(r"^(\d{1,2})[/.-](\d{1,2})[/.-]\d{2,4}(?:\D|$)")
    if parts[0].isna().all():
        kind = {"format": "ISO8601"} if not text.str.match(r"^\d{4}/").any() else {"format": "mixed", "yearfirst": True}
    else:
        if parts[0].isna().any():
            raise ValueError("the dates are written in more than one way")
        a, b = parts[0].astype(int), parts[1].astype(int)
        if dates is None:
            if (a > 12).any() == (b > 12).any():
                raise ValueError(f"'{text.iloc[0]}' could be day/month or month/day. Say which: --dates day-first or --dates month-first")
            dates = "day-first" if (a > 12).any() else "month-first"
        kind = {"format": "mixed", "dayfirst": dates == "day-first"}
        if ((b if dates == "day-first" else a) > 12).any():
            raise ValueError(f"the dates don't fit {dates}")
    try:
        out = pd.to_datetime(text, utc=True, **kind)
    except (ValueError, TypeError) as e:
        raise ValueError(f"a time could not be read: {str(e).splitlines()[0]}") from None
    return out.dt.tz_localize(None)


def amounts(col, name):
    text = col.astype(str).str.strip().str.replace(r"^[^\d.\-(]+", "", regex=True)
    good = text.str.fullmatch(r"\d+(\.\d+)?|\d{1,3}(,\d{3})+(\.\d+)?|\d+(\.\d+)?[eE][+-]?\d+")
    if not good.all():
        i = int((~good).to_numpy().argmax())
        raise ValueError(f"row {i + 2}: {name} '{col.iloc[i]}' is not an amount like 1234.50. Amounts can't be negative; "
                         "swap the sender and receiver instead")
    return text.str.replace(",", "").astype(float)


def read(path):
    if str(path).lower().endswith(".xlsx"):  # the first sheet
        engine = "openpyxl" if importlib.util.find_spec("openpyxl") else "calamine"  # the website has only the second
        df = pd.read_excel(path, dtype=str, keep_default_na=False, na_filter=False, engine=engine)
        return df[(df != "").any(axis=1)].reset_index(drop=True)
    try:
        return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    except UnicodeDecodeError:
        return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="cp1252")


def make_ids(df):
    """For files without a payment id. Made from the row itself, so loading the same file again adds nothing twice."""
    rows = df.astype(str).apply(lambda r: "\x1f".join(v.strip() for v in r), axis=1)
    nth = rows.groupby(rows).cumcount()
    return [f"ROW-{hashlib.sha256(f'{r}|{n}'.encode()).hexdigest()[:10].upper()}" for r, n in zip(rows, nth)]


def payments(path, columns=None, currency=None, dates=None, no_ids=False):
    """Returns the payments as dicts for Books.add_payments, which column was used for what, and any warnings."""
    df = read(path)
    if df.empty:
        raise ValueError(f"{path} has no rows")
    if no_ids:
        df["made id"] = make_ids(df)
        columns = {**(columns or {}), "id": "made id"}
    use = match(list(df.columns), NAMES, columns or {})
    missing = [f for f in NEEDED if f not in use]
    if missing:
        raise ValueError(f"can't tell which column is the {' or the '.join(missing)}. Columns: {', '.join(df.columns)}. "
                         f"Say which: --columns \"{','.join(f'{f}=YOUR COLUMN' for f in missing)}\"")
    if "currency" not in use and not currency:
        raise ValueError("there is no currency column. If every payment is in one currency, add it: --currency AUD")
    warnings = []
    out = pd.DataFrame({f: df[c] for f, c in use.items()})
    for f in ("id", "sender", "receiver"):
        empty = out[f].str.strip() == ""
        if empty.any():
            raise ValueError(f"row {int(empty.to_numpy().argmax()) + 2}: the {f} is empty")
    twice = out["id"].duplicated()
    if twice.any():
        raise ValueError(f"the id {out['id'][twice].iloc[0]} is used more than once")
    out["time"] = times(out["time"], dates)
    if (out["time"].dt.normalize() == out["time"]).all():
        warnings.append("The file has dates but no times of day, so the order of payments on the same day is unknown.")
    out["amount"] = amounts(out["amount"], "amount")
    if "received_amount" in out:
        out["received_amount"] = amounts(out["received_amount"], "received amount")
    if "currency" not in out:
        out["currency"] = currency
    out = out.sort_values("time", kind="stable")
    out["time"] = pd.Series([t.to_pydatetime() for t in out["time"]], index=out.index, dtype=object)
    return out.to_dict("records"), use, warnings


def alerts(path, columns=None):
    df = read(path)
    use = match(list(df.columns), ALERT_NAMES, columns or {})
    if "payment_id" not in use:
        raise ValueError(f"can't tell which column holds the payment id. Columns: {', '.join(df.columns)}. "
                         "Say which: --alert-columns \"payment_id=YOUR COLUMN\"")
    out = []
    for i, row in enumerate(df.to_dict("records"), 2):
        a = {f: row[c].strip() for f, c in use.items()}
        if a.get("score"):
            try:
                a["score"] = float(a["score"])
            except ValueError:
                raise ValueError(f"row {i}: score '{a['score']}' is not a number") from None
        else:
            a["score"] = None
        out.append(a)
    return out, use
