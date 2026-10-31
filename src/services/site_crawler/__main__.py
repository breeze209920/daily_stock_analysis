# -*- coding: utf-8 -*-
"""``python -m src.services.site_crawler`` 的模块入口。"""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
