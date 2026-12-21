"""Short, display-only pose history in the status channel, never in measurement files."""


class MotionStream:
    def __init__(self, publish, planes):
        self.publish = publish
        self.planes = planes
        self.previous = [[] for _ in planes]
        self.current = [[] for _ in planes]
        self.ticks = 0
        self.stride = 1
        self.capture()

    def capture(self):
        # Keep bounded time coverage even if the kinematic solver is many
        # times faster than wall time. No averaging across turns or aircraft.
        self.ticks += 1
        if (self.ticks - 1) % self.stride:
            return
        if len(self.current[0]) >= 64:
            self.stride *= 2
            self.current = [rows[::2] for rows in self.current]
        for engine, rows in zip(self.planes, self.current):
            state = engine.drone_state
            rows.append([engine.simulation_time_s, *state.position_world_m.tolist(),
                         *state.orientation_world_xyzw.tolist()])

    def __call__(self, folder, status):
        # Overlap one publication to cover a skipped poll. The exact final
        # pose is already present in the normal position/orientation fields.
        targets = status.get('aircraft') or [status]
        for target, old, rows in zip(targets, self.previous, self.current):
            target['motion_poses'] = old + rows
        if self.ticks:
            self.previous = self.current
            self.current = [[] for _ in self.planes]
            self.ticks = 0
            self.stride = 1
        self.publish(folder, status)
