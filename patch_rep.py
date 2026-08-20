import os
import glob

# Find all files importing src.agent_src.report
for path in glob.glob("src/**/*.py", recursive=True):
    with open(path, "r") as f:
        c = f.read()
    if "src.agent_src.report" in c:
        c = c.replace("src.agent_src.report", "src.agent_core.report_generator")
        with open(path, "w") as f:
            f.write(c)

