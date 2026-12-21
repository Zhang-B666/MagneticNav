import {GLTFLoader} from '../vendor/GLTFLoader.js'
import {LoadingManager,Vector3} from 'three'

export async function triangles(file,emit){
 if(file.size>30000000)throw Error('网格超过 30 MB，请先裁剪')
 if(/\.obj$/i.test(file.name)){
  const vertices=[]
  for(const line of (await file.text()).split(/\r?\n/)){
   const [type,...values]=line.split('#')[0].trim().split(/\s+/)
   if(type==='v')vertices.push(values.slice(0,3).map(Number))
   if(type!=='f')continue
   if(values.length>4)throw Error('请将多边形三角化后导入')
   const face=values.map(field=>{
    const index=Number(field.split('/')[0])
    return vertices[index<0?vertices.length+index:index-1]
   })
   emit(face[0],face[1],face[2])
   if(face.length===4)emit(face[0],face[2],face[3])
  }
 }else if(/\.glb$/i.test(file.name)){
  const manager=new LoadingManager()
  manager.setURLModifier(url=>{
   if(!url.startsWith('blob:')&&!url.startsWith('data:'))throw Error('请选择无外部依赖的 GLB')
   return url
  })
  const {scene}=await new GLTFLoader(manager).parseAsync(await file.arrayBuffer(),'')
  scene.updateMatrixWorld(true)
  scene.traverse(node=>{
   if(!node.isMesh)return
   if(node.isSkinnedMesh||node.isInstancedMesh)throw Error('请导入静态表面网格')
   const {attributes,index}=node.geometry
   const vertex=id=>new Vector3().fromBufferAttribute(attributes.position,index?index.getX(id):id).applyMatrix4(node.matrixWorld).toArray()
   for(let id=0;id<(index||attributes.position).count;id+=3)emit(vertex(id),vertex(id+1),vertex(id+2))
  })
 }else throw Error('支持 OBJ 或 GLB')
}

export async function meshGrid(file,axis,scale,envelope){
 const points=[]
 let west=Infinity,east=-Infinity,south=Infinity,north=-Infinity
 await triangles(file,(first,second,third)=>{
  if(points.length>=900000)throw Error('超过 30 万个三角面，请先简化')
  for(const point of [first,second,third]){
   if(point?.length!==3||!point.every(Number.isFinite))throw Error('网格顶点或索引无效')
   const [rawX,rawY,rawZ]=point.map(value=>value*scale)
   const [posX,posY,posZ]=axis==='y'?[rawX,-rawZ,rawY]:[rawX,rawY,rawZ]
   west=Math.min(west,posX);east=Math.max(east,posX)
   south=Math.min(south,posY);north=Math.max(north,posY)
   points.push([posX,posY,posZ])
  }
 })
 const width=east-west,height=north-south
 if(!points.length||Math.min(width,height)<1||Math.max(width,height)>5000)throw Error('投影跨度应在 1–5000 米，请核对单位和上方向')
 const last=128,step=last+1
 const grid=Array.from({length:step},()=>Array(step).fill(null))
 let budget=16000000,multi=false
 for(const point of points){
  point[0]=(point[0]-west)/width*last
  point[1]=(point[1]-south)/height*last
 }
 for(let index=0;index<points.length;index+=3){
  const [ax,ay,az]=points[index],[bx,by,bz]=points[index+1],[cx,cy,cz]=points[index+2]
  const det=(by-cy)*(ax-cx)+(cx-bx)*(ay-cy)
  if(Math.abs(det)<1e-10)continue
  for(let row=Math.floor(Math.min(ay,by,cy));row<=Math.min(last,Math.ceil(Math.max(ay,by,cy)));row++){
   for(let col=Math.floor(Math.min(ax,bx,cx));col<=Math.min(last,Math.ceil(Math.max(ax,bx,cx)));col++){
    if(--budget<0)throw Error('重叠网格过多，请简化')
    const first=((by-cy)*(col-cx)+(cx-bx)*(row-cy))/det
    const second=((cy-ay)*(col-cx)+(ax-cx)*(row-cy))/det
    const third=1-first-second
    if(Math.min(first,second,third)<-1e-7)continue
    const value=first*az+second*bz+third*cz
    const prev=grid[row][col]
    if(prev!=null&&Math.abs(prev-value)>.005)multi=true
    grid[row][col]=Math.max(value,prev??-Infinity)
   }
  }
 }
 if(grid.some(row=>row.includes(null)))throw Error('表面存在空洞，请裁剪为连续矩形地形后再导入')
 if(multi&&!envelope)throw Error('检测到多层表面，请确认取最高包络，或更换单层地形')
 return {name:file.name,grid,width,height,axis,scale,multi,center:[(west+east)/2,(north+south)/2]}
}
