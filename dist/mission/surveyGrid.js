import Delaunator from '../vendor/delaunator.js'

// Geometry uses the actual mean probe coordinates in metres. Cell centres are
// only query positions. Rows count from the south, as in observation_map.py.
export function surveyGrid({nx,ny,box,cells},interpolate=true){
 const [west,south,east,north]=box,dx=(east-west)/nx,dy=(north-south)/ny
 const measured=new Array(nx*ny),values=new Float64Array(nx*ny).fill(NaN)
 for(const row of cells){
  measured[row[0]]=row
  values[row[0]]=row[5]
 }
 let estimated=0
 if(!interpolate||cells.length<3||cells.length===values.length)return {values,measured,estimated}

 // Reject long or thin triangles across holes and concave edges. The largest
 // admissible empty circumcircle spans a quarter of the longer survey axis.
 const limit2=(Math.max(east-west,north-south)/4)**2
 const {triangles}=Delaunator.from(cells,r=>r[2],r=>r[3])
 for(let t=0;t<triangles.length;t+=3){
  const a=cells[triangles[t]],b=cells[triangles[t+1]],c=cells[triangles[t+2]]
  const ux=b[2]-a[2],uy=b[3]-a[3],vx=c[2]-a[2],vy=c[3]-a[3]
  const det=ux*vy-uy*vx
  const sides=(ux*ux+uy*uy)*(vx*vx+vy*vy)*((ux-vx)**2+(uy-vy)**2)
  if(!det||sides>limit2*det*det)continue
  const i0=Math.max(0,Math.floor((Math.min(a[2],b[2],c[2])-west)/dx))
  const i1=Math.min(nx-1,Math.floor((Math.max(a[2],b[2],c[2])-west)/dx))
  const j0=Math.max(0,Math.floor((Math.min(a[3],b[3],c[3])-south)/dy))
  const j1=Math.min(ny-1,Math.floor((Math.max(a[3],b[3],c[3])-south)/dy))
  for(let j=j0;j<=j1;j++)for(let i=i0;i<=i1;i++){
   const k=i+nx*j
   if(Number.isFinite(values[k]))continue
   const x=west+(i+.5)*dx-a[2],y=south+(j+.5)*dy-a[3]
   const u=(x*vy-y*vx)/det,v=(y*ux-x*uy)/det
   // Avoid hairline gaps along a shared edge after floating-point rounding.
   if(u< -1e-12||v< -1e-12||u+v>1+1e-12)continue
   values[k]=a[5]*(1-u-v)+b[5]*u+c[5]*v
   estimated++
  }
 }
 return {values,measured,estimated}
}
