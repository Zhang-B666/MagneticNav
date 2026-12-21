import * as T from 'three'

// The bundled swisstopo elevation and imagery share the Piz d’Err local origin.
// Render behind the survey. This mesh is never used to pick, score or collide.
export function regionSurface(dem,map){
 const local=new Int16Array(dem),geom=new T.PlaneGeometry(5990,4990,599,499)
 const pos=geom.attributes.position
 for(let j=0;j<500;j++)for(let i=0;i<600;i++){
   const x=i*10-2969,y=j*10-2429
   pos.setXYZ((499-j)*600+i,x,y,local[j*600+i]/10)
 }
 map.colorSpace=T.SRGBColorSpace;map.anisotropy=4
 const context=new T.Mesh(geom,new T.MeshBasicMaterial({map,side:T.FrontSide}))
 // Treat the lower-resolution regional DEM as a background. Its single-valued surface must never cut through a measured overhang.
 context.renderOrder=-3;context.onAfterRender=r=>r.clearDepth()
 return context
}

export async function localContext(){
 const [dem,map]=await Promise.all([
  fetch('/outcrop/region.bin').then(r=>{if(!r.ok)throw Error();return r.arrayBuffer()}),
  new T.TextureLoader().loadAsync('/outcrop/context.jpg')
 ])
 if(dem.byteLength!==600000){map.dispose();throw Error('缺少区域高程')}
 return regionSurface(dem,map)
}
