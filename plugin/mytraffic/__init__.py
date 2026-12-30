# -*- coding: utf-8 -*-
"""mytraffic —— 本地航班池 AI 交通插件核心库。

模块划分（都不依赖 X-Plane，可离线自测）：
- config   配置读取（toml / json + 默认值合并）
- airports 机场参考坐标、距离与方位计算
- pool     航班池读写、校验、时段筛选、打分排序、限流
- csl      X-CSL 扫描、机型/航司推断、索引与匹配
- xp_layer XPLM 接口探测封装（唯一接触 X-Plane 的地方）
- traffic  调度核心：选机场、选航班、管实例
"""
__version__ = "1.1.2"
