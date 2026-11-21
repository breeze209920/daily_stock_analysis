import { useCrawlerStore } from '../stores/crawlerStore';
import { useRobotStore } from '../stores/robotStore';

/**
 * 移动端（<lg）右下角浮标的底部横排槽位，从右往左：
 * 蜘蛛 → 甲乙助手 → 全链路权重 → 今日优选 → T+0。
 */
export type MobileDockSlot = 'spider' | 'robot' | 'weight' | 'today' | 't0';

const SLOT_ORDER: MobileDockSlot[] = ['spider', 'robot', 'weight', 'today', 't0'];

/**
 * 移动端 right 偏移表：索引 = 本浮标右侧仍可见的浮标数量。
 * 44px 按钮 + 8px 间隙 = 3.25rem 步进，右贴边基准 1.5rem。
 * （按钮在 <lg 由全局 44px 热区规则撑到 44px，因此步进必须按 44 算，
 * 否则相邻两个圆钮会紧贴成一条实心块。）
 * Tailwind 只识别字面量 class，这里必须逐项写全，不能用模板字符串拼接。
 */
const RIGHT_CLASSES = [
  'right-6',
  'right-[4.75rem]',
  'right-[8rem]',
  'right-[11.25rem]',
  'right-[14.5rem]',
] as const;

/**
 * 收起态浮标在移动端横排里的 right 偏移。
 *
 * 蜘蛛（采集关闭，`crawlerStore.enabled=false`）与助手（浮窗隐藏，`robotStore.isWidgetVisible=false`）
 * 会整体不渲染；此时它们右侧的浮标按「右侧仍可见的浮标数量」依次右移补位，
 * 避免横排最右留出一格空白。桌面竖列由调用方用 `lg:right-6` 单独覆盖，不受影响。
 */
export const useMobileDockRightClass = (slot: MobileDockSlot): string => {
  const spiderVisible = useCrawlerStore((state) => state.enabled);
  const robotVisible = useRobotStore((state) => state.isWidgetVisible);
  const visible: Record<MobileDockSlot, boolean> = {
    spider: spiderVisible,
    robot: robotVisible,
    weight: true,
    today: true,
    t0: true,
  };
  const slotsOnRight = SLOT_ORDER
    .slice(0, SLOT_ORDER.indexOf(slot))
    .filter((item) => visible[item]).length;
  return RIGHT_CLASSES[slotsOnRight];
};
