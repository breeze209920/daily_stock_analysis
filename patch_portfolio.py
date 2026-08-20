import re

file_path = "apps/dsa-web/src/pages/PortfolioPage.tsx"
with open(file_path, "r") as f:
    content = f.read()

content = content.replace("<div style={{ marginTop: -8 }}>", "<div className=\"-mt-2\">")

with open(file_path, "w") as f:
    f.write(content)
