"""Double-click (or use the desktop shortcut) to open BeeLine."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from beeline.app import main  # noqa: E402

main()
