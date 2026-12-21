import {Vector3} from 'three'

// Top of a section follows the displayed land. The interfaces and flat datum
// follow the survey's bare-earth model, never its tree/roof flight envelope.
export function sectionRim(g,heights,shape,land){
 const {x,y}=g,bed=g.site.preview.z
 const min=bed.reduce((z,row)=>Math.min(z,Math.min(...row)),Infinity)
 const rim=[]
 const append=(u,v,z)=>{
  const east=Math.max(x[0],Math.min(x.at(-1),u)),north=Math.max(y[0],Math.min(y.at(-1),v))
  rim.push([u,v,z,g.bed(east,north)])
 }
 if(!heights&&land)meshRim(g,land,append)
 if(!rim.length){
  const [rows,cols]=heights?shape:[y.length,x.length]
  // PlaneGeometry stores north first, while the relief block starts at south.
  const pos=heights&&land?.geometry.attributes.position
  function at(i,j){
   const k=(rows-1-j)*cols+i
   if(pos)append(pos.getX(k),pos.getY(k),pos.getZ(k))
   else if(heights)append(x[0]+g.dx*i/(cols-1),y[0]+g.dy*j/(rows-1),heights[j*cols+i])
   else append(x[i],y[j],bed[j][i])
  }
  for(let i=0;i<cols-1;i++)at(i,0)
  for(let j=0;j<rows-1;j++)at(cols-1,j)
  for(let i=cols-1;i>0;i--)at(i,rows-1)
  for(let j=rows-1;j>0;j--)at(0,j)
 }
 rim.push(rim[0])
 return {rim,min}
}

// A cropped photogrammetric mesh can cross the boundary between DEM samples.
// Intersect its triangles once, when loaded. Reuse this profile for all edits.
function meshRim(g,object,append){
 const [w,e,s,n]=[g.x[0],g.x.at(-1),g.y[0],g.y.at(-1)]
 const tol=Math.max(g.dx,g.dy)*1e-7
 const sides=[[1,s,w,e],[0,e,s,n],[1,n,w,e],[0,w,s,n]]
 const traces=sides.map(()=>[])
 const points=[new Vector3(),new Vector3(),new Vector3()]
 function intersect(side){
  const [axis,plane,lo,hi]=sides[side],hits=[]
  for(let i=0;i<3;i++){
   const a=points[i],b=points[(i+1)%3]
   const d=a.getComponent(axis)-plane,f=b.getComponent(axis)-plane
   const u=a.getComponent(1-axis)
   if(Math.abs(d)<=tol)hits.push([u,a.z])
   else if(d*f<0){
    const t=d/(d-f)
    hits.push([u+t*(b.getComponent(1-axis)-u),a.z+t*(b.z-a.z)])
   }
  }
  if(hits.length<2)return
  hits.sort((a,b)=>a[0]-b[0])
  const [a,za]=hits[0],[b,zb]=hits.at(-1)
  if(b<lo-tol||a>hi+tol||b-a<=tol)return
  traces[side].push({a,b,za,slope:(zb-za)/(b-a)})
 }
 object.updateWorldMatrix(true,true)
 object.traverse(mesh=>{
  if(!mesh.isMesh)return
  const {index,attributes:{position}}=mesh.geometry
  for(let i=0;i+2<(index||position).count;i+=3){
   for(let k=0;k<3;k++)points[k].fromBufferAttribute(position,index?index.getX(i+k):i+k).applyMatrix4(mesh.matrixWorld)
   const [a,b,c]=points
   const x0=Math.min(a.x,b.x,c.x),x1=Math.max(a.x,b.x,c.x),y0=Math.min(a.y,b.y,c.y),y1=Math.max(a.y,b.y,c.y)
   if(y0<=s+tol&&y1>=s-tol)intersect(0)
   if(x0<=e+tol&&x1>=e-tol)intersect(1)
   if(y0<=n+tol&&y1>=n-tol)intersect(2)
   if(x0<=w+tol&&x1>=w-tol)intersect(3)
  }
 })
 // Include all DEM samples, including uncovered portions near a cropped
 // survey boundary. At overhangs use the highest visible section contour.
 for(const [i,trace] of traces.entries()){
  const [axis,plane,lo,hi]=sides[i]
  const stops=Array.from(axis?g.x:g.y),points=[],active=new Set()
  for(const {a,b} of trace)stops.push(Math.max(lo,a),Math.min(hi,b))
  trace.sort((p,q)=>p.a-q.a)
  let last=-Infinity,j=0
  for(const u of stops.sort((a,b)=>a-b)){
   if(u<lo||u>hi||u-last<tol)continue
   last=u
   while(j<trace.length&&trace[j].a<=u+tol)active.add(trace[j++])
   let z=-Infinity
   for(const segment of active){
    if(segment.b<u-tol){active.delete(segment);continue}
    z=Math.max(z,segment.za+(u-segment.a)*segment.slope)
   }
   const x=axis?u:plane,y=axis?plane:u
   points.push([x,y,Number.isFinite(z)?z:g.bed(x,y)])
  }
  if(i>=2)points.reverse()
  for(let j=0;j<points.length-1;j++)append(...points[j])
 }
}
