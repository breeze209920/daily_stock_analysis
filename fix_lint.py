import re

# Fix Message.tsx
msg_path = 'apps/dsa-web/src/components/common/Message.tsx'
with open(msg_path, 'r') as f:
    msg_content = f.read()
msg_content = "/* eslint-disable react-refresh/only-export-components */\n" + msg_content
msg_content = re.sub(r"import \{ cn \} from '../../utils/cn';\n", "", msg_content)
with open(msg_path, 'w') as f:
    f.write(msg_content)

# Fix Modal.tsx
modal_path = 'apps/dsa-web/src/components/common/Modal.tsx'
with open(modal_path, 'r') as f:
    modal_content = f.read()
modal_content = modal_content.replace("  useEffect(() => {\n    if (open) setRendered(true);\n  }, [open]);", 
    "  // eslint-disable-next-line react-hooks/set-state-in-effect\n  useEffect(() => {\n    if (open) setRendered(true);\n  }, [open]);")
with open(modal_path, 'w') as f:
    f.write(modal_content)

# Fix Popover.tsx
pop_path = 'apps/dsa-web/src/components/common/Popover.tsx'
with open(pop_path, 'r') as f:
    pop_content = f.read()
pop_content = pop_content.replace("let timeoutRef", "const timeoutRef")
with open(pop_path, 'w') as f:
    f.write(pop_content)

# Fix NotificationCenter.tsx
notif_path = 'apps/dsa-web/src/components/layout/NotificationCenter.tsx'
with open(notif_path, 'r') as f:
    notif_content = f.read()
notif_content = re.sub(r'<Empty description="暂无通知" image=\{Empty\.PRESENTED_IMAGE_SIMPLE\} />', r'<EmptyState title="暂无通知" icon={<Bell className="w-8 h-8 opacity-20" />} />', notif_content)
with open(notif_path, 'w') as f:
    f.write(notif_content)

