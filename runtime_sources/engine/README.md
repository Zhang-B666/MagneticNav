# 航磁 Web 工作台计算核心

从 [Web 工作台](../../README.md) 启动任务。这里提供地形与地质网格、磁场正演、无人机仿真、虚拟磁测、航点规划和在线建图。

- `src/guide_map/engine.py` 调度仿真步进、采样、地图更新和航段切换。
- `src/guide_map/geology.py` 和 `magnetics.py` 根据地形、围岩和矿体生成磁场。
- `scripts/generate_webots_world.py` 根据任务配置创建 Webots 世界。
- `src/guide_map/sgp_bridge.py` 连接独立 SGP 规划进程。

组件来源、场景操作和运行产物见 [磁航仿真平台交接](../../docs/磁航仿真平台交接.md)。
