async(page)=>{
 const errors=[];page.on('pageerror',e=>errors.push(e.message));await page.reload();await page.waitForFunction(()=>!!window.workbench);const r=page.locator('#aeromag-white-studio');await r.locator('nav [data-page=scene]').click();
 await r.locator('.ribbon [data-tool=field]').click();await r.locator('[data-action=compute-field]').click();await r.locator('#field-map-label').filter({hasText:'当前草稿 SimPEG'}).waitFor({timeout:90000});
 const map=await r.locator('#field-map-label').innerText();
 await r.locator('.ribbon [data-tool=flight]').click();await r.locator('[data-action=start]').click();await page.waitForFunction(()=>window.workbench.getState().locked);const id=await page.evaluate(()=>window.workbench.getState().runId);
 await r.locator('[data-action=stop]').click();await page.waitForFunction(()=>!window.workbench.getState().locked,{},{timeout:15000});const status=await page.request.get('http://127.0.0.1:8766/api/run/'+id).then(x=>x.json());
 const report={field_preview:map,start_created_real_run:!!id,cancelled_initialization:status.state==='STOPPED',returned_to_editor:await r.locator('[data-action=start]').isEnabled(),browser_errors:errors};if(!report.cancelled_initialization||errors.length)throw new Error(JSON.stringify(report));return report;
}
