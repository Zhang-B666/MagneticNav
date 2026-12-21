// Read-only snapshots. No application storage, account or server API mutations.
export async function readPack(url){
 const response=await fetch(url)
 if(!response.ok)throw Error('场景文件读取失败 '+response.status)
 return new Response(response.body.pipeThrough(new DecompressionStream('gzip'))).json()
}

export function siteFrom(pack,scene=pack.scene,preview=pack.preview){
 return {
  manifest:pack.manifest,scene,preview,
  readBlock:async key=>{
   if(!Object.hasOwn(pack.blocks,key))throw Error('缺少归档几何')
   const input=atob(pack.blocks[key]),bytes=new Uint8Array(input.length)
   for(let i=0;i<input.length;i++)bytes[i]=input.charCodeAt(i)
   return bytes.buffer
  }
 }
}
