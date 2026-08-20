import os
import ast
from pathlib import Path

def get_all_python_files(src_dir):
    return [p for p in Path(src_dir).rglob("*.py") if not p.name.startswith("__")]

def find_imports(file_path):
    imports = set()
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=str(file_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for name in node.names:
                    imports.add(name.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    # resolve relative import
                    if node.level > 0:
                        parts = list(file_path.parts[:-1])
                        for _ in range(node.level - 1):
                            if len(parts) > 0:
                                parts.pop()
                        module_base = ".".join(parts[1:]) # skip 'src'
                        if module_base:
                            full_module = f"{module_base}.{node.module}"
                        else:
                            full_module = node.module
                        imports.add(full_module)
                    else:
                        imports.add(node.module)
    except Exception as e:
        pass
    return imports

all_files = get_all_python_files("src")
all_files.extend(get_all_python_files("api"))
all_files.extend(get_all_python_files("bot"))
all_files.extend(get_all_python_files("scripts"))

imported_modules = set()
for f in all_files:
    imported_modules.update(find_imports(f))

for f in get_all_python_files("src"):
    # Convert file path to module name
    parts = list(f.parts)
    parts[-1] = parts[-1][:-3] # remove .py
    module_name = ".".join(parts)
    # also check if the basename is imported (e.g. from src.services import X)
    
    # simplistic check
    is_used = False
    for im in imported_modules:
        if im.startswith(module_name) or module_name.endswith(im):
            is_used = True
            break
        # handle from src.services.xxx import yyy
        if module_name == im:
            is_used = True
            break
            
    if not is_used:
        print(f"Potentially Unused: {module_name}")

