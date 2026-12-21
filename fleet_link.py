"""Causal, one-hop delivery of simulated magnetic measurements.

One eligible probe reading per recipient is one delivery attempt.  The range
test samples aircraft centres at transmission.  Reception follows the shared
simulation clock, never a browser frame, wall clock or a controller's runtime.
This is a packet erasure model, not a radio propagation or MAC simulator.
"""
import csv
import math
import random
from collections import deque
from dataclasses import replace

from observation_map import ObservedGrid


def settings(raw):
    if not isinstance(raw, dict) or type(raw.get('enabled', False)) is not bool:
        raise ValueError('机间通信设置需要布尔开关')
    def number(key, label, default, low, high):
        value = raw.get(key, default)
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError(f'{label} 需在 {low}–{high} 之间')
        return value
    seed = number('seed', '丢包随机种子', 42, 0, 2147483647)
    if type(seed) is not int:
        raise ValueError('丢包随机种子需为整数')
    return dict(enabled=raw.get('enabled', False), model='direct_observation_v1',
                range_m=number('range_m', '通信距离（米）', 500, 1, 1000000),
                delay_ms=number('delay_ms', '单向延迟（毫秒）', 100, 0, 60000),
                loss_pct=number('loss_pct', '范围内丢包率（%）', 5, 0, 100), seed=seed)


def band_size(span, count, radius):
    width = span/count
    guard = radius + .05
    if width <= 2*guard:
        raise ValueError('各机分区过窄，无法容纳机体与探杆，请减少机数或扩大测区')
    return width, guard


def configure(cfg, draft, terrain=None):
    """Validate multi-aircraft-only options before freezing the run."""
    cfg['_communication'] = settings(draft.get('communication', {}))
    if cfg['planner']['provider'] == 'fixed_lawnmower':
        return
    plugin = cfg.get('_web_external_planner', {})
    if draft.get('backend') != 'kinematic' or plugin.get('protocol') != 'PythonPlanner/v2':
        raise ValueError('多机自定义规划仅支持运动学和 PythonPlanner/v2，其他编队请选择固定测线')
    if plugin.get('grid_adapter') or 'goal_m' in plugin.get('options', {}) or any(v in ('goal_m','goal_x','goal_y')
            for v in (plugin.get('arguments') or {}).values()):
        raise ValueError('多机不能共用一个目标点，请使用按各机 bounds_m 生成航线的 Python 算法')
    if terrain is not None:
        from world_collision import body_radius
        span = float(terrain.y_m[-1]-terrain.y_m[0])
        margin = min(max(.025*span, 1.), .2*span)
        band_size(span-2*margin, cfg['_fleet_count'], body_radius(cfg))
    # This count supplies the existing partition clearance check. The actual
    # per-aircraft bounds are computed after the frozen terrain has been fitted.
    cfg['_web_survey_lines'] = cfg['_fleet_count']
    cfg['_fleet_assignment'] = 'independent_bands_v1'


