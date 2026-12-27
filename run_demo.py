"""Try the project with one command:  python run_demo.py

The first run makes a private folder (.venv-demo) and installs what the demo needs, about 1 GB, so it takes a few
minutes. After that it starts in seconds. Your other Python packages are not touched.
"""
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV = HERE / ".venv-demo"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
NEEDS = HERE / "demo" / "requirements.txt"
DONE = VENV / "installed.txt"


def main():
    if sys.version_info < (3, 10):
        raise SystemExit("This needs Python 3.10 or newer. Get it from https://www.python.org/downloads/")
    if not DONE.exists() or DONE.read_text() != NEEDS.read_text():
        print("Setting up. This happens once and takes a few minutes.", flush=True)
        if not PYTHON.exists():
            subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
        # The extra download site only matters on Linux, where it avoids several GB of graphics-card files.
        lines = [x for x in NEEDS.read_text().splitlines() if x and (sys.platform == "linux" or not x.startswith("--"))]
        (VENV / "needs.txt").write_text("\n".join(lines))
        if subprocess.run([str(PYTHON), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r", str(VENV / "needs.txt")]).returncode:
            raise SystemExit("The install didn't finish. Check your internet connection and run this again.")
        DONE.write_text(NEEDS.read_text())
    print("Opening the live screen in your browser. Press Ctrl+C here to stop it.", flush=True)
    try:
        subprocess.run([str(PYTHON), "-m", "streamlit", "run", str(HERE / "demo" / "streamlit_app.py"),
                        "--server.address", "localhost", *sys.argv[1:]], cwd=HERE,
                       env={**os.environ, "AML_LOCAL": "1", "AML_RUN": str(VENV / "run")})
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
