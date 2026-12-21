# R24 · 30 个仿真与科学可视化界面的设计核对

本次查阅了 30 款不同产品的官方界面文档、教程或示例，重点看用户在看三维场景的同时，怎样找到参数、判断状态、确认改动和回看结果。其中仿真建模与工程分析 9 款、科学可视化 10 款、机器人仿真与规划 6 款、飞行与地面站 5 款。同一产品的多个页面只计一次。没有把工业制图、地理信息系统、地图服务或网页设计工具计入样本。

这些资料能证明特定交互在对应版本中存在。这里没有对 30 款软件做安装测试、像素测量或用户操作计时，也没有据此推断最佳栏宽、字体或操作效率。表中第一列可直接打开核对依据，第二列描述原产品，第三列是航磁工作台的设计建议。

## 最值得先改的地方

右栏应当让人一眼看清**当前改谁、改哪一项、改完会影响什么**。以第 05 项为例，HyperView 在上方列出对象，选中后在下方以名称和值两列显示属性。在航磁工作台里，可以把上方压缩为“当前飞机”的选择框，把下方拆成参数名称、输入值、单位三列。单位独立成列是针对本项目的建议。

1. **顶部保留对象与状态。** 任务页显示实验名称和运行状态，机群页显示当前飞机或选中的架数，磁体页显示当前磁体。长名称用整行，切换对象后标题和表单一起刷新。可核对第 02、05、08、24 项。
2. **中间只滚动参数正文。** 先展示飞行后端、架数、速度、净空，再按需展开起点、控制器和机间通信。相邻数值的小数点尽量对齐，单位固定在输入框外。起点的东向、北向和高程分三行共用一组标题。“按障碍上界与净空自动设高”紧邻高程。可核对第 01、04、22、23 项。
3. **操作与阻塞原因靠在一起。** 让开始、暂停或继续留在稳定位置。结束实验与可恢复的操作留出距离，保留现有归档确认。检查失败时就近显示第一条可修复的问题，并提供跳到对应字段的入口。可核对第 10、25、26 项。
4. **画布留给场景与即时反馈。** 视角、图层和点选读数贴近画布。显隐、选中、参与计算使用分别命名的控件。参数区不要重复堆叠长期不变的图例和逐秒刷新的日志。可核对第 12–17、21、27–29 项。

## 一、仿真建模与工程分析

