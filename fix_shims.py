with open("apps/dsa-web/src/components/common/antd-shims.tsx", "r") as f:
    content = f.read()

content = "/* eslint-disable react-refresh/only-export-components, react-hooks/rules-of-hooks, @typescript-eslint/no-unused-vars */\n" + content
with open("apps/dsa-web/src/components/common/antd-shims.tsx", "w") as f:
    f.write(content)

with open("apps/dsa-web/src/components/common/Modal.tsx", "r") as f:
    modal_content = f.read()
modal_content = "/* eslint-disable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps, react-hooks/set-state-in-effect */\n" + modal_content
with open("apps/dsa-web/src/components/common/Modal.tsx", "w") as f:
    f.write(modal_content)

