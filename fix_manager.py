with open("apps/dsa-web/src/components/category/StockCategoryManager.tsx", "r") as f:
    content = f.read()

import_str = """import {
  Modal,
  Tabs,
  Table,
  Button as AntButton,
  Input as AntInput,
  Select as AntSelect,
  Space,
  message,
  Popconfirm,
  Upload,
  Card as AntCard,
  Tooltip as AntTooltip,
} from 'antd';"""

new_import = """import {
  Modal,
  Tabs,
  Table,
  Button as AntButton,
  Input as AntInput,
  Select as AntSelect,
  Space,
  message,
  Popconfirm,
  Upload,
  Card as AntCard,
  Tooltip as AntTooltip,
} from '../common';"""

content = content.replace(import_str, new_import)

with open("apps/dsa-web/src/components/category/StockCategoryManager.tsx", "w") as f:
    f.write(content)

