# -*- coding: utf-8 -*-
"""托盘图标颜色与预烘焙组合的唯一来源（2026-12-15 D13-L5.1）。

GUI 运行期常量、scripts/_icon_bake.py 烘焙清单、回归 J18 校验清单都从这里读取；
修改颜色/尺寸/阴影/渐变后只需改本文件并重跑 scripts/_icon_bake.py。
"""
ICO_IDLE = (70, 130, 180)     # 钢蓝 — 空闲
ICO_LOW = (60, 160, 60)      # 绿   — 守护低压力
ICO_MID = (200, 180, 40)     # 黄   — 守护中压力
ICO_ORANGE = (220, 140, 0)   # 橙   — 守护偏高压力
ICO_HIGH = (200, 60, 60)     # 红   — 守护高压力

# (烘焙名, 尺寸, 颜色, shadow, gradient)
ICON_COMBOS = (
    ("tray_idle", 32, ICO_IDLE, False, 0.12),
    ("tray_low", 32, ICO_LOW, False, 0.12),
    ("tray_mid", 32, ICO_MID, False, 0.12),
    ("tray_mid2", 32, ICO_ORANGE, False, 0.12),
    ("tray_high", 32, ICO_HIGH, False, 0.12),
    ("win32", 32, (45, 45, 50), True, 0.47),
    ("win16", 16, (45, 45, 50), True, 0.47),
)
