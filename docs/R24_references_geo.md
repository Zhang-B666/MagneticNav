# R24 实验台右栏调研 · 30 个地图与测绘界面

这次调研关心三个操作。换一架飞机后，如何知道现在看的是谁？切换图层后，如何判断读数来自哪里？打开详细参数后，怎样继续看见任务进度和异常？

2026 年 12 月 18 日查阅下列 30 个产品的官方帮助、项目文档和产品示例。每个产品只计一次，按主要用途分三组，每组 10 个。未计入飞控地面站、计算机辅助设计和仿真软件。下表记录公开资料中可核对的操作，未对 30 个软件逐一安装测试，也未测量用户完成任务所需的时间。

## 优先落到右栏的改动

1. **让用户始终看见监测对象。** 在右栏页签下固定一行，显示机号、当前阶段和只读状态。单机不显示空的切换器。多机共用一份选中机号，切换机号时更新地图高亮和数值。只在用户已开启跟飞时切换跟飞机位。见第 9、11、18、25 项。
2. **把当前位置和全程极值分开。** “飞行监测”首屏先列速度、距当前航点、当前机心距障碍上界。全程最小保守净距单列并注明统计时段。机体半径、碰撞场景版本、电机转速等放在展开项中，发生接触时把发生时间和原因提到前面。见第 3、13、20 项。
3. **让每张图说清读数来源。** 在图名旁保留来源和单位。区分本机采集、队长已收到、全队离线汇总、正演参考场。点选记录时同步标出时刻、飞机和轨迹位置。暂无数据时给出原因，不能把缺失显示成测得的零。见第 6、15、24、27、30 项。
4. **只让内容区滚动。** 保留飞行监测、磁测成图、磁场预览、任务设置四个入口。切换时各自恢复滚动位置。底部开始、暂停、继续、结束和复盘使用现有控制区，避免右栏出现第二套主按钮。见第 1、2、4、11、28 项。

以下可从第 11 行读起。第一列链接到 Felt 官方界面介绍，第二列说明选中图层后右侧显示四类设置，第三列提出实验台自己的做法，即切换机号时在原页更新数据。第三列均是设计建议。

## 地图窗口与对象选择

