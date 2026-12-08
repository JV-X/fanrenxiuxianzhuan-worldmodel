"""山鸦固定栖落样板的仓库路径。"""

from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parents[2]
AREA = ROOT / "assets/production/s4_common_kit"
CANDIDATE = ROOT / "assets/production/s4_batch1_tiannan/beasts/finish-candidates/mountain-crow"
STUDY = CANDIDATE / "perch-study"
INPUT = STUDY / "output"
OUTPUT = AREA / "unity-beasts-crow-perch"
LEVELS = ("LOD0", "LOD1", "LOD2")
SURFACES = ("branch", "slope")
MOVES = ("mountain-crow-01", "mountain-crow-02", "mountain-crow-03-perch", "mountain-crow-04-slope")


def local_input(path):
    resolved = path.resolve()
    if resolved.parent != STUDY or not resolved.name.startswith("output"):
        raise ValueError("栖落素材须位于山鸦候选的 perch-study/output* 目录")
    return resolved
