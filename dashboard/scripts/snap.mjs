// node snap.mjs <base> <out> [only-regex] [w] [h] [settings-json for localStorage]
import { createRequire } from "node:module";
const require = createRequire("/work/x.js");
let pw; try { pw = require("playwright"); } catch { pw = await import("playwright"); }
const { chromium } = pw.default ?? pw;
const [base,out,only=".*",w="1440",h="900"] = process.argv.slice(2);
const get=(p)=>fetch(`${base}/api/v1${p}`).then(r=>r.ok?r.json():null).catch(()=>null);
const [st,th,rp]=await Promise.all([get("/strategies"),get("/themes"),get("/reports")]);
const sk=st?.items?.[0]?.key??"call_follower"; const t=th?.items?.[0]?.id; const r=rp?.items?.[0];
const routes={desk:"/",strategies:"/strategies",strategy:`/strategies/${sk}`,portfolio:"/portfolio",calls:"/calls",themes:"/themes",theme:`/themes/${t}`,news:"/news",graph:"/graph",map:"/map",reports:"/reports",report:r?`/reports/${r.kind}/${r.date}`:null,review:"/review",ops:"/ops",settings:"/settings",chat:"/chat",access:"/settings/access",instrument:"/instruments/NVDA",pf_positions:"/portfolio?tab=positions",pf_alloc:"/portfolio?tab=allocation",pf_orders:"/portfolio?tab=blotter",pf_risk:"/portfolio?tab=risk",ops_cost:"/ops?tab=cost",ops_doctor:"/ops?tab=doctor",ops_quality:"/ops?tab=quality",ops_audit:"/ops?tab=audit",news_sources:"/news?tab=sources"};
const b=await chromium.launch({args:["--use-gl=swiftshader","--enable-webgl","--ignore-gpu-blocklist"]});
const queue=Object.entries(routes).filter(([n,p])=>p&&new RegExp(only).test(n));
const one=async([n,p])=>{
 const c=await b.newContext({viewport:{width:+w,height:+h}}); const g=await c.newPage();
 // read-only: nothing but GET leaves the browser
 await g.route("**/*",x=>x.request().method()==="GET"?x.continue():x.abort());
 const errs=[]; g.on("pageerror",e=>errs.push(e.message));
 try{ await g.goto(base+p,{waitUntil:"domcontentloaded",timeout:30000}); await g.waitForTimeout(600); await g.waitForFunction(()=>![...document.querySelectorAll("#page [role=status]")].some(e=>/Loading/i.test(e.textContent)),null,{timeout:12000}).catch(()=>console.log(n,"still loading")); await g.waitForTimeout(900);
 await g.screenshot({path:`${out}/${n}.png`});
 const m=await g.evaluate(()=>({win:innerHeight,doc:document.documentElement.scrollHeight,scrollers:[...document.querySelectorAll("*")].filter(e=>e.scrollHeight>e.clientHeight+4&&/(auto|scroll)/.test(getComputedStyle(e).overflowY)).slice(0,5).map(e=>`${e.tagName}.${String(e.className).slice(0,50)} ${e.clientHeight}/${e.scrollHeight}`)}));
 console.log(n,g.url(),JSON.stringify(m),errs.slice(0,2)); }catch(e){console.log(n,"FAIL",e.message.slice(0,200))}
 await c.close(); };
await Promise.all([0,1,2,3].map(async()=>{while(queue.length) await one(queue.shift())}));
await b.close();
