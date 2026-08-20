import os

file1 = "src/agent_core/managers/data_source_manager.py"
with open(file1, "r") as f:
    content = f.read()

content = content.replace("src.agent_src.data_sources.dsa_adapter", "src.agent_core.adapters.dsa_adapter")
content = content.replace("src.agent_src.data_sources", "src.agent_core.adapters")

with open(file1, "w") as f:
    f.write(content)

for root, _, files in os.walk("src/agent_core/adapters"):
    for file in files:
        if file.endswith(".py"):
            path = os.path.join(root, file)
            with open(path, "r") as f:
                c = f.read()
            c = c.replace("src.agent_src.data_sources", "src.agent_core.adapters")
            with open(path, "w") as f:
                f.write(c)