class ObservationChannel:
    """Per-run radio state. The raw per-aircraft sample lists stay untouched."""
    def __init__(self, folder, cfg, count):
        self.folder = folder
        self.spec = settings(cfg.get('_communication', {}))
        self.enabled = self.spec['enabled']
        self.cursors = [0] * count
        self.eligible = [0] * count
        self.received = [0] * count
        self.submitted = [0] * count
        self.inboxes = [[] for _ in range(count)]
        plugin = cfg.get('_web_external_planner', {})
        arguments = plugin.get('arguments')
        self.online = plugin.get('mode') == 'online' and (
            arguments is None or any(v in ('new_samples', 'history') for v in arguments.values()))
        self.attempted = self.delivered = self.out_of_range = self.lost = 0
        self.queue = deque()
        self.grid = None
        self.file = None
        # Independent streams keep two peers' draws stable when others change.
        self.rng = [[random.Random((self.spec['seed'] << 8) + i*16 + j)
                     for j in range(count)] for i in range(count)]

    def __enter__(self):
        if self.enabled:
            self.file = (self.folder/'communication.csv').open('w', encoding='utf8', newline='')
            self.writer = csv.writer(self.file)
            self.writer.writerow(['source_uav','local_index_1based','sent_s','due_s','delivered_s',
                                  'out_of_range_mask','lost_mask','delivered_mask','pending_mask'])
        return self

    def __exit__(self, *exc):
        self.finish()

    def finish(self):
        if self.file is not None:
            try:
                # Do not advance the simulation to drain undelivered messages.
                while self.queue:
                    row, mask, _ = self.queue.popleft()
                    self.writer.writerow([*row[:4], '', *row[4:], 0, mask])
            finally:
                self.file.close()
                self.file = None

    def advance(self, planes):
        """Commit only samples remaining after all collision checks for a tick."""
        if not self.enabled:
            return
        if self.grid is None:
            terrain = planes[0].terrain
            self.grid = ObservedGrid(terrain.x_m, terrain.y_m)
        now = max(e.simulation_time_s for e in planes)
        for i, plane in enumerate(planes):
            cursor = self.cursors[i]
            if cursor == len(plane.samples):
                continue
            self.cursors[i] = len(plane.samples)
            samples = plane.samples[cursor:]
            if i == 0:
                self.grid.append(samples, 1)
            peers = [(j, math.dist(plane.drone_state.position_world_m, other.drone_state.position_world_m)
                      <= self.spec['range_m']) for j, other in enumerate(planes) if j != i]
            for local_index, sample in enumerate(samples, cursor + 1):
                if (not sample.valid or 'SATURATED' in sample.quality_flags or
                        not all(map(math.isfinite, (sample.timestamp_s, sample.tmi_anomaly_nt,
                                                  sample.tmi_total_nt, *sample.position_world_m)))):
                    continue
                self.eligible[i] += 1
                far = lost = pending = 0
                for j, reachable in peers:
                    self.attempted += 1
                    # Draw even if out of range, so paired range sweeps share noise.
                    draw = self.rng[i][j].random()
                    if not reachable:
                        far |= 1 << j
                        self.out_of_range += 1
                    elif draw < self.spec['loss_pct']/100:
                        lost |= 1 << j
                        self.lost += 1
                    else:
                        pending |= 1 << j
                due = now + self.spec['delay_ms']/1000
                # A single delay and synchronous send clock preserve FIFO order.
                self.queue.append(((i+1, local_index, now, due, far, lost), pending, sample))
        while self.queue and self.queue[0][0][3] <= now + 1e-10:
            row, mask, sample = self.queue.popleft()
            for j in range(len(planes)):
                if not mask & (1 << j):
                    continue
                self.delivered += 1
                self.received[j] += 1
                if j == 0:
                    self.grid.append((sample,), row[0])
                if self.online:
                    self.inboxes[j].append(sample)
            self.writer.writerow([*row[:4], now if mask else '', *row[4:], mask, 0])

    def status(self, planes):
        info = dict(self.spec, local_samples=[len(p.samples) for p in planes],
                    attempted=self.attempted, delivered=self.delivered, out_of_range=self.out_of_range,
                    lost=self.lost, pending=self.attempted-self.delivered-self.out_of_range-self.lost,
                    leader_received=self.received[0], received_by_uav=list(self.received),
                    passed_to_planner=list(self.submitted))
        result = dict(communication=info)
        if self.enabled:
            info['eligible_by_uav'] = list(self.eligible)
            if self.grid is not None:
                result['leader_observation_map'] = self.grid.snapshot(())
        return result


class PartitionPlanner:
    """Constrain the usual v2 adapter to one strip and one causal inbox."""
    def __init__(self, delegate, channel, index, bounds, arguments):
        self.delegate = delegate
        self.channel = channel
        self.index = index
        self.bounds = bounds
        self.keep_history = arguments is None or 'history' in arguments.values()
        self.visible = []

    def __getattr__(self, name):
        return getattr(self.delegate, name)

    def reset(self, context):
        self.delegate.reset(replace(context, flight_bounds_m=(*self.bounds, *context.flight_bounds_m[4:])))

    def request_trajectory(self, request):
        peers = self.channel.inboxes[self.index]
        if self.channel.online:
            # History is append-only in disclosure order. An older remote reading
            # can arrive after newer local data, never before its simulated delay.
            fresh = tuple(sorted((*request.new_samples, *peers), key=lambda s: s.timestamp_s))
            if self.keep_history:
                self.visible.extend(fresh)
            request = replace(request, new_samples=fresh, history_view=tuple(self.visible))
        try:
            command = self.delegate.request_trajectory(request)
        except (ValueError, TimeoutError, RuntimeError) as exc:
            raise RuntimeError(f'无人机 {self.index+1} 分区规划失败 · {exc}') from exc
        self.channel.submitted[self.index] += len(peers)
        peers.clear()
        return command
