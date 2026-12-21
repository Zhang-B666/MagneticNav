"""Accumulate virtual instrument returns only. No access to forward values or a mapper."""
import math


class ObservedGrid:
    """Rows increase northwards. The last row/column include the outer boundary."""
    def __init__(self, x, y, limit=96):
        self.box = tuple(map(float, (x[0], y[0], x[-1], y[-1])))
        x0,y0,x1,y1 = self.box
        step = max(x1-x0, y1-y0) / limit
        self.nx = max(1, round((x1-x0)/step))
        self.ny = max(1, round((y1-y0)/step))
        self.accumulators = {}
        self.seen = self.accepted = self.saturated = 0
        self.latest = None
        self.mask = {}
        self.cursors = {}

    def append(self, samples, aircraft):
        for s in samples:
            self.seen += 1
            if not s.valid:
                continue
            if 'SATURATED' in s.quality_flags:
                self.saturated += 1
                continue
            x,y,z = map(float, s.position_world_m)
            anomaly,total,t = map(float,(s.tmi_anomaly_nt,s.tmi_total_nt,s.timestamp_s))
            if not all(map(math.isfinite, (x,y,z,anomaly,total,t))):
                continue
            x0,y0,x1,y1 = self.box
            if not x0<=x<=x1 or not y0<=y<=y1:
                continue
            col = min(self.nx-1,int((x-x0)/(x1-x0)*self.nx))
            row = min(self.ny-1,int((y-y0)/(y1-y0)*self.ny))
            key = row*self.nx+col
            cell = self.accumulators.setdefault(key,[0,0.,0.,0.,0.,0.,z,z])
            cell[0] += 1
            for i,value in enumerate((x,y,z,anomaly,total),1):
                cell[i] += value
            cell[6] = min(z,cell[6])
            cell[7] = max(z,cell[7])
            self.mask[key] = self.mask.get(key,0) | (1 << (aircraft-1))
            self.accepted += 1
            if self.latest is None or t>=self.latest['time']:
                self.latest = dict(time=t,aircraft=aircraft,sensor=str(s.sensor_id),
                                   east=x,north=y,up=z,anomaly=anomaly,total=total)

    def snapshot(self, engines):
        for aircraft,e in enumerate(engines,1):
            cursor = self.cursors.get(aircraft,0)
            self.append(e.samples[cursor:],aircraft)
            self.cursors[aircraft] = len(e.samples)
        cells=[]
        for index,values in self.accumulators.items():
            count = values[0]
            # [cell, n, mean E, N, U, observed anomaly, total, min U, max U, aircraft bit set]
            cells.append([index,count,*[round(v/count,6) for v in values[1:6]],
                          round(values[6],6),round(values[7],6),self.mask[index]])
        return dict(box=self.box,nx=self.nx,ny=self.ny,seen=self.seen,accepted=self.accepted,
                    saturated=self.saturated,cells=cells,latest=self.latest)


def instrumented(publish, engines):
    # Called only by the UI publisher. Flight, planner, GP and score do not read these bins.
    terrain = engines[0].terrain
    grid = ObservedGrid(terrain.x_m,terrain.y_m)
    def send(folder,status):
        status['observation_map'] = grid.snapshot(engines)
        publish(folder,status)
    return send
