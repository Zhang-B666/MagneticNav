"""在资源库导入此文件，选择 plan、在线分段和 ENU 坐标。

选运动学、两架或更多无人机。建议先用 500 米距离、100 毫秒延迟、
0% 丢包，再改成 100% 丢包复跑。第一段向东飞约 3 米。第二段若收到
同伴读数就靠向读数最强的同伴所在的一侧，否则向本分区南侧飞。
这个例子只验证通信能改变规划决策，不能据此判断探矿效果更好。
"""


def plan(position_m, bounds_m, new_samples, options):
    west, east, south, north, _, _ = bounds_m
    x, _, z = position_m
    fleet = options.get("fleet")
    if not fleet:
        raise ValueError("请使用运动学多机分区模式")
    band_mid = (south + north) / 2
    leg = min(3.0, (east - west) / 3)
    if leg < 1.5:
        raise ValueError("请扩大测区，示例需要至少 4.5 米的可飞宽度")
    if x < west + leg / 2:
        return [[west + leg, band_mid, z]]
    if x >= west + 1.5 * leg:
        return {"done": True}
    own = f"UAV{fleet['id']:02d}_"
    peers = [s for s in new_samples if not s["sensor_id"].startswith(own)]
    shift = min(2.0, (north - south) / 4)
    strongest = max(peers, key=lambda s: abs(s["tmi_anomaly_nt"]), default=None)
    if strongest is None or strongest["position_m"][1] < band_mid:
        shift = -shift
    return [[west + 2 * leg, band_mid + shift, z]]
