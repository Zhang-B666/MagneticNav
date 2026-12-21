"""单机、东/北/上坐标、一次性航线。请在测区内指定一个不同于起点的目标。
A* 与 Dijkstra 使用同一组相邻网格和代价。代价是地表网格点间三维距离，
只用于演示高差如何影响路径，不代表飞行能耗。净空和碰撞仍由仿真器检查。
"""
from heapq import heappop, heappush
from math import dist


def astar(position_m, goal_m, bounds_m, terrain_height):
    return _route(position_m, goal_m, bounds_m, terrain_height, True)


def dijkstra(position_m, goal_m, bounds_m, terrain_height):
    return _route(position_m, goal_m, bounds_m, terrain_height, False)


def _route(start, goal, bounds, height, informed):
    x0, x1, y0, y1 = bounds[:4]
    n = 40
    dx, dy = (x1 - x0) / n, (y1 - y0) / n
    def nearest(p):
        return round((p[0] - x0) / dx), round((p[1] - y0) / dy)
    origin, end = nearest(start), nearest(goal)
    if dist(start[:2], goal[:2]) < 1:
        raise ValueError("请将目标设在距离起点至少 1 米的位置")
    nodes = {}
    def point(u):
        if u not in nodes:
            x, y = x0 + u[0] * dx, y0 + u[1] * dy
            if u == origin:
                x, y = start[:2]
            if u == end:
                x, y = goal[:2]
            nodes[u] = (float(x), float(y), float(height(x, y)))
        return nodes[u]
    previous, costs, queue = {}, {origin: 0.}, [(0., 0., origin)]
    while queue:
        _, cost, u = heappop(queue)
        if costs[u] != cost:
            continue
        if u == end:
            route = [list(point(end)[:2])]
            while u in previous:
                u = previous[u]
                if u != origin:
                    route.append(list(point(u)[:2]))
            return route[::-1]
        for i, j in ((-1,0),(1,0),(0,-1),(0,1),(-1,-1),(-1,1),(1,-1),(1,1)):
            v = u[0] + i, u[1] + j
            if not (0 <= v[0] <= n and 0 <= v[1] <= n):
                continue
            candidate = cost + dist(point(u), point(v))
            if candidate < costs.get(v, float('inf')):
                previous[v], costs[v] = u, candidate
                estimate = dist(point(v), point(end)) if informed else 0.
                heappush(queue, (candidate + estimate, candidate, v))
    raise ValueError("请检查地形有效范围和目标位置")
