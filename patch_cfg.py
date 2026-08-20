import os
import glob

# Find all files importing src.agent_src.config
for path in glob.glob("src/**/*.py", recursive=True):
    with open(path, "r") as f:
        c = f.read()
    if "src.agent_src.config" in c:
        c = c.replace("src.agent_src.config", "src.agent_core.legacy_config")
        with open(path, "w") as f:
            f.write(c)

