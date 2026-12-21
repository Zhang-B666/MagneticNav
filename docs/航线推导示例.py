"""按任务边界生成等距往返测线。修改 options 中的 rows 可改变测线数。"""
import numpy as np


def plan(bounds_m, options):
    west, east, south, north, *_ = bounds_m
    rows = options.get("rows", 6)
    if rows < 2 or rows > 100:
        raise ValueError("请输入 2 至 100 之间的整数")
    dx = (east - west) * 0.1
    dy = (north - south) * 0.1
    route = []
    for i, y in enumerate(np.linspace(south + dy, north - dy, rows)):
        line = [[west + dx, y], [east - dx, y]]
        if i % 2:
            line.reverse()
        route.extend(line)
    return {"survey": {"coordinates": route}}
