"""Import a saved public city-price detail HTML. Values remain in the local database."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from macro import housing_prices
from macro.store import Store


def main():
    parser = argparse.ArgumentParser(description='导入公开页面中的住宅样本均价')
    parser.add_argument('pages',type=Path,nargs='+')
    parser.add_argument('--workspace',type=Path,default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    store = Store(args.workspace)
    for page in args.pages:
        city, market, count = housing_prices.ingest(store,page.read_text(encoding='utf-8'))
        print(city, market, count)


if __name__ == '__main__':
    main()
