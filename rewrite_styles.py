import re


def fix_styles(file_path):
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # Simplistic replacements for some common inline styles to Tailwind classes
    replacements = {
        r"style=\{\{ flex: 1, minWidth: 0 \}\}": 'className="flex-1 min-w-0"',
        r"style=\{\{ display: 'flex', gap: 24, marginBottom: 14, flexWrap: 'wrap' \}\}": 'className="flex flex-wrap gap-6 mb-3.5"',
        r"style=\{\{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6, flexWrap: 'wrap' \}\}": 'className="flex flex-wrap items-center gap-2 mb-1.5"',
        r"style=\{\{ display: 'flex', flexDirection: 'column', gap: 8 \}\}": 'className="flex flex-col gap-2"',
        r"style=\{\{ display: 'flex', flexDirection: 'column', gap: 4 \}\}": 'className="flex flex-col gap-1"',
        r"style=\{\{ display: 'flex', gap: 8, flexShrink: 0 \}\}": 'className="flex gap-2 shrink-0"',
        r"style=\{\{ display: 'flex', gap: 8, marginBottom: 10, flexWrap: 'wrap' \}\}": 'className="flex flex-wrap gap-2 mb-2.5"',
        r"style=\{\{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px 16px' \}\}": 'className="grid grid-cols-2 gap-x-4 gap-y-2"',
        r"style=\{\{ display: 'flex', alignItems: 'center', gap: 8 \}\}": 'className="flex items-center gap-2"',
        r"style=\{\{ marginTop: 10, display: 'flex', alignItems: 'center', gap: 8 \}\}": 'className="mt-2.5 flex items-center gap-2"',
        r"style=\{\{ marginTop: 10 \}\}": 'className="mt-2.5"',
        r"style=\{\{ padding: '20px' \}\}": 'className="p-5"',
        r"style=\{\{ marginLeft: 'auto' \}\}": 'className="ml-auto"',
        r"style=\{\{ flexShrink: 0, marginTop: 1 \}\}": 'className="shrink-0 mt-0.5"',
    }

    new_content = content
    for pattern, repl in replacements.items():
        new_content = re.sub(pattern, repl, new_content)
        
    with open(file_path, 'w', encoding='utf-8') as f:
        f.write(new_content)
        
fix_styles('apps/dsa-web/src/components/portfolio/ConflictSignalAdvisory.tsx')
