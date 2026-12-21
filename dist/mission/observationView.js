// Only UI-facing virtual sensor readings reach this module. No field or planner predictions.
import * as T from 'three'
import {paintGrid,legend,colorIndex,palette} from './fieldPaint.js'
import {surveyGrid} from './surveyGrid.js'

const nice=(x,d=2)=>Number(x.toFixed(d))
const element=(root,name)=>root.querySelector('[data-measure="'+name+'"]')
const colors=palette.map(([r,g,b])=>new T.Color('rgb('+r+','+g+','+b+')'))

export function readingScale(cells,index=5){
 const low=Math.min(...cells.map(row=>row[index])),high=Math.max(...cells.map(row=>row[index]))
 const pigment=row=>colors[colorIndex(row[index],low,high)]
 return {low,high,pigment}
}

function download(data,id){
 const csv=['cell_id,col_e,row_n,x_min_m,y_min_m,x_max_m,y_max_m,count,east_mean_m,north_mean_m,up_mean_m,up_min_m,up_max_m,anomaly_mean_nT,total_mean_nT,aircraft']
 const [x0,y0,x1,y1]=data.box,dx=(x1-x0)/data.nx,dy=(y1-y0)/data.ny
 for(const [cell,count,e,n,z,a,total,min,max,mask] of data.cells){
  const i=cell%data.nx,j=Math.floor(cell/data.nx)
  const aircraft=Array.from({length:8},(_,k)=>k+1).filter(k=>mask&(1<<(k-1)))
  csv.push([cell,i,j,x0+dx*i,y0+dy*j,x0+dx*(i+1),y0+dy*(j+1),count,e,n,z,min,max,a,total,aircraft.join('|')].join(','))
 }
 const link=document.createElement('a')
 link.href=URL.createObjectURL(new Blob([csv.join('\r\n')],{type:'text/csv;charset=utf-8'}))
 link.download=id+'-magnetic-grid.csv';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000)
}

// A separate Three.js point layer. All locations are bin centroids of accepted positions.
export function readingLayer(){
 const geometry=new T.BufferGeometry(),material=new T.PointsMaterial({size:6,vertexColors:true,sizeAttenuation:false})
 const layer=new T.Points(geometry,material)
 layer.renderOrder=8
 layer.frustumCulled=false
 let capacity=0
 function fill(cells,pigment){
  if(cells.length>capacity){
   capacity=2**Math.ceil(Math.log2(cells.length))
   geometry.dispose()
   for(const attr of ['position','color'])geometry.setAttribute(attr,new T.BufferAttribute(new Float32Array(capacity*3),3))
  }
  const {position,color}=geometry.attributes
  cells.forEach((row,i)=>{
   position.setXYZ(i,row[2],row[3],row[4])
   const c=pigment(row)
   color.setXYZ(i,c.r,c.g,c.b)
  })
  if(cells.length)position.needsUpdate=color.needsUpdate=true
  geometry.setDrawRange(0,cells.length)
 }
 return {layer,fill}
}

