import sys
import os
from pathlib import Path

# Add the backend directory to sys.path so 'app' is the top-level package
# This allows 'from app.main import app' to work and also inner imports
# within the 'app' package to resolve correctly.
current_dir = Path(__file__).parent
backend_dir = current_dir / "backend"
sys.path.append(str(backend_dir))

from app.main import app
