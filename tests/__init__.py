"""Index test suite.

Runs on the standard library alone::

    python -m unittest discover -s tests -t .

or under pytest if it is installed::

    pytest
"""

import sys
from pathlib import Path

# Make the package under test importable when the suite is run from a checkout
# without installing it first.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