|编号与官方依据|界面里可以核对的细节|航磁工作台可采用的做法|
|---|---|---|
|01 · [COMSOL Multiphysics 6.4 · 基本导航](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_ref_environment.18.03.html)|单击模型树节点会打开对应设置。按 Ctrl、Alt 加上或下方向键可在设置窗口的相邻章节间移焦。|任务、磁体与机群各自有清楚的分组标题。校验失败时展开对应组并将焦点送到有问题的字段。|
|02 · [Simulink · Property Inspector](https://au.mathworks.com/help/simulink/slref/propertyinspector.html)|属性面板可以保持打开，选中别的模型元素时原位更新。部分高级设置保留在单独的对话框里。|从第一架切到第二架时沿用原有栏位顺序。收起源码、机型细节等低频内容，保留当前飞机名称。|
|03 · [SimScale · Workbench](https://www.simscale.com/docs/platform/)|选择分析类型后，导航树列出所需设置。选中节点打开设置，勾号或回车保存，关闭按钮或 Esc 放弃本次编辑。文档另列切换设置面板时的自动保存行为。|明确显示当前草稿的保存状态。已有自动保存的字段不要再附一个含义不清的“应用”按钮。临时选择器单列确认和取消。|
|04 · [Ansys Mechanical · Details Pane](https://ansyshelp.ansys.com/public/Views/Secured/corp/v242/en/wb_sim/ds_Details_View.html)|属性按类别组织，用加粗的可折叠标题分隔。范围、枚举、几何选择分别可使用滑块、下拉框和应用或取消。|保持标题与字段的字号层次。连续值允许精确键入，离散后端用选择框，三维点选起点时才出现采纳或撤销。|
|05 · [Altair HyperView · Entity Editor](https://www.help.altair.com/2021/hwdesktop/hwx/topics/panels/results_browser_entity_editor_r.htm)|在结果浏览器上半区选择实体后，下半区自动显示该实体的属性。Name 和 Value 两列下的内容随实体类型变化。|磁体列表和当前磁体属性上下对应。密集参数统一名称、值和单位的纵向基线，长描述放在字段下方。|
|06 · [Abaqus/CAE · 模型树](https://docs.software.vt.edu/abaqusv2026/English/SIMACAECAERefMap/simacae-c-topmodeltreeoverview.htm) 与 [结果树](https://docs.software.vt.edu/abaqusv2026/English/SIMACAECAERefMap/simacae-c-topresultstreeoverview.htm)|模型与结果共用侧边位置，可由页签切换。结果树按输出数据库、分析步与历史输出等组织结果。|同一栏位分开编辑草稿与浏览该次实验结果。查看归档时明确显示运行编号，避免把旧实验结果误认为当前配置。|
|07 · [OpenModelica OMEdit · 工作视图](https://openmodelica.org/doc/OpenModelicaUsersGuide/latest/omedit.html)|仿真成功后会激活绘图视图。调试视图则集中呈现栈帧、断点和变量。|成功时突出“查看结果”，失败时直接显示失败阶段和日志入口。保留用户原来观察的三维视角。|
|08 · [AnyLogic · Properties view](https://www.anylogic.help/anylogic/ui/properties-view.html)|属性视图默认停靠在右边。多选时只显示选中对象共有的属性。若取值不同，字段显示多个值的标记。|批量修改飞机时显示受影响的架数。不同速度保留“多个值”的状态，只有主动填写的字段才批量覆盖。|
|09 · [NetLogo · Interface Guide](https://docs.netlogo.org/interface.html)|界面页可显示、隐藏和调整命令中心的尺寸。编辑控件时可开启网格吸附以便对齐。|为运行日志提供独立的折叠和调高操作。隐藏日志后，状态与告警仍可见，画布收回空出的高度。|

## 二、科学可视化

|编号与官方依据|界面里可以核对的细节|航磁工作台可采用的做法|
|---|---|---|
|10 · [ParaView · Filtering Data](https://docs.paraview.org/en/latest/UsersGuide/filteringData.html)|当前数据不符合过滤器要求时，对应菜单项禁用。在 Windows 和 Linux 上悬停时，状态栏会解释原因。|当算法限制可用后端、测线少于飞机数量或场景仍在准备时，在禁用项旁给出原因和修复入口。键盘和触屏也应可读。|
|11 · [VisIt · Working with Plots](https://visit-sphinx-github-user-manual.readthedocs.io/en/v3.2.2/gui_manual/Plots/Working_with_Plots.html)|图形列表允许多选。临时隐藏、删除和双击打开属性是分开的操作。|多条飞行轨迹可以一起隐藏，删除实验仍需在记录页单独操作。隐藏一架飞机的轨迹不改变它的采样。|
|12 · [OVITO · Viewport layers](https://docs.ovito.org/reference/viewports/layers/index.html)|在视口中点选叠加层，会在图层列表中选中对应层并显示参数。文字、色标、坐标标记可以直接拖动。|画布选中测线、磁体或探头时，右栏同步定位。拖动色标只改变标注位置。|
|13 · [napari · Viewer tour](https://napari.org/stable/getting_started/viewer.html)|列表上方的控制区随选中图层类型变化。数据维度超过二维时，维度滑块位于画布下方、状态栏上方。|三维地形的显隐和透明度跟随图层。沿时间浏览飞行帧或沿高程查看切片时，滑块紧贴画布。|
|14 · [3D Slicer · User Interface](https://slicer.readthedocs.io/en/latest/user_guide/user_interface.html?highlight=reformat)|模块面板底部的 Data Probe 显示指针位置对应的数据。三维视图控制区可以临时显示，也可以用图钉保持展开。|将光标所在位置的东向、北向和地面高程集中展示。需要长时间核对净空时，允许固定读数。|
|15 · [UCSF ChimeraX · Model Panel](https://www.cgl.ucsf.edu/chimerax/docs/user/tools/modelpanel.html)|名称、编号、颜色、显示和选择各有独立列。部分选中时，选择框显示短横线。|机群列表按行显示机号、轨迹色、可见性和选择状态。只有部分飞机显示时，总开关使用混合状态。|
|16 · [VMD · Molecule List](https://www.ks.uiuc.edu/Research/vmd/current/ug/node40.html)|每个分子有唯一编号和独立状态。默认操作对象、参与批量动作的对象以及可见对象可以不同。|区分“镜头跟随”“批量编辑”和“显示轨迹”。切换镜头跟随对象时，不要连带改变其他飞机的数据筛选。|
|17 · [Cytoscape · Quick Tour](https://manual.cytoscape.org/en/stable/Quick_Tour_of_Cytoscape.html)|网络列表与数据表按不同职责放置，后者列出节点、边或整个网络的属性。面板可停靠或浮动。|用单独的数据抽屉浏览多机消息、发送时刻和到达时刻，让任务设置保持短小。|
|18 · [Gwyddion · Main Window](https://gwyddion.net/documentation/user-guide-en/main-window.html)|缩放与三维显示放入视图工具组，直接处理数据选区的操作集中在工具面板。用户可调整按钮分组。|视角复位、俯视和近看归入画布视图组。编辑测线、调整起点等会修改草稿的动作独立放置。|
|19 · [LAMMPS-GUI · Visualize LAMMPS snapshots](https://docs.lammps.org/Howto_viz.html)|运行过程中有新输出图像时，程序可把它们载入幻灯查看器，支持逐帧浏览或连续播放。|回放按已落盘的样本帧更新。标出当前帧与已产生的总帧数，并指明是否仍在接收新帧。|
|20 · [ImageJ · Tools](https://imagej.net/ij/docs/guide/146-19.html)|椭圆选区由长轴和短轴端点上的四个控制点调整。拖动长轴端点可旋转或改变尺寸，拖动短轴端点可调整偏心程度。|磁体的方向与尺寸分别提供可识别的控制点。拖动时在右栏同步显示对应数值，保留键盘精确输入。|

## 三、机器人仿真与规划

|编号与官方依据|界面里可以核对的细节|航磁工作台可采用的做法|
|---|---|---|
|21 · [Gazebo Harmonic · Understanding the GUI](https://gazebosim.org/docs/harmonic/gui/)|场景右键菜单可以调出碰撞体和质心等可视化内容。网格设置以插件形式出现在右侧实体树下。|碰撞上界、探杆范围与地质面放在按需展开的检查工具里。打开诊断时清楚显示当前正在看哪一层。|
|22 · [Webots · Scene Tree 与 Field Editor](https://raw.githubusercontent.com/cyberbotics/webots/master/docs/guide/the-scene-tree.md)|选中字段后在场景树下方编辑。双击或按回车可把焦点送入第一个可编辑项，按 Tab 可沿字段继续导航。|用户从对象列表进入磁体参数时可以直接键入。让 Tab 顺序与页面从上到下的顺序一致。|
|23 · [MuJoCo · User Interface](https://mujoco.readthedocs.io/en/stable/programming/ui.html)|官方以 simulate.cc 查看器解释界面，控件可分成可折叠章节。内容高度随章节、项目及展开状态变化。|使用自然高度的折叠组，避免给短组预留大量空白。展开高级参数时只让参数正文滚动。|
|24 · [NVIDIA Isaac Sim · Getting Around](https://docs.nvidia.com/learning/physical-ai/getting-started-with-isaac-sim/latest/building-and-importing-robots-in-isaac-sim/01-getting-around-isaac-sim.html)|带标注的窗口示例把视口放在中央，右上为场景树，右下为所选对象的属性。变换分为平移、方向与缩放。|宽屏把对象选择留在右栏上部，姿态和位置在下部。窄屏把树压缩成当前对象选择器，优先保留可编辑区域。|
|25 · [MoveIt · RViz 运动规划教程](https://moveit.picknik.ai/main/doc/tutorials/quickstart_in_rviz/quickstart_in_rviz_tutorial.html)|规划、播放与执行可分别触发。教程特别提醒，目标变化后若未重新规划，播放可能显示上一次的航点。|换地形、算法、起点或测线数后，立即标为“预览已过期”。新预览生成前避免将上一版路径展示成当前计划。|

## 四、飞行仿真、地面站与飞控

|编号与官方依据|界面里可以核对的细节|航磁工作台可采用的做法|
|---|---|---|
|26 · [QGroundControl · Fly View Toolbar](https://docs.qgroundcontrol.com/master/en/qgc-user-guide/fly_view/fly_view_toolbar.html)|状态指示器可以展开不可用原因，每条问题还能继续查看详情，已解决的问题从列表中移除。|任务栏提供单个“检查未通过”入口，展开后列出阻塞原因。修复一项后及时移除，并把仍未解决的错误留在原处。|
|27 · [Mission Planner · Flight Data](https://ardupilot.org/planner/docs/mission-planner-flight-data.html)|用户可以勾选希望叠加到飞行画面的遥测项。完整遥测可以在状态区域查阅。|主画面默认只留当前飞机、仿真时间和净空等关键读数。探杆姿态、采样时刻和机间延迟在详情里查看。|
|28 · [MAVProxy · Graphical Console](https://ardupilot.org/mavproxy/docs/modules/console.html)|菜单下方首行集中显示飞行模式、状态和传感器可用性，后面的行显示选定的传感器读数。|把“采样中、未启用、无数据”与磁场数值分开。暂未取得样本时保留缺测标记，防止把缺测读成零。|
|29 · [Betaflight · Receiver Tab](https://betaflight.com/docs/wiki/app/receiver-tab)|接收机预览区同时显示各通道数值、图形和这些输入对飞行器动作的影响。|编辑探杆偏移和采样参数时，联动展示探头位置或采样间距。在预览上明确标注来源，避免与实测读数混淆。|
|30 · [X-Plane 12 · Configuring Flight Controls](https://www.x-plane.com/manuals/desktop/)|校准时移动摇杆，对应轴的指示条会随输入变化。遇到识别异常时，可以在设置页右列重新指定轴。|编辑东向、北向或高程时，画布只强调当前轴与方向。键入数值后立即更新起点预览，帮助发现轴向错误。|

## 建议用真实任务复核的操作

- 打开已有任务，先只用键盘依次修改速度、净空与起点高程。检查名称、数值和单位是否始终能一起看见，错误反馈能否定位到同一字段。
- 切换单机和机群，再切换运动学和 Webots。核对不适用的控制器选项是否隐藏或说明原因，各机设置能否正确恢复。
- 更换地形后，在航片尚未加载、路径重新计算和磁场尚未准备好三个阶段分别打开工作台。检查是否能区分视觉加载、计划失效与真正阻止启动的问题。
- 选择一架飞机并隐藏另一架轨迹，暂停、继续并结束本次仿真。核对可见性不会改变已采集的数据，结束前仍能看到归档范围。
- 用长实验名称、较大字号和窄窗口重复上述操作。确认焦点没有被固定栏遮挡，滚动参数不会改变三维视角，当前对象与关键操作均可找到。