export function mapPanel(root,view){
 root.innerHTML=`<div class="fieldTitle"><strong>总场异常</strong><small data-measure="status">等待探头采样</small></div>
 <div class="fieldCard">
   <div class="fieldSwitch" data-measure="switch"><button data-measure="surface">插值成图</button><button data-measure="samples">仅观测格</button></div>
   <div class="fieldImage" data-measure="image">
    <div data-measure="frame" style="position:relative;margin:auto;max-width:100%">
     <canvas data-measure="plot" aria-label="磁测总场异常，向右为东，向上为北" style="display:block;width:100%;height:auto;max-height:none"></canvas>
     <i data-measure="marker" aria-hidden="true" style="position:absolute;transform:translate(-50%,-50%);width:16px;height:16px;border:1px solid white;border-radius:50%;pointer-events:none"></i>
    </div><b>↑ 北</b>
   </div>
   <div class="fieldRange" data-measure="bounds"></div>
   <div class="fieldScale"></div><div class="fieldRange values"></div>
   <output data-measure="info"></output>
 </div>
 <div class="libLine surveyTools"><button data-measure="layer">显示三维测点</button><button data-measure="csv">导出观测格</button></div>
 <details class="surveyNotes"><summary>数据与成图方法</summary>
 <p data-measure="quality"></p>
 <p data-measure="source"></p>
 <p>有读数的格子保留探头总场异常的平均值。插值只用这些格子的平均位置和读数，按三角网线性估计。测点外侧和过大的间隙留空。不同高度的测量未校正到同一平面。</p>
 <p>导出文件只含观测格，保留总场异常和总场强度。每条读数的总场异常等于模拟探头读出的强度减去当地背景强度。</p></details>`
 const get=k=>element(root,k),plot=get('plot'),info=get('info')
 const scale=root.querySelector('.fieldScale'),ticks=root.querySelector('.fieldRange.values')
 get('layer').hidden=!view
 let last,id,grid,hover=null,interpolate=true,show=false
 function describe(){
  if(!grid)return
  const {nx,ny,box}=last
  if(!hover){
   info.textContent=interpolate&&!grid.estimated?'测点还不足以填充间隙，暂时只显示观测格。':
    interpolate?'测线间为插值估计，缺少观测处留空。':'仅显示有探头读数的格子。'
   return
  }
  const i=Math.min(nx-1,Math.max(0,Math.floor(hover.x*nx)))
  const j=Math.min(ny-1,Math.max(0,Math.floor(hover.y*ny)))
  const k=i+nx*j,row=grid.measured[k],value=grid.values[k]
  if(!Number.isFinite(value)){info.textContent=interpolate?'此处缺少观测支持':'此格未测';return}
  const east=row?row[2]:box[0]+(i+.5)*(box[2]-box[0])/nx
  const north=row?row[3]:box[1]+(j+.5)*(box[3]-box[1])/ny
  info.textContent=(row?'观测均值 · '+row[1]+' 条':'插值估计')+'　'+nice(value,3)+' 纳特斯拉　东 '+nice(east,1)+' / 北 '+nice(north,1)+' 米'+(row?' · 高程 '+nice(row[4],1)+' 米':'')
 }
 plot.onpointermove=e=>{
  const r=plot.getBoundingClientRect()
  hover={x:(e.clientX-r.left)/r.width,y:(r.bottom-e.clientY)/r.height}
  describe()
 }
 plot.onpointerleave=()=>{hover=null;describe()}
 function paint(){
  const {box,nx,ny,cells}=last,[x0,y0,x1,y1]=box
  const {low,high,pigment}=readingScale(cells)
  grid=surveyGrid(last,interpolate)
  plot.style.aspectRatio=(x1-x0)/(y1-y0)
  plot.style.imageRendering=interpolate&&grid.estimated?'auto':'pixelated'
  get('frame').style.width='min(100%, '+((view?310:420)*(x1-x0)/(y1-y0))+'px)'
  paintGrid(plot,nx,ny,grid.values,low,high)
  legend(root,low,high)
  get('surface').setAttribute('aria-pressed',interpolate)
  get('samples').setAttribute('aria-pressed',!interpolate)
  get('layer').setAttribute('aria-pressed',show)
  get('layer').textContent=show?'隐藏三维测点':'显示三维测点'
  get('status').textContent=last.accepted+' 条 · 观测 '+cells.length+' 格'+(interpolate?' · 插值 '+grid.estimated+' 格':' / 共 '+nx*ny+' 格')
  get('bounds').innerHTML='<span>'+nice(x0,1)+' 米</span>东向 →<span>'+nice(x1,1)+' 米</span>'
  const marker=get('marker')
  marker.hidden=cells.length!==1
  if(!marker.hidden){
   const cell=cells[0][0]
   marker.style.left=((cell%nx+.5)/nx*100)+'%'
   marker.style.top=((1-(Math.floor(cell/nx)+.5)/ny)*100)+'%'
  }
  const z0=Math.min(...cells.map(row=>row[7])),z1=Math.max(...cells.map(row=>row[8]))
  get('source').textContent='每格 '+nice((x1-x0)/nx)+' × '+nice((y1-y0)/ny)+' 米 · 局部高程 '+nice(z0)+' 至 '+nice(z1)+' 米。插值三角形的外接圆直径上限为测区长边的四分之一，此处为 '+nice(Math.max(x1-x0,y1-y0)/4)+' 米。'
  describe()
  view?.readings(show?cells:null,pigment)
 }
 function update(data,run,state){
  if(!plot.isConnected)return
  const ready=!!data?.cells?.length
  const unchanged=ready&&grid&&run===id&&last?.accepted===data.accepted
  last=data;id=run
  get('quality').textContent=data?'共 '+data.seen+' 条探头记录，已纳入 '+data.accepted+' 条。排除饱和 '+data.saturated+' 条，其他无效或越界 '+(data.seen-data.accepted-data.saturated)+' 条。':''
  if(unchanged)return
  for(const el of [get('image'),get('switch'),get('bounds'),scale,ticks])el.hidden=!ready
  get('csv').disabled=get('layer').disabled=!ready
  if(!ready){
   grid=hover=null
   const ended=['COMPLETED','STOPPED','TIME_LIMIT','FAILED','INTERRUPTED'].includes(state)
   get('status').textContent=!run?'待起飞':ended?'无可用观测格':state==='PAUSED'?'已暂停':'等待探头采样'
   info.textContent=!run?'起飞后根据模拟磁力计读数成图。飞行前可在磁场预览查看正演参考场。':
    data?.seen?'当前读数均未通过筛选。':ended?'本次任务没有可用的观测格。':'等待第一条有效探头读数。'
   get('source').textContent=''
   view?.readings(null)
   return
  }
  paint()
 }
 get('surface').onclick=()=>{interpolate=true;paint()}
 get('samples').onclick=()=>{interpolate=false;paint()}
 get('layer').onclick=()=>{show=!show;paint()}
 get('csv').onclick=()=>download(last,id)
 return update
}
