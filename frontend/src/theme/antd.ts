import type { ThemeConfig } from 'antd'

export const APP_THEME: ThemeConfig = {
  token: {
    colorPrimary: '#5141c9',
    colorInfo: '#5141c9',
    colorText: '#20243a',
    colorTextSecondary: '#606982',
    colorBgLayout: '#f6f7fb',
    colorBgBase: '#fff',
    colorBgContainer: '#fff',
    colorBorder: '#d5d9e7',
    colorBorderSecondary: '#e0e3ed',
    borderRadius: 10,
    controlHeight: 40,
    fontFamily: "'Avenir Next', 'PingFang SC', 'Hiragino Sans GB', 'Noto Sans SC', sans-serif",
  },
  components: {
    Button: { fontWeight: 600, primaryShadow: 'none' },
    Table: { headerBg: '#eef0f7' },
    Menu: {
      darkItemBg: 'transparent',
      darkSubMenuItemBg: 'transparent',
      darkItemColor: '#c0c6dc',
      darkItemHoverColor: '#fff',
      darkItemHoverBg: '#ffffff0c',
      darkItemSelectedColor: '#fff',
      darkItemSelectedBg: '#34305a',
      darkGroupTitleColor: '#a0a8c5',
      itemBorderRadius: 8,
      itemHeight: 42,
      itemMarginInline: 0,
      groupTitleFontSize: 12,
      iconSize: 16,
    },
  },
}
