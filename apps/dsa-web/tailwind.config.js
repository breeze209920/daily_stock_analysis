/** @type {import('tailwindcss').Config} */
export default {
  darkMode: ['class'],
  content: [
    './index.html',
    './src/**/*.{js,ts,jsx,tsx}',
  ],
  theme: {
    container: {
      center: true,
      padding: '1.5rem',
      screens: {
        '2xl': '1400px',
      },
    },
    extend: {
      colors: {
        border: 'hsl(var(--border))',
        input: 'hsl(var(--input))',
        ring: 'hsl(var(--ring))',
        background: 'hsl(var(--background))',
        foreground: 'hsl(var(--foreground))',
        primary: {
          DEFAULT: 'hsl(var(--primary))',
          foreground: 'hsl(var(--primary-foreground))',
        },
        secondary: {
          DEFAULT: 'hsl(var(--secondary))',
          foreground: 'hsl(var(--secondary-foreground))',
        },
        destructive: {
          DEFAULT: 'hsl(var(--destructive))',
          foreground: 'hsl(var(--destructive-foreground))',
        },
        muted: {
          DEFAULT: 'hsl(var(--muted))',
          foreground: 'hsl(var(--muted-foreground))',
        },
        accent: {
          DEFAULT: 'hsl(var(--accent))',
          foreground: 'hsl(var(--accent-foreground))',
        },
        popover: {
          DEFAULT: 'hsl(var(--popover))',
          foreground: 'hsl(var(--popover-foreground))',
        },
        card: {
          DEFAULT: 'hsl(var(--card))',
          foreground: 'hsl(var(--card-foreground))',
        },
        cyan: {
          DEFAULT: 'hsl(var(--primary))',
          dim: 'hsl(var(--primary) / 0.8)',
          glow: 'hsl(var(--primary) / 0.4)',
        },
        purple: {
          DEFAULT: 'hsl(var(--accent))',
          dim: 'hsl(var(--accent) / 0.8)',
          glow: 'hsl(var(--accent) / 0.3)',
        },
        /* 语义色：预测/引擎口径标识（原为硬编码 violet-500；改用主题紫色，随明暗主题切换） */
        forecast: {
          DEFAULT: 'hsl(var(--color-purple))',
          dim: 'hsl(var(--color-purple-dim))',
        },
        success: {
          DEFAULT: 'hsl(var(--success))',
          dim: 'hsl(var(--success) / 0.8)',
          glow: 'hsl(var(--success) / 0.3)',
        },
        warning: {
          DEFAULT: 'hsl(var(--warning))',
          dim: 'hsl(var(--warning) / 0.8)',
          glow: 'hsl(var(--warning) / 0.3)',
        },
        danger: {
          DEFAULT: 'hsl(var(--destructive))',
          dim: 'hsl(var(--destructive) / 0.8)',
          glow: 'hsl(var(--destructive) / 0.3)',
          /* 警示文案专用色（浅底更深 / 深底更亮），对应 index.css --color-danger-alert-text */
          alert: 'hsl(var(--color-danger-alert-text))',
        },
        /* 登录页专属文字令牌（index.css login 主题段）；原为 text-[var(--login-*)] 任意值类 */
        login: {
          'text-primary': 'var(--login-text-primary)',
          'text-secondary': 'var(--login-text-secondary)',
          'text-muted': 'var(--login-text-muted)',
          'accent-text': 'var(--login-accent-text)',
          'button-text': 'var(--login-button-text)',
          'label-text': 'var(--login-label-text)',
          'hint-text': 'var(--login-hint-text)',
          'error-text': 'var(--login-error-text)',
          'input-icon': 'var(--login-input-icon)',
          'input-toggle-text': 'var(--login-input-toggle-text)',
          'input-toggle-text-hover': 'var(--login-input-toggle-text-hover)',
          'input-toggle-active-text': 'var(--login-input-toggle-active-text)',
        },
        /* 持仓个股卡专用浅色调：表面层级 + 柔和涨跌色（涨红跌绿，不改全局语义色） */
        holding: {
          surface: 'hsl(var(--holding-surface))',
          'surface-hover': 'hsl(var(--holding-surface-hover))',
          inset: 'hsl(var(--holding-inset))',
          tile: 'hsl(var(--holding-tile))',
          up: 'hsl(var(--holding-up))',
          down: 'hsl(var(--holding-down))',
        },
        /* base 颜色令牌已迁移到 backgroundColor：若保留在此会生成 .text-base 颜色工具，
           与 Tailwind 内置字号工具 text-base 撞名（响应式变体下会把文字染成背景色导致不可见） */
        elevated: 'hsl(var(--elevated))',
        hover: 'hsl(var(--hover))',
        'secondary-bg': 'hsl(var(--secondary))',
        'muted-bg': 'hsl(var(--muted))',
        'secondary-text': 'hsl(var(--secondary-text))',
        'muted-text': 'hsl(var(--muted-text))',
        // 设计令牌 (Design Tokens)
        dim: 'hsl(var(--border-dim-raw) / 0.06)',
        subtle: 'hsl(var(--bg-subtle-raw) / 0.05)',
        'subtle-hover': 'hsl(var(--bg-subtle-raw) / 0.1)',
        'subtle-soft': 'hsl(var(--bg-subtle-raw) / 0.03)',
        'subtle-active': 'hsl(var(--bg-subtle-raw) / 0.15)',
        surface: 'var(--surface-1)',
        'surface-1': 'var(--surface-1)',
        'surface-2': 'var(--surface-2)',
        'surface-3': 'var(--surface-3)',
        'overlay-hover': 'var(--overlay-hover)',
        'overlay-selected': 'var(--overlay-selected)',
      },
      borderColor: {
        dim: 'hsl(var(--border-dim-raw) / 0.06)',
        subtle: 'hsl(var(--border-subtle-raw) / 0.08)',
        'subtle-hover': 'hsl(var(--border-subtle-raw) / 0.15)',
      },
      backgroundColor: {
        base: 'hsl(var(--background))',
        subtle: 'hsl(var(--bg-subtle-raw) / 0.05)',
        'subtle-hover': 'hsl(var(--bg-subtle-raw) / 0.1)',
        'subtle-soft': 'hsl(var(--bg-subtle-raw) / 0.03)',
        'subtle-active': 'hsl(var(--bg-subtle-raw) / 0.15)',
      },
      backgroundImage: {
        'gradient-purple-cyan': 'linear-gradient(135deg, hsla(var(--accent), 0.2) 0%, hsla(var(--primary), 0.1) 100%)',
        'gradient-card-border': 'linear-gradient(180deg, hsla(var(--accent), 0.4) 0%, hsla(var(--accent), 0.1) 50%, hsla(var(--primary), 0.2) 100%)',
        'gradient-cyan': 'linear-gradient(135deg, hsl(var(--primary)) 0%, hsl(var(--primary) / 0.8) 100%)',
        'primary-gradient': 'linear-gradient(135deg, #00d4ff 0%, #00a8cc 100%)',
      },
      boxShadow: {
        'soft-card': 'var(--shadow-soft-card)',
        'soft-card-strong': 'var(--shadow-soft-card-strong)',
        'glow-cyan': '0 0 20px rgba(0, 212, 255, 0.4)',
        'glow-purple': '0 0 20px rgba(168, 85, 247, 0.3)',
        'glow-success': '0 0 20px rgba(0, 255, 136, 0.3)',
        'glow-danger': '0 0 20px rgba(255, 68, 102, 0.3)',
        'cyan/20': '0 12px 28px rgba(0, 212, 255, 0.2)',
        'cyan/22': '0 18px 34px rgba(0, 212, 255, 0.22)',
      },
      borderRadius: {
        lg: 'var(--radius)',
        md: 'calc(var(--radius) - 2px)',
        sm: 'calc(var(--radius) - 4px)',
        xl: '12px',
        '2xl': '16px',
        '3xl': '20px',
        /* === Design Token Foundation 圆角别名 === */
        tokenXs: 'var(--radius-xs)',
        tokenSm: 'var(--radius-sm)',
        tokenMd: 'var(--radius-md)',
        tokenLg: 'var(--radius-lg)',
        tokenXl: 'var(--radius-xl)',
        token2xl: 'var(--radius-2xl)',
        token3xl: 'var(--radius-3xl)',
        tokenFull: 'var(--radius-full)',
      },
      letterSpacing: {
        label: 'var(--tracking-label)',
        display: 'var(--tracking-display)',
      },
      fontSize: {
        /* 字号别名统一引用 index.css 的 DESIGN TOKEN FOUNDATION 唯一真源。 */
        xxs: 'var(--font-size-nano)',
        label: 'var(--font-size-label)',
        xs: 'var(--font-size-xs)',
        sm: 'var(--font-size-sm)',
        /* === Design Token Foundation 字号别名 === */
        caption: 'var(--font-size-caption)',
        labelToken: 'var(--font-size-label)',
        xsToken: 'var(--font-size-xs)',
        smToken: 'var(--font-size-sm)',
        baseToken: 'var(--font-size-base)',
        lgToken: 'var(--font-size-lg)',
        xlToken: 'var(--font-size-xl)',
        '2xlToken': 'var(--font-size-2xl)',
        '3xlToken': 'var(--font-size-3xl)',
        'nanoToken': 'var(--font-size-nano)',
        'nanoHalfToken': 'var(--font-size-nano-half)',
        'microToken': 'var(--font-size-micro)',
        'microHalfToken': 'var(--font-size-micro-half)',
        'captionHalfToken': 'var(--font-size-caption-half)',
        'xlPlusToken': 'var(--font-size-xl-plus)',
        '4xlToken': 'var(--font-size-4xl)',
      },
      spacing: {
        18: '4.5rem',
        22: '5.5rem',
        /* === Design Token Foundation 间距别名 (4px 基线) === */
        'token-1': 'var(--space-1)',   /* 4px */
        'token-2': 'var(--space-2)',   /* 8px */
        'token-3': 'var(--space-3)',   /* 12px */
        'token-5': 'var(--space-5)',   /* 20px */
        'token-6': 'var(--space-6)',   /* 24px */
        'token-8': 'var(--space-8)',   /* 32px */
        'token-12': 'var(--space-12)', /* 48px */
        'token-16': 'var(--space-16)', /* 64px */
      },
      animation: {
        'fade-in': 'fadeIn 0.3s ease-out',
        'slide-up': 'slideUp 0.4s ease-out',
        'slide-in-right': 'slideInRight 0.3s ease-out',
        'pulse-glow': 'pulseGlow 2s ease-in-out infinite',
        'spin-slow': 'spin 2s linear infinite',
        'float-in': 'floatIn 0.45s ease-out',
      },
      /* === Design Token Foundation 缓动别名 === */
      transitionTimingFunction: {
        standard: 'var(--ease-standard)',
        decelerated: 'var(--ease-decelerated)',
        accelerated: 'var(--ease-accelerated)',
        spring: 'var(--ease-spring)',
      },
      /* === Design Token Foundation 时长别名 === */
      transitionDuration: {
        fast: 'var(--duration-fast)',
        base: 'var(--duration-base)',
        slow: 'var(--duration-slow)',
        slower: 'var(--duration-slower)',
      },
      /* === Design Token Foundation z-index 别名 === */
      zIndex: {
        base: 'var(--z-base)',
        dock: 'var(--z-dock)',
        floating: 'var(--z-floating)',
        dropdown: 'var(--z-dropdown)',
        sticky: 'var(--z-sticky)',
        drawer: 'var(--z-drawer)',
        modal: 'var(--z-modal)',
        confirm: 'var(--z-confirm)',
        popover: 'var(--z-popover)',
        tooltip: 'var(--z-tooltip)',
        toast: 'var(--z-toast)',
      },
      keyframes: {
        fadeIn: {
          from: { opacity: '0' },
          to: { opacity: '1' },
        },
        slideUp: {
          from: { opacity: '0', transform: 'translateY(10px)' },
          to: { opacity: '1', transform: 'translateY(0)' },
        },
        slideInRight: {
          from: { opacity: '0', transform: 'translateX(100%)' },
          to: { opacity: '1', transform: 'translateX(0)' },
        },
        floatIn: {
          from: { opacity: '0', transform: 'translateY(16px)' },
          to: { opacity: '1', transform: 'translateY(0)' },
        },
        pulseGlow: {
          '0%, 100%': { boxShadow: '0 0 20px rgba(0, 212, 255, 0.4)' },
          '50%': { boxShadow: '0 0 40px rgba(0, 212, 255, 0.6)' },
        },
      },
    },
  },
  plugins: [],
};
