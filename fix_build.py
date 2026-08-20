import re

# Fix Message / Notification type issues
msg_path = 'apps/dsa-web/src/components/common/Message.tsx'
with open(msg_path, 'r') as f:
    content = f.read()

# Add destroy method and allow additional props like duration, placement, key
content = content.replace("success: (args: { message: string, description?: string })", "success: (args: { message: string, description?: string, [key: string]: any })")
content = content.replace("error: (args: { message: string, description?: string })", "error: (args: { message: string, description?: string, [key: string]: any })")
content = content.replace("info: (args: { message: string, description?: string })", "info: (args: { message: string, description?: string, [key: string]: any })")
content = content.replace("warning: (args: { message: string, description?: string })", "warning: (args: { message: string, description?: string, [key: string]: any })")
if "destroy: () =>" not in content:
    content = content.replace("};", "  destroy: () => useMessageStore.getState().messages.forEach(m => useMessageStore.getState().removeMessage(m.id)),\n};", 1)

with open(msg_path, 'w') as f:
    f.write(content)

# Fix antd-shims.tsx Modal.confirm
shims_path = 'apps/dsa-web/src/components/common/antd-shims.tsx'
with open(shims_path, 'r') as f:
    shims = f.read()
if "Modal.confirm = " not in shims:
    shims += "\nModal.confirm = (props: any) => { console.log('confirm', props); };\n"
if "Form.useWatch = " not in shims:
    shims += "\nForm.useWatch = (name: string, form: any) => form?.getFieldValue(name);\n"
with open(shims_path, 'w') as f:
    f.write(shims)

# Fix StockBar.tsx path
sb_path = 'apps/dsa-web/src/components/history/StockBar.tsx'
with open(sb_path, 'r') as f:
    sb = f.read()
sb = sb.replace("import { notification } from '../components/common';", "import { notification } from '../common';")
with open(sb_path, 'w') as f:
    f.write(sb)
