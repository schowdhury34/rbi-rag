"""Convenience launcher for the local Streamlit app."""

import subprocess
import sys

if __name__ == "__main__":
    raise SystemExit(subprocess.call([sys.executable, "-m", "streamlit", "run", "app/streamlit_app.py"]))
