// Navigation samples are visual only. They never change the flight grid.
const bounded=(x,a,b)=>Math.max(a,Math.min(b,x))
export function wheelScale(e,height){
 const delta=e.deltaY*(e.deltaMode===1?16:e.deltaMode===2?height:1)
 // Chromium also sends trackpad pinch as a stream of small ctrl+wheel events.
 return Math.exp(-bounded(delta*(e.ctrlKey?.009:.00165),-.7,.7))
}

// Freeze the real camera basis on pointer down. Projection coefficients
// already include the current zoom, aspect, orbit and any off-centre framing.
// For a perspective camera one CSS pixel has a different size at each depth.
// Use the picked point's *axial* depth, never its distance along an oblique ray.
export function grabTranslation(camera,rect,pin){
 const right=pin.clone().setFromMatrixColumn(camera.matrixWorld,0)
 const up=pin.clone().setFromMatrixColumn(camera.matrixWorld,1)
 const back=pin.clone().setFromMatrixColumn(camera.matrixWorld,2)
 const ortho=camera.isOrthographicCamera
 const depth=ortho?1:camera.position.clone().sub(pin).dot(back)
 if(!(depth>0&&rect.width>0&&rect.height>0))return
 const p=camera.projectionMatrix.elements
 right.multiplyScalar(-2*depth/(p[0]*rect.width))
 up.multiplyScalar(2*depth/(p[5]*rect.height))
 // Parallel rays permit a horizontal translation without any screen error.
 // Keep the pivot height unchanged so a tilted survey can orbit afterwards.
 if(ortho&&Math.abs(back.z)>.1){
  right.addScaledVector(back,-right.z/back.z)
  up.addScaledVector(back,-up.z/back.z)
 }
 return (dx,dy)=>right.clone().multiplyScalar(dx).addScaledVector(up,dy)
}

// The two survey rasters and the regional background use the same PlaneGeometry
// topology but not the same extents, vertex spacing, or translation. Sample the
// actual triangle, including the diagonal used by Three, in constant time.
export function sheetHeight(mesh,x,y){
 const geo=mesh?.geometry
 if(!geo?.isPlaneGeometry&&geo?.type!=='PlaneGeometry')return -Infinity
 const {widthSegments:n,heightSegments:m}=geo.parameters,p=geo.attributes.position
 const x0=p.getX(0),y0=p.getY(0)
 const u=(x-mesh.position.x-x0)*n/(p.getX(n)-x0)
 const v=(y-mesh.position.y-y0)*m/(p.getY(m*(n+1))-y0)
 if(!(u>=0&&u<=n&&v>=0&&v<=m))return -Infinity
 const i=Math.min(n-1,Math.floor(u)),j=Math.min(m-1,Math.floor(v)),k=i+j*(n+1)
 const a=u-i,b=v-j,h=p.getZ(k+1),l=p.getZ(k+n+1)
 return mesh.position.z+(a+b<=1?(1-a-b)*p.getZ(k)+a*h+b*l:
  (a+b-1)*p.getZ(k+n+2)+(1-b)*h+(1-a)*l)
}

// Clip the ray to the survey, then find its first crossing of the visible
// surface. No full-mesh raycast per notch and no anchor on the sky.
export function surveyPin(ray,g,height){
 let lo=0,hi=Infinity
 for(const [key,axis] of [['x',g.x],['y',g.y],['z',[g.min-g.span,g.max+g.span]]]){
  const a=axis[0],b=axis.at(-1),p=ray.origin[key],d=ray.direction[key]
  if(Math.abs(d)<1e-10){if(p<a||p>b)return;continue}
  const x=(a-p)/d,y=(b-p)/d
  lo=Math.max(lo,Math.min(x,y));hi=Math.min(hi,Math.max(x,y))
  if(hi<lo)return
 }
 const p=ray.origin.clone()
 const above=t=>{
  ray.at(t,p)
  return p.z-height(p.x,p.y)
 }
 let prev=lo
 for(let k=0;k<=96;k++){
  let t=lo+(hi-lo)*k/96
  const delta=above(t)
  if(k===0&&delta< -1e-6)return
  if(delta<=0){
   for(let j=0;j<18;j++){
    const m=(prev+t)*.5
    if(above(m)>0)prev=m
    else t=m
   }
   return ray.at(t,p)
  }
  prev=t
 }
}

// A region can be markedly higher than the survey. Lift the eye to clear
// nearby triangles and keep the line toward the pivot from entering a ridge.
export function liftEye(eye,aim,height,clearance,follow){
 let floor=-Infinity
 for(const dx of [-1,0,1])for(const dy of [-1,0,1]){
  const z=height(eye.x+dx*clearance,eye.y+dy*clearance)
  if(Number.isFinite(z))floor=Math.max(floor,z+clearance)
 }
 // When framing the whole site the centre of the bounding box can be
 // underground. A buried aim must not send the camera sky-high.
 const atTarget=height(aim.x,aim.y)
 const end=Number.isFinite(atTarget)?Math.max(aim.z,atTarget):aim.z
 for(let i=1;i<48;i++){
  const s=i/48
  const z=height(eye.x+(aim.x-eye.x)*s,eye.y+(aim.y-eye.y)*s)
  if(Number.isFinite(z))floor=Math.max(floor,(z-end*s)/(1-s)+clearance)
 }
 eye.z=Math.max(eye.z,floor,follow?-Infinity:aim.z+clearance*.25)
 return floor
}