| 序号与官方依据 | 文档或示例中的界面行为 | 对实验台的建议 |
|---|---|---|
| 01 · [QGIS 3.44 · GUI 图 3.1](https://docs.qgis.org/3.44/en/docs/user_manual/introduction/qgis_gui.html) | 主界面图把菜单、工具栏、面板、地图视图和状态栏分成五类区域。 | 保留完整地图中央区。右栏写对象细节，任务控制和时间留在底部。 |
| 02 · [ArcGIS Pro · Introducing ArcGIS Pro](https://doc.esri.com/en/arcgis-pro/latest/get-started/introducing-arcgis-pro.html) | 教程在“视图”里切换到制图窗格组，留下内容与目录，关闭其他窗格。也可以手动逐个打开。 | 进入监测时先显示航行数据。进入设置时恢复上次编辑位置，不让两套表单同时挤占空间。 |
| 03 · [SuperMap iDesktopX · 界面构成](https://help.supermap.com/iDesktopx/zh/GettingStarted/InterfaceIntroduction.html) | 激活地图和场景时会出现不同的上下文选项卡。图层的可见、可编辑、可选择分别控制。 | 历史任务允许选中、查看和定位矿体。编辑权限单独标注，关闭可见性不会删除数据。 |
| 04 · [GRASS GIS 8.5 · Layer Manager](https://grass.osgeo.org/grass-stable/manuals/wxGUI.html) | 每个地图显示窗口有自己的图层集和区域设置。图层管理器另设命令输出页。 | 监测与复盘各自记住可见图层。右栏给出运行状态，完整日志按需展开。 |
| 05 · [Global Mapper · Getting Started](https://www.bluemarblegeo.com/blog/quick-tips-for-getting-started-with-global-mapper/) | 载入文件后，左侧控制中心列出图层。扳手入口管理全局配置，图层菜单管理符号和标注。 | 将本次任务的参数与单个对象的显示设置分开。操作名称注明作用于哪台飞机或哪一层图。 |
| 06 · [GeoDa · Linking & Brushing](https://geodacenter.github.io/glossary/) | 地图、箱线图等视图动态联动。选中一个视图里的记录，其他已打开视图会同步选中同一批记录。 | 复盘时点击误差曲线上的采样点，同时定位航线位置、时刻和对应读数。 |
| 07 · [Google Earth Pro · Choose layers](https://support.google.com/earth/answer/148130?hl=en-NG) | 左侧图层区域用复选框控制地名、道路、三维建筑等不同内容在地图上的可见性。 | 等高线、规划航线、实景等互不排斥的叠加项用复选框，和只能选一个的视角控件分开。 |
| 08 · [JOSM · Help](https://josm.openstreetmap.de/wiki/Help) | 相同的地图点击在绘制、选择等模式下有不同效果。侧栏面板显示已加载数据和选中内容。 | 进入航点绘制时固定提示点击含义，提供明确的完成与退出按钮。 |
| 09 · [QField · Interact with the map](https://docs.qfield.org/fieldwork/qfield-interface/map-interaction/) | 点中多个重叠要素时先列出候选，选定后可用箭头切换。编辑属性要另点编辑按钮。 | 多机轨迹或矿体重叠时先列出候选，选中对象后再允许跟飞或编辑。 |
| 10 · [GeoNode 5.1 · Map configuration](https://docs.geonode.org/en/5.1.x/user-guide/maps/maps_configuration/maps_conf_overview/) | 点击地图后，面板列出该位置命中的已启用数据集信息。另一项工具显示指针坐标并允许切换坐标参考系。 | 点选位置后按地形、观测、模拟结果分组，东向、北向和高程各自标明单位及基准。 |

## 地图编辑、数据检查与联动

| 序号与官方依据 | 文档或示例中的界面行为 | 对实验台的建议 |
|---|---|---|
| 11 · [Felt · Tour the interface](https://help.felt.com/getting-started/tour-the-interface) | 图例和编辑列表放在左侧。选中图层后右侧才出现详情，可切换样式、筛选、组件、数据四页。 | 右栏顶部一直写清当前对象。选中另一架飞机时更新数值，保留当前页签和阅读位置。 |
| 12 · [Mapbox Studio · Interface](https://docs.mapbox.com/console-tools/studio/studio-interface/) | 左侧管理自定义图层，左下管理底图。点击中央画布某处可查该位置涉及的自定义图层。 | 在磁测图上点选位置时保留底图，在详情区列出该点可查的数据来源。 |
| 13 · [MapTiler Map Designer · Navigating the editor](https://docs.maptiler.com/guides/map-design/editor/) | 左侧设快速编辑、图层、设置和数据源四个面板。配色与字体有直接入口，更精细的过滤和样式编辑放进图层面板。 | 把测区、机型、算法等常用选择摆在前面。网格与模型参数折叠，摘要显示当前取值。 |
| 14 · [CARTO Builder · Layers](https://docs.carto.com/carto-user-manual/maps/layers) | 图层菜单可单独显示某层或显示全部。按图层缩放时会考虑已有筛选条件。 | “定位当前飞机”只定位当前选择。“查看全队”恢复总览，保留既有筛选。 |
| 15 · [kepler.gl · Interactions](https://docs.kepler.gl/docs/user-guides/g-interactions) | 交互面板分别开关提示等功能。悬停提示中展示哪些字段也能手动挑选。 | 悬停只列机号、时刻和读数。点击后把完整记录固定到右栏，便于移动鼠标核对。 |
| 16 · [Mapshaper · The web app](https://mapshaper.org/docs/essentials/web-app.html) | 控制台默认作用于当前图层，也可显式指定目标。空格能开关控制台，但在文本框输入时不会触发。 | 执行导出前显示目标对象。输入参数时屏蔽工作台的全局单键快捷操作。 |
| 17 · [uMap · Gestion des calques](https://discover.umap-project.org/fr/tutorials/6-handling-datalayers/) | 图层选择器提供显隐和缩放。编辑要素时，属性面板最上方的下拉框说明该要素归在哪一层。 | 给多机分配航点时，把归属机号放在航点表前，避免滚动到末尾才发现写错对象。 |
| 18 · [Mapillary · Viewing imagery](https://help.mapillary.com/hc/en-us/articles/115001662325-Viewing-imagery-on-the-Mapillary-web-app-the-complete-guide) | 点击地图图点后，左下出现对应照片，所属序列以蓝色标出。放大照片会缩小地图。 | 放大磁测成果时保留轨迹概览和所选区段高亮，关闭放大后回到原位置。 |
| 19 · [FME Data Inspector 2025.1 · Display Control](https://docs.safe.com/fme/2025.1/html/FME-Form-Documentation/FME-Form/DataInspector/Display-Control.htm) | 按数据集、要素类型分级开关显示。二维显示样式可调透明度、点大小等，能调的选项跟几何类型有关。 | 全队、单机、单类数据分层控制。点观测显示点径，轨迹显示线宽，隐藏无关选项。 |
| 20 · [Google Earth Engine · Code Editor](https://developers.google.com/earth-engine/guides/playground) | 检查器用于查询地图，控制台显示输出，任务页管理长耗时任务。脚本管理另有独立页签。 | 持续显示当前任务阶段。对象属性、后台进度和完整日志分开，避免日志更新顶走正在读的参数。 |

## 遥感影像、点云与摄影测量

| 序号与官方依据 | 文档或示例中的界面行为 | 对实验台的建议 |
|---|---|---|
| 21 · [ESA SNAP 14 · Layer Manager](https://step.esa.int/main/wp-content/help/versions/14.0.0/snap/org.esa.snap.snap.help/desktop/LayerManagerWindow.html) | 图层名称旁的复选框控制显隐。选中图层后用滑块调整透明度，图像视图即时更新。 | 只对已选图层提供透明度滑块。拖动时更新显示，避免触发重新计算。 |
| 22 · [ENVI · Portals](https://www.nv5geospatialsoftware.com/docs/portals.html) | 既能整幅对照，也能在可移动、可缩放的局部窗口比较图层。支持透明度混合、闪烁和垂直分隔线。 | 可在放大视图中用同一范围对照观测和参考场。两侧注明来源、时刻与色标范围。 |
| 23 · [OTB Monteverdi 3.0 · 官方版本说明](https://www.orfeo-toolbox.org/orfeo-toolbox-5-2-and-monteverdi-3-0-are-out/) | 该版本以图层栈组织多幅影像，支持层叠或拼接显示。这里依据的是 3.0 版本说明。 | 同区多次测量按时间列出，先选要比较的两次任务，再进入对比图。 |
| 24 · [Copernicus Browser · Comparing Visualizations](https://documentation.dataspace.copernicus.eu/Applications/Browser.html) | 在目标图层旁加入对比列表，再到对比面板调透明度。收藏的多个视图也能一起加入对比。 | 每张成果图提供“加入对比”，列表展示运行编号和数据口径，进入对比前可以移除。 |
| 25 · [CloudCompare · Graphical User Interface](https://www.cloudcompare.org/doc/wiki/index.php/Graphical_User_Interface) | 对象树承担选择与启用，属性视图说明选中对象，三维视图和控制台是独立区域。 | 选择机号时保留主视图，只更新右栏属性。跟飞作为独立动作，避免选中即飞转镜头。 |
| 26 · [LiDAR360 · Layer Management](https://www.greenvalleyintl.com/docs/lidar360/ToolReference/VectorEditor/LayerManagement.html) | 新建矢量图层先选点或线。点设置颜色和大小，线还要指定线型。删除当前层或全部层会弹出对话框。 | 新增测点与新增测线分别呈现必填项。“移除当前航线”和“清空全部航线”分开，并说明影响范围。 |
| 27 · [PIX4Dmapper · rayCloud Layers](https://support.pix4d.com/hc/en-us/articles/202558029) | 左栏分相机、射线、连接点等图层。射线可显示选中点与对应相机的关系，处理区域存在时才出现相应图层。 | 只有选中观测点且存在投递记录时才提供来源连线。没有记录时说明原因，不能画出推定送达关系。 |
| 28 · [Agisoft Metashape · Project window and Panes](https://agisoft.freshdesk.com/support/solutions/articles/31000179307-project-window-and-panes) | 模型与正射视图有各自的显示控制。工作区、属性、照片、任务、控制台等窗格可通过视图菜单开关。 | 三维与平面成图分别记住显示选项。关闭日志和详情时保留任务状态与复盘入口。 |
| 29 · [RealityScan · Find Your Images](https://rshelp.capturingreality.com/en-US/tutorials/quickstart_1.htm) | 三栏布局同时提供影像列表、二维影像和帮助。视图右上角标出类型，点左侧条目能切换当前影像。 | 图题始终写清当前是实景、正演参考场还是飞行观测。帮助跟随当前页签。 |
| 30 · [WebODM · Measuring Stockpiles](https://docs.webodm.org/tutorials/measuring-stockpile-volume/) | 从任务面板进入二维地图，发起测量、逐点圈定、完成测量，随后显示计算中，最后才给出体积结果。 | 磁测成图分别显示待采集、采集中、计算中和已有结果。尚无有效值时保留原因，不能以零代替。 |

## 三个验收场景

- **多机监测**　从一号机切到二号机，检查标题、位置、速度、轨迹高亮是否一起变化。若当前仅有一号机读数，二号机位置标明暂无回传，不借用一号机数值。
- **复盘追溯**　点选一个磁测点，确认图名、采集飞机、采集时刻与单位在同一视野。切到队长已收数据，未送达的样本不计入该图，离线汇总仍可追溯原始记录。
- **长表单与只读任务**　展开网格与模型参数，滚到表单末尾再返回监测。任务状态和控制权限始终可见，之前的阅读位置保留。只读用户能查看并定位对象，不能误提交参数。

这些样例支持先解决选错对象、混淆数据来源和滚动时丢失状态的问题。固定栏高度、字号和折叠默认值仍需用实际窗口及任务数据验证。
