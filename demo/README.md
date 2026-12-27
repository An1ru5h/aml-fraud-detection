# Demo data

`ledger.db.gz` is a small part of **IBM Transactions for Anti Money Laundering (HI-Small)**: 150,350 of its
5 million synthetic payments, from 6 to 9 September 2022. No real people, banks or money are involved.

- **Source:** https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml
- **Licence:** Community Data License Agreement - Sharing, Version 1.0 (https://cdla.dev/sharing-1-0/). If you share
  this data, changed or not, keep the same licence and this notice.
- **What was changed:** only some payments were kept, they were renumbered, and the true answers were left out.

It was cut by `src/make_demo.py` around the model's alerts, right or wrong, without looking at the true answers. So
**alerts are far more common here than in the full data: don't judge accuracy from this sample.** The 303 alerts from
the full data's first 24 test hours all appear with the same scores. 4 more appear because some accounts' history was cut.

The other files are the trained models that `src/live.py` uses.
