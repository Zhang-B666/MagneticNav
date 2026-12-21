import * as T from 'three'
// Industrial inspection overlay, in the same coordinates as the buildings.
export function plantScan(land){
 const sweep={value:-200}
 land.works.traverse(o=>{
 if(!o.isMesh||o.material.transparent||o.material.userData.added)return
 o.material.userData.added=true
 o.material.onBeforeCompile=s=>{
 s.uniforms.sweep=sweep
 s.vertexShader='varying vec3 qWorld;\n'+s.vertexShader.replace('#include <project_vertex>','#include <project_vertex>\n vec4 pt=vec4(transformed,1.);\n#ifdef USE_INSTANCING\n pt=instanceMatrix*pt;\n#endif\n qWorld=(modelMatrix*pt).xyz;')
 s.fragmentShader='varying vec3 qWorld;uniform float sweep;\n'+s.fragmentShader.replace('#include <opaque_fragment>',`
 float d=sweep-qWorld.x-.26*qWorld.z;
 vec3 a=abs(fract(qWorld*1.5)-.5)/max(fwidth(qWorld*1.5),vec3(.001));
 float edge=1.-min(min(a.x,a.y),min(a.z,1.));
 float line=exp(-abs(d)*3.);
 outgoingLight=mix(outgoingLight,vec3(.003,.19,.33)+vec3(.02,1.,.98)*(line*5.+edge*.95),smoothstep(-.4,.15,d)*(1.-smoothstep(11.,26.,d)));
 #include <opaque_fragment>`)
 }})
 const sheet=new T.Mesh(new T.PlaneGeometry(44,28),new T.ShaderMaterial({transparent:true,depthWrite:false,side:T.DoubleSide,blending:T.AdditiveBlending,vertexShader:'varying vec2 v; void main(){v=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',fragmentShader:'varying vec2 v; void main(){float w=1.-v.y;float h=.27+.38*step(.92,fract(v.x*44.))+.38*step(.92,fract(v.y*28.));gl_FragColor=vec4(.08,1.,.96,w*h);}' }))
 sheet.rotation.order='ZYX';sheet.rotation.z=Math.PI/2;sheet.rotation.x=Math.PI/2+Math.atan(.26);land.world.add(sheet)

 return function sweepPlant(phase){
   sheet.visible=phase!=null
   sweep.value=phase==null?-200:-49+phase*73
   sheet.position.set(sweep.value-.26*6,63,6)
 }
}
