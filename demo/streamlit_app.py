"""The live screen on the small demo data. Nothing to download or train.

On your own computer, use run_demo.py. Started any other way it is the public version: visitors share one
replay, the AI is off, and nothing they type is stored.
"""
import gzip
import os
import shutil
import tempfile
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
RUN = Path(os.environ.get("AML_RUN") or Path(tempfile.gettempdir()) / "aml-demo")


@st.cache_resource
def unpack():
    RUN.mkdir(parents=True, exist_ok=True)
    for name in ("gnn_model.pt", "team_lightgbm.txt", "team_live.json"):
        shutil.copyfile(HERE / name, RUN / name)
    # The end of a .gz file is a checksum of what is inside, so an updated demo is unpacked again.
    with open(HERE / "ledger.db.gz", "rb") as f:
        f.seek(-8, 2)
        mark = f.read().hex()
    done = RUN / "unpacked.txt"
    if not (RUN / "ledger.db").exists() or not done.exists() or done.read_text() != mark:
        with gzip.open(HERE / "ledger.db.gz", "rb") as a, open(RUN / "ledger.tmp", "wb") as b:
            shutil.copyfileobj(a, b)
        os.replace(RUN / "ledger.tmp", RUN / "ledger.db")
        done.write_text(mark)


unpack()
os.environ.update(REVIEW_REPORTS=str(RUN), REVIEW_LEDGER=str(RUN / "ledger.db"), AML_DEMO="1", AML_HOURS="24")
if not os.environ.get("AML_LOCAL"):
    os.environ["AML_PUBLIC"] = "1"
st.navigation([st.Page(str(HERE.parent / "app" / "pages" / "Live.py"), title="Live monitoring")], position="hidden").run()
