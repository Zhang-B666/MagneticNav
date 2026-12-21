"""Read-only cross-check of completed FC-IPP workbench run records."""
from collections import Counter
import json
from pathlib import Path
import sys


def verify(root):
    def records(name):
        with (root/name).open(encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    status = json.loads((root/"status.json").read_bytes())
    if not status.get("final_score"):
        raise ValueError(status.get("score_error") or "该任务没有独立飞行后评分记录")
    raw = records("observations.jsonl")
    inputs = records("map_inputs.jsonl")
    if len(raw) != status["samples"]:
        raise ValueError("原始观测总数与状态文件不一致")
    seen = set()
    for row in inputs:
        index = row["raw_index"]
        if not 0 <= index < len(raw) or index in seen:
            raise ValueError(f"观测索引重复或越界 {index}")
        seen.add(index)
        if any(raw[index][k] != row[k] for k in ("timestamp_s","sensor_id")):
            raise ValueError(f"原始行与求解器输入不匹配 {index}")
    accepted = [row for row in inputs if row["accepted"]]
    print(root.name, status["state"], "原始", len(raw), "送达", len(inputs), "接纳", len(accepted))
    for label, source in [("在线", status), ("评分", status["final_score"])]:
        grid = source.get("map") or {}
        meta = grid.get("metadata") or {}
        if label == "在线" and not meta.get("observations"):
            print("没有已保存的在线帧")
            continue
        reference = source.get("comparison") or {}
        if any(grid[key] != reference.get(key) for key in ("height","x","y")):
            raise ValueError(f"{label}图与参考场网格不匹配")
        used = [row for row in accepted if row["version"] <= meta["version"]]
        counts = Counter(row["sensor_id"] for row in used)
        if len(used) != meta["observations"] or counts != meta["by_sensor"]:
            raise ValueError(f"{label}图计数与逐条记录不匹配")
        if max(row["timestamp_s"] for row in used) != meta["cutoff"]:
            raise ValueError(f"{label}图截止时间不匹配")
        if label == "评分" and (len(used) != len(accepted) or not meta.get("postflight")):
            raise ValueError("评分图未覆盖所有接纳记录或缺少飞行后标记")
        print(label, "版本", meta["version"], "截止秒", meta["cutoff"], "合计", len(used), dict(counts))


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
