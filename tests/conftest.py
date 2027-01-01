import sys
from pathlib import Path

# Pozwól testom importować pakiet `src` niezależnie od miejsca uruchomienia pytest.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
