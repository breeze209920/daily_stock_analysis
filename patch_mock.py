import re

file_path = "src/services/shadow_trading_service.py"
with open(file_path, "r") as f:
    content = f.read()

pattern = re.compile(r'# 若无数据库数据，提供兜底行情结构\s*if not items:\s*items = \[.*?\]', re.DOTALL)
content = pattern.sub('', content)

with open(file_path, "w") as f:
    f.write(content)
