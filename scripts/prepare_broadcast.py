"""Create a compact local index of cleaned TV stories from existing receipts, offline."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from macro import broadcast


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--workspace", type=Path, default=ROOT, help="Local workspace containing data/isolated")
    data = p.parse_args().workspace.resolve() / "data"
    result = broadcast.build(data)
    print(json.dumps(dict(result, index=broadcast.inventory(data)), ensure_ascii=False))


if __name__ == "__main__":
    main()
