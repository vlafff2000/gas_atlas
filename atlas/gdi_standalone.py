"""Entry point for the portable GDI edition with its own project storage."""

import os
import sys
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    os.environ['GAS_ATLAS_STORAGE'] = str(root / 'storage')
    os.environ['GAS_ATLAS_LOGS'] = str(root / 'logs')
    os.environ['PXG_HOME'] = str(root / '.pxg')
    os.environ.pop('PXG_PROJECT', None)

    from .__main__ import main as launch
    launch(['--gdi', *sys.argv[1:]])


if __name__ == '__main__':
    main()
