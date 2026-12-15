"""Import the HA-free modules without loading the integration package."""

from pathlib import Path
import sys
import types

ROOT = Path(__file__).parents[1] / "custom_components" / "feit_electric"
sys.path.insert(0, str(Path(__file__).parent))
package = types.ModuleType("feit")
package.__path__ = [str(ROOT)]
sys.modules["feit"] = package
