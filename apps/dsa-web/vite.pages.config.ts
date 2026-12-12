import { mergeConfig, type ConfigEnv, type UserConfig } from 'vite';
import baseConfigFn from './vite.config';

/**
 * GitHub Pages 专用构建配置。
 *
 * 为什么单独一份：仓库站点是子路径 /daily_stock_analysis/，Vite 的 base 必须是
 * 字面量。若从 env 读再传进来，Windows/Git Bash 下会被 resolve 成本机安装目录，
 * 产物引用变成绝对路径，线上全 404。
 *
 * 用：npm run build:pages
 */
export default async (env: ConfigEnv) => {
  // 主配置是 (env) => config 的 callback 形式，先取回对象再 merge。
  const baseConfig = await (baseConfigFn as (env: ConfigEnv) => Promise<UserConfig> | UserConfig)(env);
  return mergeConfig(baseConfig, {
    base: '/daily_stock_analysis/',
    // 直接注入常量：Windows cmd 不支持 `VAR=1 npm run`，源码靠此常量启用静态 adapter。
    define: {
      ...(baseConfig.define ?? {}),
      'import.meta.env.VITE_STATIC_DATA': JSON.stringify('1'),
    },
    build: {
      outDir: '../../static-pages',
      emptyOutDir: true,
    },
  } as UserConfig);
};
