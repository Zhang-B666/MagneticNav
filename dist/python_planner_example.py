"""Single-segment example for PythonPlanner/v2."""


def plan(request):
    east, north, altitude = request['position_m']
    east_min, east_max, *_ = request['bounds_m']
    target = east + 10 if east + 10 <= east_max else max(east_min, east - 10)
    return {'waypoints': [[float(target), float(north)]], 'speed_mps': 2.0}
