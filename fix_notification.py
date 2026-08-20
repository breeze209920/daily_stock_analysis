import re

file_path = 'apps/dsa-web/src/components/layout/NotificationCenter.tsx'
with open(file_path, 'r', encoding='utf-8') as f:
    content = f.read()

# Replace imports
content = content.replace("import { Popover, Badge, Button, Spin, Empty } from 'antd';",
"""import { Popover, Spin } from '../common';
import { Button } from '../common/Button';
import { EmptyState } from '../common/EmptyState';""")

# Replace Badge wrapper
badge_html = """
        <div className="relative">
          <Bell className="h-5 w-5" />
          {unreadCount > 0 && (
            <span className="absolute -top-1.5 -right-1.5 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-red-500 px-1 text-[10px] font-bold text-white shadow-sm ring-2 ring-background">
              {unreadCount > 99 ? '99+' : unreadCount}
            </span>
          )}
        </div>
"""
content = re.sub(r'<Badge count=\{unreadCount\} size="small" offset=\{\[-2, 2\]\}>\s*<Bell className="h-5 w-5" />\s*</Badge>', badge_html.strip(), content)

# Replace <Empty />
content = re.sub(r'<Empty image=\{Empty\.PRESENTED_IMAGE_SIMPLE\} description="暂无通知" />', r'<EmptyState title="暂无通知" icon={<Bell className="w-8 h-8 opacity-20" />} />', content)

# Replace <Empty description="暂无未读消息" />
content = re.sub(r'<Empty description="暂无未读消息" />', r'<EmptyState title="暂无未读消息" icon={<Bell className="w-8 h-8 opacity-20" />} />', content)

# Replace <Button type="link"...> -> <button className="...">
content = re.sub(r'<Button type="link" size="small" onClick=\{markAllAsRead\}>\s*全部已读\s*</Button>', r'<button type="button" className="text-xs text-primary hover:underline" onClick={markAllAsRead}>全部已读</button>', content)

with open(file_path, 'w', encoding='utf-8') as f:
    f.write(content)
