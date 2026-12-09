"""Where appxray keeps its files inside a repo: `<repo>/.appxray/` (config.toml is yours to commit; out/ is git-ignored)."""
from pathlib import Path


def data_dir(root: Path) -> Path:
    return Path(root) / ".appxray"
