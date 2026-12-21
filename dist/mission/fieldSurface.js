import * as T from 'three'
import {palette,colorIndex,legend} from './fieldPaint.js'

// Height on this graph encodes signed anomaly, not aircraft or terrain elevation.
// Keep the same east/north sample positions and colour range as plotField.
export function fieldSurface(field,caption){
 const {x,y,anomaly}=field,nx=x.length,ny=y.length
 const span=Math.max(x.at(-1)-x[0],y.at(-1)-y[0])
 const values=anomaly.flat(),low=Math.min(...values),high=Math.max(...values)
 const scale=.23*span/(Math.max(Math.abs(low),Math.abs(high))||1)
 const geometry=new T.PlaneGeometry(1,1,nx-1,ny-1)
 const pos=geometry.attributes.position,colors=new Float32Array(pos.count*3)
 const rgb=new T.Color()
 for(let row=0;row<ny;row++)for(let col=0;col<nx;col++){
  const value=anomaly[row][col],index=(ny-row-1)*nx+col
  pos.setXYZ(index,x[col],y[row],value*scale)
  const [r,g,b]=palette[colorIndex(value,low,high)]
  rgb.setRGB(r/255,g/255,b/255,T.SRGBColorSpace).toArray(colors,index*3)
 }
 geometry.setAttribute('color',new T.BufferAttribute(colors,3))
 geometry.computeVertexNormals()
 const model=new T.Group()
 const surface=new T.Mesh(geometry,new T.MeshBasicMaterial({vertexColors:true,side:T.DoubleSide,polygonOffset:true,polygonOffsetFactor:1,polygonOffsetUnits:1}))
 model.add(surface)
 // Light grid follows the actual nodes, including negative anomalies.
 const lines=[]
 for(let row=0;row<ny;row+=Math.max(1,Math.round(ny/24))){
  for(let j=1;j<nx;j++)lines.push(x[j-1],y[row],scale*anomaly[row][j-1],x[j],y[row],scale*anomaly[row][j])
 }
 for(let col=0;col<nx;col+=Math.max(1,Math.round(nx/24))){
  for(let i=1;i<ny;i++)lines.push(x[col],y[i-1],scale*anomaly[i-1][col],x[col],y[i],scale*anomaly[i][col])
 }
 const grid=new T.BufferGeometry()
 grid.setAttribute('position',new T.Float32BufferAttribute(lines,3))
 model.add(new T.LineSegments(grid,new T.LineBasicMaterial({color:0x091f38,transparent:true,opacity:.21})))
 caption.innerHTML='<b>正演总场异常 · <span></span></b><div class="fieldScale"></div><div class="fieldRange values"></div><small>曲面起伏表示磁异常强弱，单位为纳特斯拉</small>'
 caption.querySelector('b span').textContent='高程 '+Number(field.height.toFixed(2))+' 米'
 legend(caption,low,high)
 return {model,span,target:new T.Vector3((x.at(-1)+x[0])/2,(y.at(-1)+y[0])/2,(low+high)*scale/2)}
}
