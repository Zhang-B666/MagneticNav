// 24 unit drawing grid. Use currentColor for hover, focus and pressed states.
const marks={
 pan:'M7.2 12.4V5.8a1.6 1.6 0 1 1 3.2 0v4.9-7a1.6 1.6 0 0 1 3.2 0v7-5.8a1.6 1.6 0 0 1 3.2 0V11 7.5a1.6 1.6 0 1 1 3.2 0v6.2c0 5-2.7 8.1-7.5 8.1-3.5 0-5.4-2.2-7.1-5L2.8 12.5a1.7 1.7 0 0 1 2.8-1.9l1.6 1.8z',
 rotate:'M19.4 10.2c1.5.8 2.6 1.9 2.6 3.2 0 2.8-4.5 5-10 5s-10-2.2-10-5c0-2.7 4.4-5 9.9-5h2.6m-3.3-3.3 3.4 3.3-3.4 3.3',
 plus:'M5 12h14M12 5v14',minus:'M5 12h14',close:'M5 5l14 14M19 5 5 19',caret:'M6 9l6 6 6-6',next:'M9 5l7 7-7 7',
 pin:'M20 10c0 5-8 12-8 12s-8-7-8-12a8 8 0 1 1 16 0ZM15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
 history:'M3 11a9 9 0 1 1 1.5 6M3 5.5V11h5.5M12 7v5l3.2 2.1',
 library:'M3 4h7v7H3z M14 4h7v7h-7z M3 15h7v6H3z M14 15h7v6h-7z',
 demo:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0ZM10 8.5v7l5.7-3.5z',
 over:'M3 6l6-3 6 3 6-3v15l-6 3-6-3-6 3zM9 3v15m6-12v15',
 cube:'M12 2 3 7v10l9 5 9-5V7zM3 7l9 5 9-5m-9 5v10',
 cam:'M3 6.5h12v11H3z M15 10l6-3v10l-6-3',
 trail:'M7 6a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0Zm15 12a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0ZM7 6h9a3 3 0 0 1 0 6H8a3 3 0 0 0 0 6h9',
 field:'M2 9c5 0 4-5 9-5s4 5 11 5M2 14c5 0 4-5 9-5s4 5 11 5M2 19c5 0 4-5 9-5s4 5 11 5',
 ore:'M2 8l10-5 10 5-10 5zM2 8v8l10 5 10-5V8M12 13v8m-10-9 10 5 10-5',
 layers:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
 clean:'M3 9V4h5M16 4h5v5M21 15v5h-5M8 20H3v-5',
 tune:'M3 6h3m4 0h11M3 12h11m4 0h3M3 18h5m4 0h9M6 4v4h4V4zM14 10v4h4v-4zM8 16v4h4v-4z',
 fleet:'M3 6h6M15 6h6M6 6v4l4 2m8-6v4l-4 2M9 11h6v4H9zM10 15l-2 4h-2m8-4 2 4h2',
 clock:'M20 13a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM10 2h4m-2 3V2m6 5 2-2M12 9v4l2 1',
 down:'M12 3v12M7 10l5 5 5-5M4 15v5h16v-5',
 panel:'M3 4h18v16H3zM14 4v16',edit:'M4 20l4.2-1L21 6.2 17.8 3 5 15.8zM15 6l3 3',
 mountain:'M2 19l9-15 5 8 2-3 5 10zM7 11l3 1 2-2 3 2',
 copy:'M9 9h12v12H9zM15 6V3H3v12h3'
}
export function icon(id){
 if(id==='north')return `<svg viewBox="0 0 52 52" aria-hidden="true">
 <path d="M5 26h3m36 0h3M26 44v3M11 11l2 2m26 26 2 2M11 41l2-2m26-26 2-2" stroke="#9ca5b1" stroke-width="1.3"/>
 <path d="M23.8 11V4.8l4.4 6.2V4.8" fill="none" stroke="#1f2939" stroke-width="1.4" stroke-linejoin="round"/>
 <path d="M26 13 20.4 27 26 25 31.6 27Z" fill="#e34438"/><path d="M26 41 20.4 27 26 25 31.6 27Z" fill="#213047"/></svg>`
 if(id==='start'||id==='pause')return `<svg class="deskIcon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="${id==='start'?'M6 3.8Q6 2.4 7.4 3.1L21 11.2q1 .8 0 1.6L7.4 20.9Q6 21.6 6 20.2Z':'M5 4h5v16H5zm9 0h5v16h-5z'}"/></svg>`
 return `<svg class="deskIcon i-${id}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${marks[id]||marks.cube}"/></svg>`
}
export const ridge=`<svg width="39" height="34" viewBox="0 0 40 34" aria-hidden="true">
 <path fill="#2856cf" d="M.8 28 16.7 3l6.6 10.4L37.7 6 24 27.9l-7.2-11.6L9.5 28Z"/>
 <path fill="#163b94" d="m16.8 16.3 6.5-2.9L24 28Z"/>
 <path fill="#6297fa" d="m28 28 5.8-9.2 5.7 9.2Z"/></svg>`

