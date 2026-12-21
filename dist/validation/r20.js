(() => {
  'use strict';
  const get = id => document.getElementById(id);
  const runs = window.R20_RUNS;
  if (!runs || runs.length !== 5) {
    get('runs').textContent = '记录未加载，请检查 r20-data.js 是否与核验页保存在同一目录。';
    return;
  }
  const sites = [
    ['高山露头','Piz d’Err · 高山露头'],
    ['Wasatch 山麓','Wasatch · 山麓居民区'],
    ['瑞士地表栅格','瑞士山谷 · 激光雷达地表栅格'],
    ['瑞士分类点云','瑞士山谷 · 分类点云'],
    ['Webots 双机对照','Wasatch · 双机分区']
  ];
  const count = x => x.toLocaleString('zh-CN');
  const fixed = (x,n=2) => x.toFixed(n).replace(/^-0(\.0+)?$/, '0$1');
  const signed = x => (x>0 ? '+' : '') + fixed(x,3);
  const colors = ['#3986ff','#b7e8f9','#56d8b7','#ffcd60','#ff634c'];
  const rgb = colors.map(col => col.slice(1).match(/../g).map(v=>parseInt(v,16)));
  document.querySelector('.ramp div').style.background = 'linear-gradient(to right,' + colors.join(',') + ')';
  function color(nt) {
    const p = Math.min(4, Math.max(0, (nt+3)/3)), i = Math.min(3,Math.floor(p));
    return 'rgb('+rgb[i].map((v,j)=>Math.round(v+(rgb[i+1][j]-v)*(p-i))).join(',')+')';
  }
  const clamp = (x,n) => Math.max(0, Math.min(n-1, Math.floor(x)));
  const map = get('map'), plot = get('profile');
  let run, grid, cells, traces, major, cursor, sorted;
  function trace(track) {
    const p = track.start.slice(), path = new Path2D();
    const [x0,y0,x1,y1] = grid.box;
    function point(method) {
      path[method]((p[0]/1000-x0)/(x1-x0)*grid.nx, (y1-p[1]/1000)/(y1-y0)*grid.ny);
    }
    point('moveTo');
    // Each recorded block has identical consecutive millimetre displacements.
    // The endpoint of that straight segment yields the exact same projected line.
    for (const [n,dx,dy,dz] of track.steps) {
      p[0]+=n*dx; p[1]+=n*dy; p[2]+=n*dz;
      point('lineTo');
    }
    return path;
  }
  function canvas(node) {
    const {width:w,height:h} = node.getBoundingClientRect(), ratio = window.devicePixelRatio || 1;
    node.width = Math.round(w*ratio); node.height = Math.round(h*ratio);
    const c=node.getContext('2d');
    c.setTransform(node.width/w,0,0,node.height/h,0,0);
    c.font='12px Consolas, monospace'; c.textBaseline='middle';
    c.fillStyle='#b1c8d2'; c.strokeStyle='#243d49';
    return {w,h,c};
  }
  function line(c,x,y,X,Y) {
    c.beginPath(); c.moveTo(x,y); c.lineTo(X,Y); c.stroke();
  }
  function mapBounds(w) {
    return {x:38, y:23, size:w-58};
  }
  function paintMap() {
    const {w,c}=canvas(map), {x,y,size}=mapBounds(w), sx=size/grid.nx, sy=size/grid.ny;
    const [x0,y0,x1,y1]=grid.box;
    const cy=Math.floor(cursor/grid.nx), cx=cursor%grid.nx;
    c.fillStyle='#0a171f'; c.fillRect(x,y,size,size);
    c.fillStyle='#a7bac4';
    for(let i=0;i<=8;i++) {
      const dx=x+size*i/8, dy=y+size*i/8;
      c.strokeStyle=i===4 ? '#3c5d6a' : '#203945';
      line(c,dx,y,dx,y+size); line(c,x,dy,x+size,dy);
      if(i%2===0) {
        c.textAlign='right'; c.fillText(y1-(y1-y0)*i/8,x-7,dy);
        c.textAlign='center'; c.fillText(x0+(x1-x0)*i/8,dx,y+size+13);
      }
    }
    c.fillText(document.documentElement.lang==='en'?'Easting / m':'东向 / 米',x+size/2,y+size+30);
    c.textAlign='left'; c.fillText(document.documentElement.lang==='en'?'Northing / m':'北向 / 米',2,7);
    c.strokeStyle='#415f6d'; c.strokeRect(x,y,size,size);
    for(const [id,,,,,nt] of grid.cells) {
      c.fillStyle=color(nt);
      c.fillRect(x+(id%grid.nx)*sx, y+(grid.ny-1-Math.floor(id/grid.nx))*sy,sx-.12,sy-.12);
    }
    if(get('showTrack').checked) {
      c.save(); c.translate(x,y); c.scale(sx,sy);
      c.lineWidth=1.35/sx; c.strokeStyle='#112739'; c.setLineDash([4/sx,3/sx]);
      for(const path of traces)c.stroke(path);
      c.setLineDash([3/sx,4/sx]); c.lineDashOffset=3/sx; c.strokeStyle='#ffffff';
      for(const path of traces)c.stroke(path);
      c.restore();
    }
    const px=x+(cx+.5)*sx, py=y+(grid.ny-cy-.5)*sy;
    c.strokeStyle='#ffc16075'; c.setLineDash([3,5]); line(c,px,y,px,y+size); line(c,x,py,x+size,py);
    c.setLineDash([]); c.beginPath(); c.arc(px,py,Math.max(6,sx*1.2),0,2*Math.PI);
    c.strokeStyle='#09191f'; c.lineWidth=4; c.stroke();
    c.strokeStyle='#ffc160'; c.lineWidth=2; c.stroke();
  }
  function profileBounds(w) { return {x:37, size:w-52}; }
  function paintProfile() {
    const {w,h,c}=canvas(plot), {x,size}=profileBounds(w);
    const first=Math.floor(cursor/grid.nx)*grid.nx;
    const y=nt=>10+(9-nt)*(h-43)/12, step=size/grid.nx;
    const [x0,,x1]=grid.box;
    c.textAlign='right';
    for(const value of [-3,0,3,6,9]) {
      c.strokeStyle=value===0?'#71919f':'#29414b';
      line(c,x,y(value),x+size,y(value)); c.fillText(value===9?'9 nT':value,x-6,y(value));
    }
    c.textAlign='center';
    for(let i=0;i<=4;i++)
      c.fillText(i===2?(document.documentElement.lang==='en'?'E 0 m':'东向 0 米'):fixed(x0+(x1-x0)*i/4,0),x+size*i/4,h-12);
    for(let i=0;i<grid.nx;i++) {
      const cell = cells.get(first+i), px=x+i*step;
      if(cell) {
        const nt=cell[5]; c.fillStyle=color(nt);
        c.fillRect(px+.1,Math.min(y(0),y(nt)),Math.max(1,step-.6),Math.max(1,Math.abs(y(0)-y(nt))));
      }
      if(first+i===cursor) {
        c.strokeStyle='#ffc160'; line(c,px+step/2,6,px+step/2,h-29);
        if(cell) {
          c.fillStyle='#ffc160'; c.beginPath(); c.arc(px+step/2,y(cell[5]),4,0,Math.PI*2); c.fill();
          c.strokeStyle='#16212b'; c.stroke();
        }
      }
    }
  }
  function select(index) {
    cursor=index;
    const row=Math.floor(index/grid.nx), col=index%grid.nx;
    const cell=cells.get(index);
    get('position').textContent=`北向第 ${row+1} 行 · 东向第 ${col+1} 列`;
    for(const button of get('rows').children)button.setAttribute('aria-pressed', Number(button.value)===row);
    get('anomaly').textContent=cell ? signed(cell[5])+' nT' : '此格无有效读数';
    get('probe').textContent=cell ? `${run.shared ? cell[9]+' 号机 · ':''}${cell[1]} 次读数的平均磁异常` : '';
    if(cell) {
      const [,n,e,north,u,a,total] = cell;
      get('reading').textContent=`这 ${n} 次读数的平均位置为东 ${fixed(e)} 米、北 ${fixed(north)} 米、本地高程 ${fixed(u)} 米。平均总场 ${fixed(total,3)} nT，比同位置背景场平均${a>=0?'高':'低'} ${fixed(Math.abs(a),3)} nT。`;
    } else get('reading').textContent='空格不计作零磁异常。点选有颜色的格子，或按“后一格”查看下一条记录。';
    paintMap(); paintProfile();
  }
  function shift(dir) {
    const sequence = dir>0 ? sorted : [...sorted].reverse();
    select(sequence.find(id => dir*(id-cursor)>0) ?? sequence[0]);
  }
  function pickX(e,node,bounds) {
    const rect=node.getBoundingClientRect(), {x,size}=bounds(rect.width);
    return clamp((e.clientX-rect.left-x)*grid.nx/size,grid.nx);
  }
  map.onclick=e=>{
    const rect=map.getBoundingClientRect(), {y,size}=mapBounds(rect.width);
    const row=clamp((1-(e.clientY-rect.top-y)/size)*grid.ny, grid.ny);
    select(row*grid.nx+pickX(e,map,mapBounds));
  };
  plot.onclick=e=>select(cursor-cursor%grid.nx+pickX(e,plot,profileBounds));
  plot.onkeydown=map.onkeydown=e=>{
    const delta={ArrowDown:-grid.nx, ArrowUp:grid.nx, ArrowLeft:-1, ArrowRight:1}[e.key];
    if(!delta)return;
    e.preventDefault();
    if((delta===1 && cursor%grid.nx===grid.nx-1)||(delta===-1 && cursor%grid.nx===0))return;
    select(clamp(cursor+delta,grid.nx*grid.ny));
  };
  get('showTrack').onchange=()=>{
    get('trackKey').hidden=!get('showTrack').checked;
    paintMap();
  };
  get('prev').onclick=()=>shift(-1);
  get('next').onclick=()=>shift(1);
  function setRun(i) {
    run=runs[i]; grid=run.grid; cells=new Map(grid.cells.map(v=>[v[0],v]));
    sorted=Array.from(cells.keys()).sort((a,b)=>a-b);
    traces=run.tracks.map(trace);
    const {result,tracks}=run, pair=run.shared;
    const collision=result.collision, readings=grid.accepted;
    const [x0,y0,x1,y1]=grid.box, width=x1-x0;
    const perRow=Array(grid.ny).fill(0);
    sorted.forEach(k=>perRow[Math.floor(k/grid.nx)]++);
    major=perRow.flatMap((v,k)=>v===Math.max(...perRow)?[k]:[]);
    const labels=pair ? ['南 · 1 号机','北 · 2 号机'] : ['南侧','中部','北侧'];
    get('rows').replaceChildren(...major.map((row,j)=>{
      const btn=document.createElement('button');
      btn.value=row; btn.textContent=labels[j] || '第 '+(row+1)+' 行';
      btn.onclick=()=>select(row*grid.nx+cursor%grid.nx);
      return btn;
    }));
    for (const button of get('runs').children)button.setAttribute('aria-pressed',Number(button.value)===i);
    get('site').textContent=sites[i][1];
    get('method').textContent=pair ? 'Webots · 共享物理世界' : '运动学 · 单机';
    get('setup').textContent=`${width} × ${y1-y0} 米测区 · ${run.lines} 条定高测线 · ${pair?'每机 1 个探头':'4 个探头'} · 每个探头每秒 ${run.sensor.sampling_hz} 次`;
    get('totals').innerHTML=[
      ['仿真时长',fixed(result.time_s,2),'秒'],
      ['有效读数',count(readings),'次'],
      ['有读数的格子',cells.size,'/ '+count(grid.nx*grid.ny)]
    ].map(([label,value,unit])=>`<div><dt>${label}</dt><dd>${value}<small>${unit}</small></dd></div>`).join('');
    get('scope').textContent=pair ?
      `两机各采 ${tracks[0].readings} 次，共覆盖 ${cells.size} 格。与 Wasatch 单机使用同一正演场，机数、测线、探头和采样频率不同，不能据时长比较效率。` :
      `${count(tracks[0].times)} 个采样时刻 × ${tracks[0].sensors.length} 个探头，共 ${count(readings)} 次读数。同一格内的重复读数计入均值，点选地图或剖面即可查看。`;
    get('gridKey').textContent=`${grid.nx} × ${grid.ny} 格 · 每格宽 ${width/grid.nx} 米`;
    get('trackKey').textContent=pair?'两机仿真航迹':'单机仿真航迹';
    get('safety').textContent=pair ? `最近机心距 ${fixed(collision.nearest_aircraft.center_distance_m)} 米 · 未触发碰撞` :
      `最小安全包络余量 ${fixed(collision.minimum_clearance_m)} 米 · 未触发碰撞`;
    const {trees,buildings,bridges}=collision.counts;
    const paragraphs=[
      ['数据来源',`${run.source}${run.doi?' · DOI '+run.doi:''}。${run.center?'测区中心经纬度 '+run.center.map(v=>fixed(v,5)).join('，')+'。':''}两项瑞士山谷数据覆盖同一地点。`],
      ['场景地物',`${count(trees)} 棵树、${buildings} 栋建筑、${bridges} 处桥面。这些是模型中的对象数，空缺不能说明当地没有地物。`],
      ['飞行方式',`${run.vehicle}。指令速度 ${run.drone.tracking_speed_mps} 米/秒。${pair?'两机共享物理时钟，同型号刚体每架质量 '+run.mass+' 千克，参数为估算值。':'运动学沿航点飞行，未求解机体动力学。'}`],
      ...tracks.map((t,k)=>[`${k+1} 号机`,`记录 ${count(t.n)} 个机体位置，航程 ${fixed(t.length)} 米。机体和探杆包围范围相对地形及地物上界的最小余量为 ${fixed(t.collision.minimum_clearance_m)} 米。`]),
      ['读图口径',`格子从西南角开始编号。每次探头读数按实际仿真位置归格，可能与机体轨迹有偏移。共收到 ${count(grid.seen)} 次，剔除无效、越界、非有限或饱和读数 ${count(grid.seen-grid.accepted)} 次。图中航迹以毫米记录，剖面显示所选网格行的平均磁异常。`],
      ['追溯标识',`${result.run} · ${run.asset} · 正演场文件校验值 ${run.field_sha}`]
    ];
    get('details').replaceChildren(...paragraphs.map(([label,content])=>{
      const p=document.createElement('p'), b=document.createElement('b');
      b.textContent=label+'　'; p.append(b,content); return p;
    }));
    select(major[pair?0:1]*grid.nx+Math.floor(grid.nx/2));
  }
  get('save').onclick=()=>{
    const rows=[['格号_从0起','有效读数次数','平均东向_米','平均北向_米','平均本地高程_米','平均磁异常_nT','平均总场_nT','最低探头高程_米','最高探头高程_米','机号','东向列_从1起','北向行_从1起']];
    for(const id of sorted)rows.push([...cells.get(id),id%grid.nx+1,Math.floor(id/grid.nx)+1]);
    const csv=new Blob(['\ufeff'+rows.map(row=>row.join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'});
    const url=URL.createObjectURL(csv), a=document.createElement('a');
    a.download=run.result.run+'-observed.csv'; a.href=url; a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  };
  function route() {
    const id=location.hash.slice(1), i=runs.findIndex(r=>r.result.run===id);
    setRun(i<0 ? 0 : i);
  }
  sites.forEach(([label],i)=>{
    const btn=document.createElement('button');
    btn.value=i; btn.textContent=label;
    btn.onclick=()=>{location.hash=runs[i].result.run;};
    get('runs').append(btn);
  });
  route();
  addEventListener('hashchange',route);
  addEventListener('aeromaglanguage',()=>{paintMap();paintProfile();});
  const resize=new ResizeObserver(()=>{paintMap();paintProfile();});
  resize.observe(map); resize.observe(plot);
})();
