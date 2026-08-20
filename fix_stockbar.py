import re

file_path = "apps/dsa-web/src/components/history/StockBar.tsx"
with open(file_path, "r", encoding="utf-8") as f:
    content = f.read()

# Remove the entire block rendering medium group
medium_render_regex = r"\{tierSegments\.groups\.medium\.length > 0 && \([\s\S]*?\{tierSegments\.groups\.medium\.map\(renderBarItem\)\}\n\s*</div>\n\s*\)\}"
content = re.sub(medium_render_regex, "", content)

# Remove 'medium' from FALLBACK_TAB_ORDER
content = content.replace("'today', 'high', 'medium', 'low'", "'today', 'high', 'low'")

# Replace any remaining medium groupSignalSummary
content = re.sub(r"groupSignalSummary\.medium\.t0Signals", "0", content)

with open(file_path, "w", encoding="utf-8") as f:
    f.write(content)

print("Fixed StockBar.tsx")
