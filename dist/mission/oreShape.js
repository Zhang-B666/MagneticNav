import * as T from 'three'

export const shapes={ellipsoid:'椭球',prism:'长方体',cylinder:'椭圆柱',polygon:'自定义轮廓'}
export const initialOutline=()=>[[-.46,-.26],[-.12,-.4],[.4,-.23],[.45,.16],[.11,.09],[-.16,.4],[-.43,.3]]

// Match ore_shapes._polygon_cells: dimensions describe the unrotated bounding
// box. Preserve concavities and use the box centre as the local rotation origin.
export function oreGeometry(item){
 if(item.shape==='prism')return new T.BoxGeometry()
 if(item.shape==='cylinder')return new T.CylinderGeometry(.5,.5,1,56).rotateX(Math.PI/2)
 if(item.shape!=='polygon')return new T.SphereGeometry(.5,40,28)
 const vertices=item.outline_xy.map(([x,y])=>new T.Vector2(x,y))
 const bounds=new T.Box2().setFromPoints(vertices),span=bounds.getSize(new T.Vector2())
 for(const p of vertices)p.sub(bounds.min).divide(span).addScalar(-.5)
 return new T.ExtrudeGeometry(new T.Shape(vertices),{depth:1,bevelEnabled:false}).translate(0,0,-.5)
}

function valid(points){
 const n=points.length
 const side=([x,y],[u,v],[w,z])=>{
  const t=(u-x)*(z-y)-(v-y)*(w-x)
  return Math.abs(t)<1e-10?0:Math.sign(t)
 }
 let area=0
 for(let i=0;i<n;i++){
  const a=points[i],b=points[(i+1)%n]
  if(Math.hypot(a[0]-b[0],a[1]-b[1])<1e-5)return false
  area+=a[0]*b[1]-b[0]*a[1]
  for(let j=i+2;j<n;j++){
   if(!i&&j===n-1)continue
   const c=points[j],d=points[(j+1)%n]
   if([0,1].some(k=>Math.max(a[k],b[k])<Math.min(c[k],d[k])||Math.max(c[k],d[k])<Math.min(a[k],b[k])))continue
   if(side(a,b,c)*side(a,b,d)<=0&&side(c,d,a)*side(c,d,b)<=0)return false
  }
 }
 return Math.abs(area)>1e-5
}

// A local, reversible sketch. Only commit a valid closed polygon on release,
// never queue a forward calculation for each pointermove.
export function sketchOutline(el,source,locked,commit){
 let points=structuredClone(source),selected=-1,start,drag,history=[]
 el.innerHTML=`<div class="sketchHead"><span>局部 XY 轮廓</span><span data-count></span></div>
 <svg viewBox="-60 -56 120 112" aria-label="磁体平面轮廓" role="img">
  <path d="M-50 -50H50V50H-50Z M-50 0H50M0 -50V50" fill="none" stroke="#264956" stroke-width=".6"/>
  <g data-drawing></g></svg>
 <div class="sketchHead"><button data-remove type="button">删除顶点</button><button data-undo type="button">撤销</button></div>
 <small role="status"></small>`
 const svg=el.querySelector('svg'),drawing=el.querySelector('[data-drawing]'),remove=el.querySelector('[data-remove]'),undo=el.querySelector('[data-undo]'),tip=el.querySelector('small')
 const help='拖动顶点，点击边线加点。按下方长宽缩放，按高度拉伸。'
 function draw(error=false){
  const xy=points.map(([x,y])=>[x*100,-y*100]),tone=error?'#ff9980':'#56e4c3'
  drawing.innerHTML='<polygon points="'+xy.join(' ')+'" fill="'+tone+'24" stroke="'+tone+'" stroke-width="1.1"/>'+xy.map(([x,y],i)=>{
   const [u,v]=xy[(i+1)%xy.length]
   return `<path data-edge="${i}" d="M${x} ${y}L${u} ${v}" stroke="transparent" stroke-width="8"/>`
  }).join('')+xy.map(([x,y],i)=>`<circle data-node="${i}" cx="${x}" cy="${y}" r="2.8" stroke="#071a21" stroke-width=".8" fill="${i===selected?'#ffc160':tone}"/>`).join('')
  remove.disabled=locked||selected<0||points.length<=3
  undo.disabled=locked||!history.length
  el.querySelector('[data-count]').textContent=points.length+' 个顶点'
  tip.textContent=error?'轮廓不能交叉、重合或折成直线':help
  tip.classList.toggle('bad',error)
 }
 const coord=e=>{
  const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse())
  return [p.x,-p.y].map(v=>Math.max(-.5,Math.min(.5,Math.round(v*10)/1000)))
 }
 function finish(accept){
  if(!start)return
  const changed=JSON.stringify(points)!==JSON.stringify(start)
  const invalid=accept&&!valid(points)
  if(!accept||invalid){points=start;selected=-1}
  else if(changed){
   history.push(start)
   if(history.length>64)history.shift()
   commit(structuredClone(points))
  }
  start=null;drag=null;draw()
  if(invalid){tip.textContent='这次调整会造成交叉或重合，已撤回';tip.classList.add('bad')}
 }
 svg.onpointerdown=e=>{
  if(locked||e.button!==0||start)return
  const {node,edge}=e.target.dataset
  if(node==null&&edge==null)return
  if(edge!=null&&points.length>=64){tip.textContent='最多 64 个顶点';return}
  e.preventDefault();svg.setPointerCapture(e.pointerId)
  start=structuredClone(points);drag=e.pointerId
  selected=node==null?Number(edge)+1:Number(node)
  if(edge!=null)points.splice(selected,0,coord(e))
  draw()
 }
 svg.onpointermove=e=>{if(e.pointerId===drag){points[selected]=coord(e);draw(!valid(points))}}
 svg.onpointerup=e=>{if(e.pointerId===drag)finish(true)}
 svg.onpointercancel=svg.onlostpointercapture=e=>{if(e.pointerId===drag)finish(false)}
 remove.onclick=()=>{start=structuredClone(points);points.splice(selected,1);selected=-1;finish(true)}
 undo.onclick=()=>{points=history.pop();selected=-1;draw();commit(structuredClone(points))}
 draw()
}
